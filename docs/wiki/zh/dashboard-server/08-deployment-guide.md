---
title: "部署指南"
outline: deep
---

# 部署指南

<details>
<summary>关联源码文件</summary>

- [`compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml)
- [`deploy/docker/compose.host.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml)
- [`manage.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/manage.py)

</details>

TLMC AutoSolver Dashboard Server 是一个基于 Django 和 Uvicorn (ASGI) 的控制台后端服务，专门用于监控和运维 [TLMC AutoSolver](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) 项目。它通过 Redis Streams 与求解器通信，并提供无状态的 HTTP MCP 服务器供 AI 客户端调用。

本指南涵盖了从环境准备、密钥配置到多种部署模式（本地、Docker、Apache 反代）的详细步骤。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L1-L10), [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L10)

## 核心架构与数据流

Dashboard Server 作为一个轻量级的 Facade 层，不直接写入 PostgreSQL 数据库，而是通过签名 Redis RPC 动作与后端求解器交互。

```mermaid
graph TD
    User(["浏览器/MCP 客户端"])
    Apache["Apache 反向代理 :8080"]
    Django["Django ASGI Server :8011"]
    Redis[(Redis Streams)]
    PG[(PostgreSQL)]
    Solver[TLMC Solver Control]

    User -- HTTPS --> Apache
    Apache -- HTTP --> Django
    Django -- RPC Call --> Redis
    Redis -- Process --> Solver
    Solver -- Read --> PG
    Django -- Health Check --> PG
```

所有 `/api/v1/*` 请求均经由 `dashboard/facade.py` 的白名单映射，并在审计落库前自动脱敏敏感字段。

Sources: [README.zh-CN.md:71-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L81), [README.md:77-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L83)

## 关键配置与安全 (SK/sk.json)

系统所有的敏感配置均存储在 `SK/sk.json` 中。该文件被 git 忽略，必须从 `SK/sk.json.example` 复制并手动填写。

### 核心配置项说明

| 配置项 | 环境变量覆盖 | 说明 |
| :--- | :--- | :--- |
| `Django_Secret_Key` | `DJANGO_SECRET_KEY` | Django 签名密钥，生产环境必须随机生成。 |
| `allowed_hosts` | `DJANGO_ALLOWED_HOSTS` | 允许的 Host 请求头列表。 |
| `csrf_trusted_origins` | `DJANGO_CSRF_TRUSTED_ORIGINS` | 信任的跨域 POST 来源。 |
| `redis_url` | `TLMC_REDIS_URL` | **必需**。用于控制通道和健康检查。 |
| `pg_url` | `TLMC_PG_URL` | 可选。用于只读健康检查探测。 |
| `control_hmac_key` | `TLMC_CONTROL_HMAC_KEY` | 64位十六进制密钥，需与 Solver 侧一致。 |

Sources: [README.zh-CN.md:13-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L13-L30), [config/settings.py:102-127](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L102-L127)

## 部署模式

### 1. 本地开发环境
适用于调试和功能测试。

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp SK/sk.json.example SK/sk.json
# 编辑 SK/sk.json 填入真实密钥
.venv/bin/python manage.py migrate
DJANGO_DEBUG=1 .venv/bin/uvicorn config.asgi:application --host 127.0.0.1 --port 8011 --reload
```

Sources: [README.zh-CN.md:35-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L35-L43)

### 2. 独立 Docker 部署
使用 Docker Compose 快速拉起服务。

```mermaid
sequenceDiagram
    participant Admin as 管理员
    participant Compose as Docker Compose
    participant DB as SQLite (Local)
    participant App as Dashboard Container

    Admin->>Admin: 准备 SK/sk.json
    Admin->>Compose: docker compose up -d
    Compose->>App: 启动 Uvicorn (Workers=2)
    App->>DB: 挂载 /app/var/db.sqlite3
    Admin->>App: curl /healthz
    App-->>Admin: 200 OK
```

Sources: [compose.yaml:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L30), [README.zh-CN.md:45-52](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L45-L52)

### 3. 宿主机 Docker + Apache 生产部署
这是推荐的生产拓扑，利用 Apache 处理 SSL 和静态资源，Django 运行在 Docker 容器内并绑定到 `127.0.0.1`。

**关键步骤：**
1. **权限设置**：确保宿主机 UID `1000` 对 `SK/sk.json` 有读权限。
2. **目录准备**：创建 `/opt/tlmc-dashboard-server/var` 和 `/var/www/tlmc-dashboard-static`。
3. **反向代理**：使用 `deploy/apache/tlmc-dashboard.conf.example` 配置 Apache。

Sources: [README.zh-CN.md:54-67](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L54-L67), [README.md:46-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L46-L60)

## 持续集成 (CI)

项目通过 GitHub Actions 进行自动化质量控制，确保部署镜像的稳定性。

| 阶段 | 工具/命令 | 说明 |
| :--- | :--- | :--- |
| **Lint** | `ruff check .` | 代码风格与静态检查。 |
| **Secrets** | `gitleaks` | 扫描代码库中是否意外提交了密钥。 |
| **Tests** | `python manage.py test` | 运行 Django 单元测试。 |
| **Build** | `docker/build-push-action` | 验证 Dockerfile 是否可构建。 |

Sources: [.github/workflows/ci.yml:1-84](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/.github/workflows/ci.yml#L1-L84)

## 访问控制与 MCP 服务

部署完成后，需要配置访问权限以启用 Dashboard UI 和 MCP 工具。

1. **设置访问密钥**：
   运行 `python manage.py set_access_key` 生成浏览器登录用的明文密钥。该命令会自动更新 `SK/sk.json` 中的 `access_key_hash`。
2. **MCP 鉴权**：
   外部 AI 客户端（如 Claude Code）需通过 `Authorization: Bearer <Access_Key>` 访问 `/mcp` 接口。

Sources: [README.zh-CN.md:69-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L69-L78), [README.zh-CN.md:85-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L85-L100)

---

## 相关章节

- [配置与密钥管理](./09-configuration-secrets.md)
