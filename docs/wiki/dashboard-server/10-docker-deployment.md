---
title: "Docker & Compose Deployment"
outline: deep
---

# Docker & Compose Deployment

<details>
<summary>Relevant Source Files</summary>

- [`compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml)
- [`deploy/docker/compose.host.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml)

</details>

The TLMC AutoSolver Dashboard Server is designed for containerized deployment using Docker and Docker Compose. It provides a Django-based ASGI service (via Uvicorn) that acts as a management interface and facade for the TLMC AutoSolver pipeline. The deployment architecture supports both local development environments and production-ready standalone or reverse-proxied configurations.

Sources: [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L10), [compose.yaml:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L10)

## Container Architecture

The system utilizes a single primary service container for the Dashboard Server, which interacts with external dependencies like Redis and PostgreSQL. The container is built from a standard `Dockerfile` and is configured to run as a non-privileged user (UID 1000) for enhanced security.

### Service Component Flow

The following diagram illustrates the interaction between the Docker container, host filesystem, and external services:

```mermaid
graph TD
    User(["End User / AI Client"])
    
    subgraph DockerContainer [Dashboard Container]
        Django[Django ASGI App]
        Uvicorn[Uvicorn Server]
        Static[Static Files]
    end

    subgraph HostFilesystem [Host System]
        SK["SK/sk.json"]
        DB[(SQLite DB)]
        StaticRoot[Static Root]
    end

    subgraph ExternalServices [External Infrastructure]
        Redis[(Redis Streams)]
        Postgres[(PostgreSQL)]
    end

    User -- HTTP/HTTPS --> Uvicorn
    Uvicorn --> Django
    Django -- Read Secrets --> SK
    Django -- Persistence --> DB
    Django -- RPC/Health --> Redis
    Django -- Health Probe --> Postgres
    Django -- Collect --> StaticRoot
```

Sources: [README.md:13-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L13-L25), [compose.yaml:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L30), [deploy/docker/compose.host.yaml:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml#L1-L25)

## Deployment Modes

The project supports two primary Docker-based deployment strategies: a standard local/standalone mode and a host-integrated mode designed for use with a reverse proxy like Apache.

### 1. Standalone / Local Compose
This mode uses the root `compose.yaml` and is intended for quick starts or independent deployments. It maps the internal port `8011` to a configurable host port (default `8011`) and uses volumes for persistent data.

Sources: [README.md:37-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L37-L43), [compose.yaml:1-41](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L41)

### 2. Host Integrated (Apache Proxy)
This mode uses `deploy/docker/compose.host.yaml` and is optimized for production environments where the container is part of a larger infrastructure. It typically uses `network_mode: host` to bind directly to `127.0.0.1:8011`, preventing direct external access without passing through the Apache proxy.

Sources: [README.md:45-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L45-L58), [deploy/docker/compose.host.yaml:1-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml#L1-L33)

## Configuration & Environment Variables

Configuration is handled through a combination of a JSON secrets file (`sk.json`) and environment variables. The Docker Compose files map these secrets into the container at `/run/secrets/sk.json`.

### Key Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DJANGO_DEBUG` | `0` | Enables/disables Django debug mode. |
| `DJANGO_WORKERS` | `2` | Number of Uvicorn worker processes. |
| `DJANGO_SK_FILE` | `/run/secrets/sk.json` | Path to the JSON configuration file. |
| `TLMC_REDIS_URL` | (Required) | Connection string for Redis Streams control channel. |
| `TLMC_PG_URL` | (Optional) | Read-only PostgreSQL target for health checks. |
| `DASHBOARD_ACCESS_KEY_HASH` | (Required) | Scrypt hash of the browser access key. |

Sources: [README.md:13-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L13-L25), [compose.yaml:13-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L13-L27), [deploy/docker/compose.host.yaml:13-23](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml#L13-L23)

## Deployment Sequence

The deployment process involves preparing the host environment, configuring secrets, and initializing the container.

```mermaid
sequenceDiagram
    participant Admin as System Admin
    participant Host as Host Filesystem
    participant Docker as Docker Engine
    participant App as Dashboard App

    Admin->>Host: Create SK/sk.json from example
    Admin->>Host: Set permissions (chmod 0640, chown 1000)
    Admin->>Docker: docker compose up -d --build
    Docker->>App: Start Container (UID 1000)
    App->>Host: Load /run/secrets/sk.json
    App->>Host: Initialize SQLite (migrate)
    App->>App: Start Uvicorn Workers
    Admin->>App: curl /healthz
    App-->>Admin: 200 OK (Status JSON)
```

Sources: [README.md:45-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L45-L58), [README.zh-CN.md:45-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L45-L58), [.github/workflows/ci.yml:85-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/.github/workflows/ci.yml#L85-L102)

## Security Implementation

The Docker deployment implements several security layers:
- **Non-root Execution:** The container runs as UID `1000` to minimize host impact in case of a breach.
- **Secret Redaction:** Sensitive fields like `api_key` or `token` are automatically redacted before audit logging.
- **Rate Limiting:** Login attempts are limited to 5 failures per minute per IP.
- **Read-Only Secrets:** The `sk.json` file is mounted as a read-only volume (`:ro`).

Sources: [README.md:13-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L13-L25), [README.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L85-L95), [compose.yaml:29-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L29-L30), [deploy/docker/compose.host.yaml:25-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml#L25-L27)

## CI/CD Integration

The repository includes a GitHub Actions workflow that validates the Docker build process. It performs a "smoke test" by building the image and attempting to reach the `/healthz` endpoint within a temporary container.

```bash
# Smoke-test logic from CI
docker run -d --name dash-server-smoke \
  -e DJANGO_HOST=0.0.0.0 \
  -e DJANGO_PORT=8011 \
  -e DJANGO_SECRET_KEY="ci-ephemeral-smoke-test-secret-key" \
  -p 127.0.0.1:8011:8011 \
  tlmc-dashboard-server-ci:latest
```

Sources: [.github/workflows/ci.yml:76-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/.github/workflows/ci.yml#L76-L102)

## Summary

The Docker & Compose deployment for TLMC Dashboard Server provides a robust, isolated environment for managing the AutoSolver pipeline. By leveraging Docker Compose, the system ensures consistent configuration across development and production, while strict adherence to non-root execution and secret management maintains a high security posture.

---

## Related Chapters

- [Production Hardening](./11-production-configuration.md)
