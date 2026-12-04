# qingdao-policy-hub

青岛市青年就业、创业补贴与人才公寓/保租房政策查询匹配平台。基于 `YouthPolicyAlert` 的政务采集理念重构，采用“定时采集 → 图文 VLM / 附件多模态提取 → DeepSeek 预解读与结构化打标 → 后台人工审核 → 前台 8 题免登录毫秒级匹配 + 审核上线邮件订阅”的解耦架构。

## 快速开始（Windows PowerShell 7 + `uv`）

```powershell
Copy-Item .env.example .env
# 编辑 .env，填入香港 MySQL 8.4 连接信息、DeepSeek Key 与 VLM Key
uv sync
uv run uvicorn app.main:app --reload
```

访问 `http://127.0.0.1:8000` 打开 8 题问卷前台，访问 `http://127.0.0.1:8000/health` 检查服务状态。

## 管理员后台

先生成 bcrypt 哈希，并填入 `.env` 的 `ADMIN_PASSWORD_HASH`（`ADMIN_USERNAME` 同步设置）：

```powershell
uv run python -m app.cli hash-password
```

启动后访问 `http://127.0.0.1:8000/admin`，登录即可审核政策、微调 5 板块和 8 维标签、查看数据源健康状态。

## 采集与预解读

```powershell
uv run python -m app.cli seed-sources
uv run python -m app.cli run-pipeline --limit 50 --per-source-limit 10 --max-pages 5
uv run python -m app.cli run-pipeline --source qingdao_qd_jyzc --limit 5
```

`--max-pages` 控制每个源的列表页数（1–5），`--per-source-limit` 防止单一配租公告源占满配额。流水线只把校验通过的政策写入 `PENDING_REVIEW`，异常写入 `AI_FAILED`，不会自动发布。

## 常用验收命令

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest -q
```

## 文档导航

- [AGENTS.md](AGENTS.md)：AI 编程助手常驻规范与子系统约束。
- [ARCHITECTURE.md](ARCHITECTURE.md)：四阶段解耦架构、状态机、MySQL 8.4 库表与韩国/香港部署拓扑。
- [CONTRIBUTING.md](CONTRIBUTING.md)：开发环境配置、代码规范与完整验证矩阵。
- [docs/policy-sources.md](docs/policy-sources.md)：青岛市官方数据源与多模态提取阈值说明。
- [docs/deployment.md](docs/deployment.md)：韩国 Azure 2C4G、Caddy、Worker 与香港 MySQL 部署步骤。
