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

## 采集与预解读

```powershell
uv run python -m app.cli seed-sources
uv run python -m app.cli run-pipeline --limit 5
```

流水线只把校验通过的政策写入 `PENDING_REVIEW`，异常写入 `AI_FAILED`，不会自动发布。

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
