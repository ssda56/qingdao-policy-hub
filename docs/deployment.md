# 部署指南：韩国 Azure 2C4G + 香港 MySQL

## 1. 目标拓扑

- **韩国 Azure Ubuntu 2C4G**：运行三个无状态 Docker 服务
  - `app`：FastAPI / Uvicorn，内部端口 8000
  - `worker`：APScheduler 定时采集、失效核查和邮件投递
  - `caddy`：80/443、Name.com 域名的自动 HTTPS 和反向代理
- **香港 MySQL 8.4 LTS**：外部托管实例，只通过 `DB_HOST`/`DB_PORT` 连接
- **不使用本地 MySQL 容器**，也不在韩国主机保存数据库数据卷

## 2. Name.com DNS

在 Name.com 的域名 DNS 面板添加：

| 类型 | 主机 | 值 | TTL |
| :--- | :--- | :--- | :--- |
| A | `@` | Azure 公网 IPv4 | 300 |
| A | `www` | Azure 公网 IPv4 | 300 |

等待 DNS 生效后确认：

```bash
dig +short your-domain.example
```

Azure NSG/防火墙只开放 SSH、80、443；MySQL 端口只在香港实例的安全组中放行应用出口 IP。

## 3. Ubuntu 主机准备

```bash
sudo apt update
sudo apt install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
# 重新登录后：
docker --version
docker compose version
```

将仓库克隆到主机，例如 `/opt/qingdao-policy-hub`，后续命令都在该目录执行。

## 4. 生产 .env

```bash
cp .env.example .env
chmod 600 .env
```

至少修改：

```dotenv
APP_ENV=production
APP_DOMAIN=your-domain.example
APP_PORT=8000

DB_HOST=<香港 MySQL 主机>
DB_PORT=<香港 MySQL 端口>
DB_USER=<生产应用用户>
DB_PASSWORD=<强随机密码>
DB_NAME=qingdao_policy_prod
DB_USE_SSL=true

DEEPSEEK_BASE_URL=...
DEEPSEEK_API_KEY=...
DEEPSEEK_MODEL=...
VLM_BASE_URL=...
VLM_API_KEY=...
VLM_MODEL=...

ADMIN_USERNAME=...
ADMIN_PASSWORD_HASH=<bcrypt 哈希>
JWT_SECRET_KEY=<至少 32 字节随机值>
UNSUBSCRIBE_SECRET_KEY=<至少 32 字节随机值>

SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USER=<发件邮箱>
SMTP_PASSWORD=<SMTP 授权码>
SMTP_FROM_NAME=青岛青年政策通

PIPELINE_AI_CONCURRENCY=3
COLLECTOR_MAX_PAGES=5
```

生成管理员 bcrypt 哈希：

```bash
docker compose run --rm app uv run python -m app.cli hash-password
```

把输出写入 `ADMIN_PASSWORD_HASH`。不要把 `.env` 提交到 Git。

## 5. 首次数据库迁移与种子

先构建镜像：

```bash
docker compose build
```

执行 Alembic 首版/后续迁移（目标是香港 `qingdao_policy_prod`）：

```bash
docker compose run --rm app uv run alembic upgrade head
```

幂等写入官方数据源：

```bash
docker compose run --rm app uv run python -m app.cli seed-sources
```

如果需要在生产首次跑一批存量（确认配额和官方源可达后）：

```bash
docker compose run --rm app uv run python -m app.cli run-pipeline --limit 50 --per-source-limit 10 --max-pages 5
```

生产环境建议先小 `--limit` 验证再扩大；流水线只进入 `PENDING_REVIEW`，不会自动发布。

## 6. 启动服务

```bash
docker compose up -d --build
docker compose ps
```

访问：

- 前台：`https://your-domain.example/`
- 管理员：`https://your-domain.example/admin`
- 健康检查：`https://your-domain.example/health`

Caddy 会自动申请和续期 Let's Encrypt 证书；确认 80/443 可从公网访问。

## 7. Worker 与邮件

worker 默认按 `Asia/Shanghai` 时区：

- 每日 03:00：跑一次采集/预解读，随后 `check-validity`
- 每 5 分钟：尝试投递 `email_dispatch_logs` 中到期的 `PENDING` 邮件
- 失败按指数退避，最多 `MAX_NOTIFY_ATTEMPTS=5` 次；超过后状态为 `FAILED`

查看日志：

```bash
docker compose logs -f --tail=200 app worker
```

手工测试 SMTP：

```bash
docker compose run --rm app uv run python -m app.cli test-email --to you@example.com
```

手工投递待发邮件：

```bash
docker compose run --rm app uv run python -m app.cli dispatch-emails
```

## 8. 生产检查清单

- [ ] Name.com A 记录已指向 Azure 公网 IP，80/443 已放行
- [ ] `APP_ENV=production`、`APP_DOMAIN` 正确
- [ ] `DB_NAME=qingdao_policy_prod`，`DB_USE_SSL=true`
- [ ] 生产 DB 用户只有必要权限，未复用开发用户
- [ ] 已执行 `alembic upgrade head` 和种子
- [ ] SMTP 测试邮件、退订链接可达
- [ ] `docker compose ps` 中 app/worker/caddy 均运行
- [ ] 没有启动本地 MySQL 容器
- [ ] 定期备份香港 MySQL；不要把数据库卷迁移到韩国主机
