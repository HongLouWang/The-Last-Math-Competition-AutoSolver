---
title: "部署与环境配置"
outline: deep
---

# 部署与环境配置

<details>
<summary>关联源码文件</summary>

- [`compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/compose.yaml)
- [`deploy/docker/compose.host.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/deploy/docker/compose.host.yaml)
- [`public/config.js`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/public/config.js)

</details>

TLMC AutoSolver Dashboard Frontend 是一个基于 React + TypeScript + Vite 构建的 Web 控制台前端。它旨在为非官方项目 TLMC AutoSolver 提供可视化的监控与控制界面。该前端支持独立 Docker 部署，并能通过 Nginx 或 Apache 与 Django 后端（Dashboard Server）无缝集成。

本页面详细介绍了前端的部署模式、运行时环境变量配置、以及与后端交互的安全机制。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L10), [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L10)

## 部署架构与流程

项目支持多种部署方案，主要包括基于 Docker 的独立部署以及与宿主机 Apache 集成的混合部署。

### 部署流程概览

下面的序列图展示了前端容器启动及初始化配置的流程：

```mermaid
sequenceDiagram
    participant OS as 宿主机操作系统
    participant Docker as Docker 引擎
    participant Nginx as Nginx 容器 (UID 1000)
    participant Browser as 用户浏览器

    OS->>Docker: docker compose up -d
    Docker->>Nginx: 启动容器并注入环境变量
    Note over Nginx: 自动生成 /config.js<br/>配置 Nginx 监听端口
    Nginx-->>Docker: 健康检查 (frontend-healthz) 响应 OK
    Browser->>Nginx: 请求 index.html
    Nginx-->>Browser: 返回静态资源
    Browser->>Nginx: 请求 /config.js
    Nginx-->>Browser: 返回运行时配置 (window.__TLMC_CONFIG__)
```

Sources: [README.zh-CN.md:23-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L23-L35), [README.md:23-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L23-L35)

### 部署模式对比

| 部署模式 | 适用场景 | 核心组件 | 关键配置 |
| :--- | :--- | :--- | :--- |
| **独立 Docker 部署** | 快速测试或全容器化环境 | `nginx:1.27-alpine` | 使用 `compose.yaml` 覆盖默认监听地址 |
| **宿主机 Docker + Apache** | 生产环境，需统一入口 | Docker + Apache | 使用 `deploy/apache/tlmc-dashboard.conf.example` |
| **本地开发模式** | 代码调试与功能开发 | Vite Dev Server | 代理 `/api` 至 `127.0.0.1:8011` |

Sources: [README.zh-CN.md:14-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L14-L53), [README.md:14-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L14-L53)

## 环境变量与运行时配置

前端通过环境变量在容器启动时动态注入配置，避免了重新构建镜像的需要。这些变量会被写入到 `/config.js` 中，供浏览器端的 `window.__TLMC_CONFIG__` 使用。

### 核心环境变量

| 变量名 | 描述 | 默认值 |
| :--- | :--- | :--- |
| `FRONTEND_HOST` | 容器内 Nginx 监听地址 | `127.0.0.1` (Compose 中常设为 `0.0.0.0`) |
| `FRONTEND_PORT` | 容器内 Nginx 监听端口 | `8012` |
| `FRONTEND_API_BASE_URL` | 外部 API 源地址 | `""` (默认使用同源路径) |
| `FRONTEND_BACKEND_UPSTREAM` | 后端上游地址 | 例如 `http://host.docker.internal:8011` |

Sources: [README.zh-CN.md:31-38](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L31-L38), [README.md:31-38](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L31-L38)

### 静态资源自托管

为了确保在隔离环境下的稳定性，项目实现了零外部 CDN 依赖。所有关键资源均由 Vite 打包至本地：
- **字体**: `Geist Variable`, `JetBrains Mono Variable`。
- **数学公式**: `KaTeX` 字体与样式表。
- **路径**: 资源存储于 `dist/assets/*.woff2`。

Sources: [README.zh-CN.md:71-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L71-L77), [README.md:71-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L77)

## 系统配置与安全隔离

前端提供了一个复杂的配置页面（`#/config`），用于管理 AutoSolver 的运行参数。配置项被分为“可编辑”和“受保护”两个级别。

### 配置分类与权限

```mermaid
graph TD
    Config[系统配置] --> Editable[可编辑项]
    Config --> Protected[受保护项]
    
    Editable --> Concurrency["并发控制: max_parallel"]
    Editable --> Triage["分诊批次: triage.batch_size"]
    Editable --> Submit["演练与提交: dry_run / submit.mode"]
    
    Protected --> Isolation["隔离沙箱: isolation.enabled"]
    Protected --> Network["网络隔离: isolation.network"]
    Protected --> Upstream["上游仓库: upstream_repo"]
    
    subgraph SecurityGate[安全门禁]
        Unlock[解锁受保护项] --> Audit[填写审计原因]
        Audit --> Confirm[二次确认]
    end
    
    Protected -.-> SecurityGate
```

Sources: [src/i18n/messages/zh.ts:391-425](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L391-L425), [src/features/config/ConfigFullCoverage.test.tsx:179-195](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L195)

### 关键配置参数说明

| 配置路径 | 描述 | 安全级别 |
| :--- | :--- | :--- |
| `max_parallel` | 最大并发工作进程数 | 可编辑 |
| `dry_run` | 演练模式，开启后不创建真实 PR | 可编辑 |
| `isolation.enabled` | 启用隔离沙箱，防止代码执行逃逸 | 受保护 |
| `isolation.blocked_urls` | 屏蔽的 URL 列表 | 受保护 |
| `lean.toolchain` | Lean 工具链配置 | 受保护 |

Sources: [src/i18n/messages/zh.ts:405-430](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L405-L430), [src/features/config/ConfigFullCoverage.test.tsx:102-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L102-L110)

## 身份验证与 API 集成

前端通过“访问密钥门禁”（Access Key Gate）保护所有视图。

1. **登录流程**: 用户输入访问密钥，前端调用 `POST /api/auth/login`。
2. **令牌管理**: 验证成功后，不透明会话令牌存储在 `localStorage` 的 `tlmc.session` 中。
3. **请求鉴权**: 后续所有对 `/api/v1/*` 的请求均携带 `Authorization: Bearer <token>` 请求头。
4. **跨域配置**: 若 API 与前端不在同源，可通过构建期变量 `VITE_API_BASE` 或运行时 `window.__TLMC_CONFIG__.apiBaseUrl` 进行指定。

Sources: [README.zh-CN.md:55-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L55-L62), [README.md:55-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L55-L62)

## 总结

TLMC AutoSolver Dashboard Frontend 通过灵活的 Docker 配置和严格的安全隔离机制，为复杂的数学竞赛自动化求解流程提供了稳定的监控界面。其自托管资源的特性保证了在各种部署环境下的表现一致性，而分级的配置管理系统则在操作便捷性与系统安全性之间取得了平衡。

---

## 相关章节

- [快速上手指南](./02-getting-started.md)
