# 项目初始化骨架与基础设施（Owning Note）

## 职责边界

覆盖 `qingdao-policy-hub` 单仓初始目录结构、`pyproject.toml`（`uv` + Python 3.12）、香港 MySQL 8.4 LTS 连接层、7 张核心表 ORM 模型、VLM/DeepSeek 抽象层与韩国 2C4G Docker Compose 部署骨架。

## 关键设计决策

- **存算分离 + 逻辑分库**：韩国 Azure 2C4G 仅跑无状态应用与 Caddy HTTPS；单台香港 2C8G MySQL 8.4 LTS 实例通过 `qingdao_policy_prod` / `qingdao_policy_dev` / `qingdao_policy_test` 逻辑分库隔离环境。
- **拆分环境变量 + `URL.create()`**：防止密码中包含 `&` 等特殊字符导致 SQLAlchemy 连接串解析失败，同时显式引入 `cryptography` 适配 MySQL 8.4 默认 `caching_sha2_password` 认证。
- **离线多模态预解读 + 在线确定性匹配**：图文政策仅在正文不足 150 字时按需走 OpenAI-compatible VLM API 图转文，再由 DeepSeek 统一产出 5 板块解读与 8 维标签；前台免登录查库零 LLM 延迟。
- **首版建表迁移**：`e59d1e6390ae_init_7_core_tables` 从 SQLAlchemy ORM 元数据生成 7 张核心表，并显式指定 `InnoDB` / `utf8mb4` / `utf8mb4_0900_ai_ci`；仅在香港 `qingdao_policy_dev` 完成升级、回滚、再升级验证。

## 已否决的替代方案

- **在韩国 2C4G 上自建本地 MySQL 容器**：已否决，香港已有 2C8G 托管云数据库，自建会额外占用约 512MB 内存与磁盘维护成本。
- **本机部署 PaddleOCR**：已否决，对 2C4G 服务器内存压力大且长图表格还原不如外部 VLM API。
- **前台实时调 DeepSeek 匹配问卷**：已否决，成本高、延迟高且存在政策幻觉风险。

## 隐性不变量与踩坑记录

- 严禁绕过管理员审核状态机自动发布政策，严禁提供手动录入政策接口。
- Windows 开发、Linux 部署，所有脚本与配置文件必须经 `.gitattributes` 强制 `LF` 换行。
- `uv.lock` 必须纳入版本控制，避免 OpenAI 等 SDK 浮动升级造成类型契约漂移；客户端消息统一使用官方 TypedDict，不以宽泛 `dict` 或失效 `type: ignore` 绕过静态检查。
- `DB_HOST` 必须是纯主机名或 IP，端口只能放在 `DB_PORT`；若写成 `host:port`，asyncmy 会报 `getaddrinfo failed (11001)`。
- MySQL 不允许先删除被外键依赖的索引（错误 1553）；Alembic 首版 downgrade 必须按外键逆序直接 `drop_table`，索引和外键随表删除。
- MySQL DDL 会隐式提交；首版回滚只允许在确认可丢弃的空 dev schema 演练，禁止直接对 test/prod 执行 downgrade。
