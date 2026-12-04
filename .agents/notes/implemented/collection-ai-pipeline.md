# 青岛政策采集、多模态提取与 AI 预解读流水线（Owning Note）

## 职责边界

覆盖 `app/collectors/` 的声明式列表采集与种子、`app/extractors/multimodal.py` 的附件/图片路由、`app/ai/clients.py` 的 VLM/DeepSeek 适配，以及 `app/pipeline.py` 和 `app/cli.py` 的离线编排。只负责把政策推进到 `PENDING_REVIEW` 或 `AI_FAILED`，不包含管理员审核发布、前台匹配和邮件发送。

## 关键设计决策

- **数据库驱动的声明式采集**：`policy_sources` 保存列表 URL、列表/标题/日期选择器；引擎按启用源顺序执行，标题关键词预过滤后再抓详情。URL 使用 `normalize_url`/`compute_url_hash`，标题使用 `compute_dedup_key`，形成双级去重。
- **content_hash 驱动的增量处理**：同一 URL 或标题已存在且 `content_hash` 未变化时跳过；正文变化才更新 `policies` 并将状态重置为 `DISCOVERED`，等待下一轮 AI 预解读。
- **两级多模态路由**：HTML 正文不足 150 字且存在有效图片时走 `IMAGE`；存在 `.pdf`/`.docx` 附件时走 `ATTACHMENT`，PDF/DOCX 本地提取。PDF 提取正文不足 100 字时判定为扫描件，最多渲染前 4 页为 PNG data URL，再逐页交给 VLM。
- **VLM 单图调用**：`VLMClient.extract_text_from_images` 每张图片单独请求，默认并发上限 3、最多 8 张，按输入顺序用双换行拼接，避免 qwen-vl-ocr 多图单轮不稳定。
- **DeepSeek 兼容中转模型**：先尝试 `response_format=json_object`；上游返回 400/422 时自动去掉该参数，依赖系统提示词约束 JSON。响应支持 Markdown 代码围栏中的 JSON 剥离，解析后仍由 Pydantic v2 校验，最多追加 2 次带错误反馈的重试。
- **状态机单向流转**：采集/更新为 `DISCOVERED`；调用前写 `AI_PROCESSING`；校验和入库成功写 `PENDING_REVIEW`；异常写 `AI_FAILED`。流水线没有任何写入 `PUBLISHED` 的分支。
- **种子幂等**：`seed-sources` 按 `source_key` upsert 两个官方入口，不覆盖既有 `is_enabled` 人工开关。

## 已否决的替代方案

- **一次 VLM 请求传多张图片**：已否决；单轮单图对 qwen-vl-ocr 更稳定，且便于控制并发和定位单图失败。
- **扫描 PDF 只把 PDF URL 当图片 URL**：已否决；视觉模型不能可靠读取 PDF 容器，改为本地渲染前 4 页后传 PNG data URL。
- **采集到政策后自动发布**：已否决；必须经过管理员审核，流水线最多推进到 `PENDING_REVIEW`。
- **本机 PaddleOCR**：继续维持初始化阶段的否决结论，扫描件交给外部 VLM，避免 2C4G 内存压力。

## 隐性不变量与踩坑记录

- 绝不把 `.env`、API Key、数据库密码写入日志或提交；所有配置仍通过 `app/core/config.py` 读取。
- `CollectorRun` 的计数列在 SQLAlchemy 对象 flush 前可能仍是 `None`，新建 run 时必须显式初始化 `fetched_count/new_count/vlm_triggered_count/duration_ms`，累加时再做 `or 0` 防御。
- `collector_runs` 每个源独立记录；单个详情失败只标记 `PARTIAL`，源列表失败才标记 `FAILED` 并累加 `consecutive_failures`。
- 目前只下载解析 `.pdf` 和 `.docx`；`.doc` 不强行解析，避免引入 LibreOffice 等重依赖。
- 官方站点选择器属于外部易变契约；新增/变更源必须同时更新 `docs/policy-sources.md` 与种子，并先用小 `--limit` 验证。
- 截至本笔记，香港 `qingdao_policy_dev` 实测首轮采集 3 条，3 条均进入 `PENDING_REVIEW`，0 条 `AI_FAILED`；流水线总耗时约 56.9 秒，采集阶段约 7.1 秒。
