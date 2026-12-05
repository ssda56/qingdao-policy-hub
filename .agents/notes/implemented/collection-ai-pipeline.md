# 青岛政策采集、多模态提取与 AI 预解读流水线（Owning Note）

## 职责边界

覆盖 `app/collectors/` 的声明式列表采集与种子、`app/extractors/multimodal.py` 的附件/图片路由、`app/ai/clients.py` 的 VLM/DeepSeek 适配，以及 `app/pipeline.py` 和 `app/cli.py` 的离线编排。只负责把政策推进到 `PENDING_REVIEW` 或 `AI_FAILED`，不包含管理员审核发布、前台匹配和邮件发送。

## 关键设计决策

- **数据库驱动的声明式采集**：`policy_sources` 保存列表 URL、列表/标题/日期选择器；引擎按启用源顺序执行，标题关键词预过滤后再抓详情。URL 使用 `normalize_url`/`compute_url_hash`，标题使用 `compute_dedup_key`，形成双级去重。
- **多页与源级配额**：以 `/` 结尾的 `base_url` 自动追加 `index_1.shtml`…`index_4.shtml`，CLI `--max-pages` 默认 3、允许 1–5 页；`--per-source-limit` 限制单源新增，`--source` 用于单源验证，避免配租公告源占满全局配额。
- **图解类标题放行**：普通标题仍走原有主题关键词；含“图解/一图读懂/图文解读/图片解读/政策解读”且同时含青年就业/创业/人才/住房/补贴/公积金等主题词时放行，黑名单仍优先。
- **正文容器优先**：详情页优先定位 `#zoom`、`.TRS_Editor`、`.article-content`、`.detail-content`、`.content_box` 等容器，剔除导航、页脚、侧栏、无障碍标记和有效性元数据表；短正文或图解标题配合正文图片时强制 `IMAGE`。
- **图片下载与 VLM 输入**：正文容器图片兼容 `src`/`data-src`/`data-original`；调用 VLM 前通过 `PoliteRequester` 带详情页 Referer 下载并转成 `data:image/...;base64,...`，原始 URL 仍保存在 `media_urls`。
- **content_hash 驱动的增量处理**：同一 URL 或标题已存在且 `content_hash` 未变化时跳过；正文变化才更新 `policies` 并将状态重置为 `DISCOVERED`，等待下一轮 AI 预解读。
- **官网有效性前置过滤**：详情页进入 VLM/正文清洗前，先解析 `有效性`/`时效性`/`文件状态` 元数据及标题中的 `已失效`/`已废止`；失效新条目直接跳过，已存在的 `PENDING_REVIEW`/`PUBLISHED` 条目转 `EXPIRED` 并写 `AUTO_EXPIRE` 审计。
- **截止日期回填**：DeepSeek 可选返回 `deadline_date`，流水线写入 `policies.deadline_at`（按当天 23:59:59 处理）；已过截止日期的政策直接进入 `EXPIRED`，不进入待审核。
- **两级多模态路由**：HTML 正文不足 150 字且存在有效图片时走 `IMAGE`；存在 `.pdf`/`.docx` 附件时走 `ATTACHMENT`，PDF/DOCX 本地提取。PDF 提取正文不足 100 字时判定为扫描件，最多渲染前 4 页为 PNG data URL，再逐页交给 VLM。
- **VLM 单图调用**：`VLMClient.extract_text_from_images` 每张图片单独请求，默认并发上限 3、最多 8 张，按输入顺序用双换行拼接，避免 qwen-vl-ocr 多图单轮不稳定。
- **DeepSeek 兼容中转模型**：先尝试 `response_format=json_object`；上游返回 400/422 时自动去掉该参数，依赖系统提示词约束 JSON。响应支持 Markdown 代码围栏中的 JSON 剥离，解析后仍由 Pydantic v2 校验，最多追加 2 次带错误反馈的重试。
- **状态机单向流转**：采集/更新为 `DISCOVERED`；调用前写 `AI_PROCESSING`；校验和入库成功写 `PENDING_REVIEW`；异常写 `AI_FAILED`。流水线没有任何写入 `PUBLISHED` 的分支。
- **有界并发与进度**：`PIPELINE_AI_CONCURRENCY` 默认 3，每任务独立 `AsyncSession`，完成后输出 `[x/total] status=PENDING_REVIEW`；单任务异常隔离，失败只影响当前政策，并把 `AI_PROCESSING` 纳入下一轮恢复。
- **种子幂等**：`seed-sources` 按 `source_key` upsert 六个官方入口，不覆盖既有 `is_enabled` 人工开关。
- **存量核查**：`check-validity` 重扫 `PENDING_REVIEW`/`PUBLISHED` 的官网详情页，仅处理失效元数据，不调用 VLM/DeepSeek，逐条审计并清缓存。

