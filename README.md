# 青岛青年政策通 · Qingdao Policy Hub

面向青岛青年就业、创业与住房需求的政务政策采集、AI 预解读、人工审核与免登录匹配平台。

**在线演示**：<https://thejobpolicy.dev>

> 演示服务器按需开机；若首次访问暂时无法打开，请稍后刷新重试。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8.4-4479A1?style=flat-square&logo=mysql&logoColor=white)
![DeepSeek](https://img.shields.io/badge/DeepSeek-deepseek--chat-4D6BFE?style=flat-square)
![Qwen-VL-OCR](https://img.shields.io/badge/Qwen--VL--OCR-vision-6B4FBB?style=flat-square)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white)
![Ruff](https://img.shields.io/badge/Ruff-0.8%2B-261230?style=flat-square&logo=ruff&logoColor=white)
![Mypy](https://img.shields.io/badge/Mypy-type--checked-2A6DB2?style=flat-square)
![Pytest](https://img.shields.io/badge/Pytest-62%20passed-0A9EDC?style=flat-square&logo=pytest&logoColor=white)

## 项目定位

政务政策往往分散在列表页、长正文、图解和 PDF 附件中，真正影响申请资格的条件又埋在自然语言里。用户需要的不是再读一遍原文，而是判断“我是否符合”，并快速找到可执行的申请路径。

本项目把昂贵的政策理解放在离线：先从 6 个青岛官方种子源采集，经过多模态路由与 DeepSeek 结构化预解读，再由管理员审核发布；在线侧只接收 8 道问卷字段，对已发布快照执行确定性匹配。前台不调用任何大模型，采集结果也不会自动上线。

## 核心工程亮点

### 1. 离线预解读，在线只做确定性匹配

DeepSeek 以 JSON 模式生成 5 个固定解读板块（一句话看懂 / 能获得什么 / 办理入口与流程 / 硬性门槛 / 注意事项）和结构化匹配条件，再用 Pydantic v2 校验；校验失败时携带错误反馈重试，最多 2 次。通过校验后进入 `PENDING_REVIEW`；若解析出的截止日期已过，则直接转为 `EXPIRED`。异常进入 `AI_FAILED` 等待重试。

前台只读取 `PUBLISHED`、未过截止时间且具有生效解读的快照，随后在内存中做纯规则过滤；整个过程没有 LLM 参与，也没有随机性；问卷字段固定为学历、毕业年限、就业状态、在青社保月数、青岛户籍、在青无房、年龄和关注方向。已发布快照使用 300 秒、最多 256 条的进程内 TTL 缓存，审核通过、撤回、编辑和自动失效都会主动清缓存。

### 2. 多模态分级路由，先收紧正文再调用视觉模型

采集端优先选择 `#zoom`、`.TRS_Editor`、`.content_box`、`.detailcontent` 等正文容器中文字最多者，剔除导航、页脚、侧栏、面包屑、分享栏和“有效性 / 时效性 / 文件状态”元数据表，再按正文长度与标题信号分流为 `TEXT`、`IMAGE`、`ATTACHMENT`。短正文或“图解 / 一图读懂 / 图片解读”标题，且存在通过过滤的正文图片时，才会触发 VLM，避免把页眉、二维码、备案图标送进模型。

正文图片下载时携带详情页 `Referer`，再转换为 `data:image/...;base64,...` 交给 Qwen-VL-OCR；单页最多 8 张进入 VLM、单图最大 8 MB。PDF/DOCX 附件在本地解析，扫描版 PDF 文本不足时回退到 VLM。图片与附件文本最终统一进入 DeepSeek 预解读。

### 3. 用官网元数据拦截失效政策

青岛政务详情页常把政策状态放在“有效性 / 时效性 / 文件状态”表格里，也可能直接在标题标注“已废止 / 已失效”。失效核查会重新抓取 `PENDING_REVIEW` 与 `PUBLISHED` 政策，解析这些字段和状态词，命中后自动转为 `EXPIRED`，写入 `AUTO_EXPIRE` 审计日志并清理公开缓存，避免过期政策继续被匹配或展示。

### 4. 同政策多批次聚合成一张卡，并支持打印导出

标题中的“第 N 批 / 第 N 期”会被归一为稳定的 `series_key`。前台把同一系列的多个批次折叠成一张政策卡，优先展示最新批次，同时保留历史批次的标题、批次号、发布时间、截止时间和官方原文入口。

匹配结果支持“一键导出 PDF 报告”：前端通过 `@media print` 排版和 `window.print()` 调用浏览器打印，报告中包含问卷条件、匹配政策、5 板块解读、官方链接和历史批次摘要，可直接另存为 PDF。

### 5. 无状态计算、跨区存储与审核发布闭环

线上由韩国 Azure 2C4G 运行 `app`、`worker`、`Caddy` 三个容器，香港托管 MySQL 8.4（2C8G）只通过 `DB_HOST` / `DB_PORT` 连接。生产 Compose 不启动本地数据库，也不在韩国主机保存数据库卷，计算与存储可以独立扩缩和备份。

管理端用 JWT 保护审核、撤回、编辑、AI 重试和数据源查询接口；审核、撤回、编辑与旧批次驳回都会写入 `policy_audit_logs`。只有政策转为 `PUBLISHED` 才入队订阅邮件；投递失败按指数退避，最多 5 次，并附带签名的一键退订链接。

## 系统架构

离线处理链与在线读路径分离，所有抓取结果必须先经过人工审核才能进入前台：

```mermaid
flowchart LR
    S["青岛官方政策源<br/>政务网 · 人社 · 住建"] --> C["采集、去重与正文定位"]
    C --> R{"多模态路由"}
    R -->|"正文 ≥ 150 字"| T["TEXT"]
    R -->|"短正文 / 图解标题"| I["IMAGE<br/>Referer 下载 → Data URL"]
    R -->|"PDF / DOCX"| A["ATTACHMENT<br/>本地解析 · 扫描件回退 VLM"]
    I --> V["Qwen-VL-OCR<br/>OpenAI 兼容接口"]
    T --> D["DeepSeek 预解读<br/>5 板块 + 匹配标签"]
    V --> D
    A --> D
    D --> P["Pydantic v2 校验<br/>最多 2 次修复重试"]
    P --> Q["待审队列<br/>PENDING_REVIEW / AI_FAILED"]
    Q --> J["JWT 人工审核状态机<br/>通过 / 驳回 / 撤回"]
    J --> M["香港 MySQL 8.4<br/>存算分离"]
    M --> F["前台 8 题问卷<br/>确定性匹配 + TTL 缓存"]
    J --> E["审核上线邮件<br/>签名退订 · 最多 5 次重试"]
    E --> U["订阅用户"]
```

状态机为 `DISCOVERED → AI_PROCESSING → PENDING_REVIEW → PUBLISHED / REJECTED / EXPIRED`，异常进入 `AI_FAILED` 可重试；撤回使用 `PUBLISHED → PENDING_REVIEW`。库表、状态机细节和云上拓扑见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 界面预览

> 截图位已预留；将截图按以下文件名放入 `docs/images/` 后即可显示，无需修改 README。

| 前台：8 题问卷与 5 板块解读 | 管理台：政策审阅与批次处理 |
| :---: | :---: |
| ![前台 8 题问卷与政策匹配结果](docs/images/questionnaire.png) | ![政策审阅工作台](docs/images/admin-review.png) |

| 报告导出：一键打印为 PDF |
| :---: |
| ![一键导出 PDF 报告预览](docs/images/print-report.png) |

## 开发与部署速查

### 目录结构

```text
app/
  api/          # 公开匹配 / 订阅 API，JWT 管理 API
  collectors/   # 官网采集、去重、失效核查
  extractors/   # 正文定位、附件解析、多模态路由
  ai/           # DeepSeek / VLM 客户端与 Pydantic Schema
  matching/     # 8 题问卷匹配、批次聚合、TTL 缓存
  notifiers/    # 邮件订阅、重试、签名退订
  db/           # SQLAlchemy 模型与会话
  pipeline.py   # 采集 → AI 预解读编排
  worker.py     # 定时采集 / 失效核查 / 邮件投递
web/templates/  # Jinja2 前台与管理台
deploy/         # Docker Compose / Caddy
docs/           # 数据源、部署、截图
scripts/        # MySQL 初始化与 DDL
tests/          # 单元测试与契约测试
```

### 本地启动（Windows PowerShell 7 + uv）

先准备 MySQL 8.4 数据库：在目标 schema 执行 [scripts/init_mysql_databases.sql](scripts/init_mysql_databases.sql) 建库，再执行 [scripts/ddl_mysql84.sql](scripts/ddl_mysql84.sql) 建表。然后：

```powershell
Copy-Item .env.example .env
# 按 .env.example 填写 MySQL、DeepSeek、VLM、SMTP、管理员与 JWT 配置
uv sync
uv run python -m app.cli seed-sources
uv run uvicorn app.main:app --reload
```

打开 `http://127.0.0.1:8000` 使用 8 题问卷，访问 `http://127.0.0.1:8000/admin` 进入管理台。首次使用管理台前，用 `uv run python -m app.cli hash-password` 生成 bcrypt 哈希并写入 `ADMIN_PASSWORD_HASH`。

### CLI 常用命令

| 命令 | 用途 |
| :--- | :--- |
| `uv run python -m app.cli seed-sources` | 幂等写入 6 个青岛官方种子源 |
| `uv run python -m app.cli run-pipeline --limit 50 --per-source-limit 10 --max-pages 5` | 采集并预解读，只写入待审、过期或失败状态 |
| `uv run python -m app.cli check-validity` | 复扫失效政策并自动过期 |
| `uv run python -m app.cli dispatch-emails` | 投递到期的订阅邮件 |
| `uv run python -m app.cli test-email --to you@example.com` | 发送 SMTP 测试邮件 |
| `uv run python -m app.cli hash-password` | 生成管理员 bcrypt 哈希 |

### 验收门禁

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest -q
```

当前实测：`62 passed`。测试覆盖单元逻辑与公开 API、管理 API、打印导出等契约场景，完整验证矩阵见 [CONTRIBUTING.md](CONTRIBUTING.md)。

### 文档导航

- [ARCHITECTURE.md](ARCHITECTURE.md)：四阶段流水线、政策状态机、MySQL 8.4 库表与韩国/香港部署拓扑。
- [docs/policy-sources.md](docs/policy-sources.md)：青岛官方数据源、CSS 选择器与多模态提取阈值。
- [docs/deployment.md](docs/deployment.md)：韩国 Azure 2C4G、Caddy、Worker 与香港 MySQL 部署步骤。
- [CONTRIBUTING.md](CONTRIBUTING.md)：开发环境、代码规范与完整验证矩阵。
- [AGENTS.md](AGENTS.md)：AI 编程助手常驻规范与子系统边界。
- [.agents/notes/README.md](.agents/notes/README.md)：设计取舍、实现记录与已落地决策。
