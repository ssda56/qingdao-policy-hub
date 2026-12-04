# JWT 管理员审核后台与前台问卷联调（Owning Note）

## 职责边界

覆盖 `app/api/admin/` 的 JWT 登录、政策队列/详情、人工微调、AI 重试、数据源健康和审核发布；覆盖 `web/templates/admin.html` 的管理员登录与工作台，以及 `web/templates/index.html` 的 8 题问卷和结果卡片。前台公开匹配仍是免登录、确定性、无 LLM 的只读链路。

## 关键设计决策

- **bcrypt + JWT**：`POST /api/admin/login` 用 `bcrypt.checkpw` 校验 `ADMIN_USERNAME`/`ADMIN_PASSWORD_HASH`，JWT 使用 `JWT_SECRET_KEY` 和 `JWT_EXPIRE_MINUTES` 签发；所有管理接口依赖 Bearer token。密码哈希只加载自 `.env`，不返回、不记录。
- **审核状态门禁**：只有 `PENDING_REVIEW` 可以人工微调或审核；通过前必须有 active interpretation，通过后设置 `PUBLISHED` 和 `published_at`，驳回设置 `REJECTED`。审核和微调都写 `policy_audit_logs`。
- **已发布撤回**：`POST /api/admin/policies/{id}/unpublish` 只允许 `PUBLISHED -> PENDING_REVIEW`，其他状态返回 409；可选 comment 写入 `policy_audit_logs` 的 `UNPUBLISH` 记录，同时清空 `published_at` 并立即失效前台缓存。重新发布后靠 `email_dispatch_logs` 的 `UNIQUE(policy_id, subscription_id)` 防止重复通知。
- **多批次系列聚合**：`extract_policy_series` 脱离括号、中文/阿拉伯数字和“第 N 批/期”标识，生成稳定 `series_key`；公开匹配在服务端按系列合并，以发布日期、批次号排序选主记录，`other_batches` 保留其余命中批次，前端用原生 `<details>` 折叠。
- **后台旧批次整理**：`reject-older-batches` 只处理同 `series_key` 且批次号小于当前审阅批次的 `PENDING_REVIEW` 政策，逐条写 `REJECT_OLD_BATCH` 审计；不删除数据，也不影响当前审阅政策。
- **缓存一致性**：微调、审核、撤回、AI 重试成功后调用 `invalidate_policy_cache()`；前台下一次请求重新读取数据库，只返回 `PUBLISHED` 且未过期的政策。
- **管理页原生实现**：`/admin` 直接返回 Jinja 模板，Tailwind CDN 提供样式，不引入 SPA 或打包器；列表、原文、媒体链接、5 板块和 8 维标签均通过 DOM API + `textContent` 渲染。
- **前台防 XSS**：结果卡片不拼接带数据的 `innerHTML`；标题、摘要、福利、门槛、流程、注意事项和日期全部用 `textContent`，官方链接只接受 http/https。
- **打印 PDF 导出**：结果区顶部提供浏览器原生 `window.print()` 按钮；打印样式隐藏问卷、订阅和操作按钮，显示独立报告标题、导出时间、8 项个人条件摘要；卡片使用 `break-inside: avoid`，并保留官方网址文本与系列历史批次摘要，屏幕端仍用 `<details>` 折叠历史。
- **本地密钥生成**：`uv run python -m app.cli hash-password` 使用交互式输入和 bcrypt 生成 `ADMIN_PASSWORD_HASH`，命令行不接收明文密码参数。

## 已否决的替代方案

- **localStorage 保存 JWT**：已否决；使用 `sessionStorage`，关闭标签页即清除，降低共享设备残留风险。
- **前端自行识别并合并批次**：已否决；系列识别放在服务端，保证 API 结果、缓存和后台整理使用同一确定性规则。
- **管理页引入前端框架/打包器**：已否决；保持原生 HTML + Tailwind，符合单仓轻量部署约束。
- **审核时再次调用 LLM**：已否决；审核必须基于管理员可核对的已有解读，AI 重试只作为明确的独立操作。
- **审核通过前自动补齐缺失标签**：已否决；没有 active interpretation 时直接拒绝发布，避免发布空解读。

## 隐性不变量与踩坑记录

- `.env` 中当前 `ADMIN_PASSWORD_HASH` 可能仍是占位值；未生成真实 bcrypt 哈希时，登录应返回 401，不得临时绕过认证。
- JWT secret 不应使用默认值；生产/本地都通过 `.env` 注入足够长度的随机密钥。
- 前台缓存必须只在审核/微调/重试成功后失效，不能在公开读取时随意写入未审核内容。
- 管理页所有来自政策原文、附件 URL、AI 文案的内容均视为不可信输入，禁止直接插入 HTML。
- 打印导出不引入 PDF 生成库，完全依赖浏览器打印；打印摘要必须来自本次问卷快照，不能从页面隐藏表单再次猜测。
- 撤回不是删除：`policies` 与 active interpretation 保留，只回退状态；不得用删除数据替代 `UNPUBLISH` 审计。
- 管理页“撤销发布”只在当前政策为 `PUBLISHED` 时显示，先二次确认再可选填写原因；成功后切回“待审核”队列。
- 系列只由标题中的确定性批次/期数标识识别；没有标识的标题各自成为系列，前端不靠字符串猜测。
- 批量驳回只对同系列、更旧且仍 `PENDING_REVIEW` 的记录生效，逐条审计；不要用批量 SQL 跳过 `policy_audit_logs`。
- 实测覆盖：管理员登录成功/失败、修改 8 维标签后审核通过、正常撤回、撤回审计、缓存失效与前台匹配不再返回、非发布状态 409、系列识别、聚合排序、后台旧批次批量驳回；当前测试全绿。