## 已否决的替代方案

- **一次 VLM 请求传多张图片**：已否决；单轮单图对 qwen-vl-ocr 更稳定，且便于控制并发和定位单图失败。
- **扫描 PDF 只把 PDF URL 当图片 URL**：已否决；视觉模型不能可靠读取 PDF 容器，改为本地渲染前 4 页后传 PNG data URL。
- **采集到政策后自动发布**：已否决；必须经过管理员审核，流水线最多推进到 `PENDING_REVIEW`。
- **本机 PaddleOCR**：继续维持初始化阶段的否决结论，扫描件交给外部 VLM，避免 2C4G 内存压力。
- **多个 AI 任务共享一个 AsyncSession**：已否决；并发任务各用独立 session，避免同一连接上的事务互相阻塞。
- **只靠单一配租公告源凑数量**：已否决；加入源级配额和就业/创业/住房政策源。

## 隐性不变量与踩坑记录

- 绝不把 `.env`、API Key、数据库密码写入日志或提交；所有配置仍通过 `app/core/config.py` 读取。
- `CollectorRun` 的计数列在 SQLAlchemy 对象 flush 前可能仍是 `None`，新建 run 时必须显式初始化 `fetched_count/new_count/vlm_triggered_count/duration_ms`，累加时再做 `or 0` 防御。
- `collector_runs` 每个源独立记录；单个详情失败只标记 `PARTIAL`，源列表失败才标记 `FAILED` 并累加 `consecutive_failures`。
- 目前只下载解析 `.pdf` 和 `.docx`；`.doc` 不强行解析，避免引入 LibreOffice 等重依赖。
- 官方站点选择器属于外部易变契约；新增/变更源必须同时更新 `docs/policy-sources.md` 与种子，并先用小 `--limit` 验证。
- 有效性元数据表格的键可能出现在 `th`/`td` 相邻单元格或同一单元格文本中；解析必须同时覆盖两种情况，且失效判断要先于 VLM 附件提取。
- 青岛政务网图文页的整页文本包含导航/页脚，不能直接用整页长度判断正文；`div.content_box` 等正文容器和 `qxsc.png`/`sc.png` 工具图标的过滤是实测踩坑点。
- `qd_zfzxgg` 定向实测：处理 5 条，3 条触发真实 qwen-vl-ocr；3 条 `content_type=IMAGE`、`PENDING_REVIEW`，每条媒体列表只保留 1 张正文图片，`failed=0`。qdgjj 页面正文容器为 `.detailcontent`/`.news-content`，不能回退整页。
- 香港 MySQL 在长事务/瞬断时曾产生 `2013 Lost connection` 和残留 InnoDB 锁；采集改为逐条提交、源状态更新失败只告警，AI 单任务失败隔离，并用 `AI_PROCESSING` 恢复未完成任务。
- 批量实测应优先使用单源小批和较低 `PIPELINE_AI_CONCURRENCY`；代码默认 3 并发，但在香港链路不稳定时本轮实测降为 1 并发。
- 截至本笔记，`qingdao_policy_dev` 共 45 条；当前状态为 `PUBLISHED` 18、`PENDING_REVIEW` 7、`REJECTED` 16、`EXPIRED` 4。`check-validity` 实测扫描 29 条、命中失效 4 条并全部转 `EXPIRED`，`AUTO_EXPIRE` 审计 4 条、抓取错误 0、耗时约 13.5 秒；`vlm_triggered_count=0`。
