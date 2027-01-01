---
title: "Docker Deployment Strategies"
outline: deep
---

# Docker Deployment Strategies

<details>
<summary>Relevant Source Files</summary>

- [`compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/compose.yaml)
- [`deploy/docker/compose.host.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/deploy/docker/compose.host.yaml)
- [`public/config.js`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/public/config.js)

</details>

The TLMC Dashboard Frontend is designed as a portable, containerized React application that can be deployed in various environments. It utilizes a multi-stage build process to produce a lightweight production image based on `nginx:1.27-alpine`. The deployment strategy emphasizes flexibility, allowing the frontend to run as a standalone service, behind a reverse proxy like Apache, or integrated within a larger Docker Compose orchestration.

## Deployment Architectures

The project supports two primary deployment patterns depending on the infrastructure requirements and whether it is being used alongside the Django Dashboard Server.

### Standalone Deployment
In this mode, the frontend container operates independently. It includes an internal Nginx server that serves static assets and can be configured to proxy API requests directly to a backend upstream.

```mermaid
graph TD
    User[User Browser]
    Container[Frontend Container]
    Nginx[Internal Nginx]
    Static[Static Assets]
    Backend[Django Backend]

    User -- HTTP:8012 --> Nginx
    Nginx -- Serves --> Static
    Nginx -- Proxy /api --> Backend
```

Sources: [README.md:28-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L28-L40), [README.zh-CN.md:28-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L28-L40)

### Host Docker + Apache Deployment
This strategy is intended for production environments where an existing Apache web server handles SSL termination and routing. The frontend container binds to the loopback interface, and Apache routes traffic based on path prefixes.

```mermaid
graph TD
    User[User Browser]
    Apache[Host Apache]
    FE_Cont[Frontend Container]
    BE_Srv[Django Backend]
    Static[Static Files]

    User -- Port 8080 --> Apache
    Apache -- / --> FE_Cont
    Apache -- /api --> BE_Srv
    Apache -- /static --> Static
```

Sources: [README.md:42-51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L42-L51), [README.zh-CN.md:42-51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L42-L51)

## Configuration and Environment Variables

The containerized frontend uses a dynamic configuration injection mechanism. At startup, environment variables are used to populate `/config.js` and configure the Nginx listener.

| Variable | Description | Default |
| :--- | :--- | :--- |
| `FRONTEND_HOST` | Bind address inside the container | `127.0.0.1` |
| `FRONTEND_PORT` | Port the Nginx server listens on | `8012` |
| `FRONTEND_API_BASE_URL` | External API origin for cross-origin requests | `""` |
| `FRONTEND_BACKEND_UPSTREAM` | Upstream URL for `/api/` and `/healthz` proxying | N/A |

Sources: [README.md:34-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L34-L40), [README.zh-CN.md:34-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L34-L40)

## Continuous Integration and Build Process

The project employs GitHub Actions to automate the building and testing of the Docker image. The workflow ensures that every image is smoke-tested before being considered valid.

```mermaid
sequenceDiagram
    participant GH as GitHub Actions
    participant DX as Docker Buildx
    participant Reg as Registry/Cache
    participant Cont as Smoke Test Container

    GH->>+DX: Build Image (context: .)
    DX->>Reg: Pull Cache (type=gha)
    DX-->>GH: Image: tlmc-dashboard-frontend-ci
    GH->>+Cont: docker run (Port 8012)
    loop Health Check
        GH->>Cont: curl /frontend-healthz
        Cont-->>GH: 200 OK
    end
    GH->>+Cont: curl /config.js
    Cont-->>GH: 200 OK
    GH->>Cont: docker rm -f
```

Sources: [.github/workflows/ci.yml:44-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/.github/workflows/ci.yml#L44-L77)

## Security and Runtime Specifications

The deployment strategy incorporates several security best practices to ensure a hardened production environment:

*   **Unprivileged Execution:** The container runs using an unprivileged UID `1000`.
*   **Base Image:** Uses `nginx:1.27-alpine` for a minimal attack surface and small image size.
*   **Access Key Gate:** The frontend implements an "AuthGate" that blocks views until a successful login via `POST /api/auth/login`.
*   **Secret Scanning:** The CI pipeline includes a Gitleaks step to prevent secrets from being committed or baked into images.

Sources: [README.md:10-12](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L10-L12), [README.md:53-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L53-L58), [.github/workflows/ci.yml:25-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/.github/workflows/ci.yml#L25-L30)

## Implementation Details

### CI Workflow Configuration
The Docker build job is triggered on pushes to the `main` branch and pull requests. It utilizes `docker/build-push-action` with GitHub Actions cache integration.

```yaml
- name: Build Dashboard Frontend image
  uses: docker/build-push-action@v7.4.0
  with:
    context: .
    file: Dockerfile
    load: true
    tags: tlmc-dashboard-frontend-ci:latest
    cache-from: type=gha
    cache-to: ${{ github.event_name != 'pull_request' && github.ref == 'refs/heads/main' && 'type=gha,mode=max' || '' }}
```
Sources: [.github/workflows/ci.yml:56-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/.github/workflows/ci.yml#L56-L65)

### Proxy Logic
The frontend handles API communication through a centralized client. If `FRONTEND_API_BASE_URL` is provided via `window.__TLMC_CONFIG__`, the client uses it as the base origin; otherwise, it defaults to same-origin requests.

Sources: [src/api/client.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts), [README.md:59-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L59-L62)

The TLMC Dashboard Frontend's Docker deployment strategy provides a robust framework for both development and production. By supporting standalone and proxied architectures, and enforcing rigorous CI testing, the system ensures high availability and ease of integration with the wider AutoSolver ecosystem.

---

## Related Chapters

- [Getting Started](./02-getting-started.md)
