# 邮件订阅推送、定时 Worker 与部署就绪（Owning Note）

## 职责边界

覆盖公开邮件订阅与退订、审核上线后的邮件入队、SMTP 双格式投递与退避重试、APScheduler Worker，以及韩国 Azure 2C4G 的三服务 Docker Compose 部署文件。邮件只在管理员审核把政策转为 `PUBLISHED` 后入队，采集阶段绝不发信。

## 关键设计决策

- **幂等订阅**：`POST /api/public/subscribe` 统一小写邮箱；已有记录重新激活并更新关注分类，不产生重复行。`unsubscribe_token` 由服务端 HMAC 确定性生成，订阅接口不返回 token。
- **一键退订**：`GET /unsubscribe?token=...` 只停用匹配订阅并返回原生 Tailwind 确认页；无效 token 返回 400 页面，不泄露邮箱。
- **审核后入队**：审核从 `PENDING_REVIEW` 转 `PUBLISHED` 时，按 active interpretation 的分类筛选 active 订阅者（空分类代表全部），先查已有 dispatch 再插入；数据库 `UNIQUE(policy_id, subscription_id)` 作为最终防重约束。
- **双格式邮件**：Jinja2 分别渲染 `policy_email.html` 与 `policy_email.txt`，包含标题、5 板块核心内容、官方原文和带 token 的一键退订链接；HTML 开启 autoescape。
- **SMTP SSL 与退避**：`smtplib.SMTP_SSL` 在 `asyncio.to_thread` 中执行，显式 30 秒超时；失败时 attempts 递增，`next_retry_at = now + 2^attempts 分钟`，达到 `MAX_NOTIFY_ATTEMPTS=5` 后置 `FAILED`。
- **Worker**：APScheduler 使用 `Asia/Shanghai`，每日 03:00 串行执行采集/预解读和 `check-validity`，每 5 分钟执行一次 `dispatch-emails`；限制 `max_instances=1`，避免重复任务。
- **部署三服务**：`app` + `worker` + `caddy`，app/worker 共用同一无状态镜像，Caddy 使用 Name.com 域名自动 HTTPS；MySQL 始终是香港外部托管实例，不在韩国主机启动本地容器。

## 已否决的替代方案

- **抓取时直接发信**：已否决；未审核政策绝不能触达用户。
- **在审核请求内同步发 SMTP**：已否决；SMTP 故障不应阻塞管理员审核，改为先幂等入队、Worker 异步投递。
- **在管理端暴露退订 token**：已否决；token 只通过邮件中的链接使用，订阅响应不返回。
- **韩国主机启动本地 MySQL**：继续否决；数据库必须留在香港托管实例，韩国只跑无状态计算。
- **没有唯一约束、只靠应用层查重**：已否决；并发审核下仍以 `UNIQUE(policy_id, subscription_id)` 兜底。

## 隐性不变量与踩坑记录

- `.env` 的 SMTP、JWT、退订 secret 和数据库密码不得提交或写日志；生产使用 `APP_ENV=production` 与 `DB_NAME=qingdao_policy_prod`。
- 重新发布同一政策不能重复通知同一订阅者；唯一约束和入队前查询共同保证。
- Worker 的三个任务共享同一镜像，但每个任务自行创建 `AsyncSession` 和 `PoliteRequester`，不得跨任务复用连接。
- Caddy 依赖 app 健康检查；部署前必须让 Name.com A 记录和 80/443 安全组生效，否则自动 HTTPS 无法完成。
- 部署文件必须保持 LF；Docker 镜像使用 `uv sync --frozen --no-dev`，不把开发依赖和 `.venv` 带入镜像。
- 本轮测试全 mock SMTP；退订 token、订阅幂等、审核入队、防重和 5 次失败上限均有覆盖。
