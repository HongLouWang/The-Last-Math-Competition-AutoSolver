---
title: "系统架构设计"
outline: deep
---

# 系统架构设计

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/ui/app.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py)
- [`src/tlmc_terminal/ui/shell.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py)

</details>

TLMC-Terminal 是一个基于 Python **Rich + Textual** 构建的跨平台终端（TUI）客户端，旨在为 [TLMC AutoSolver](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) 提供 100% 的功能对齐。其架构设计专注于高性能终端交互、安全的凭据管理以及与后端 API 的深度集成。

Sources: [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10), [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L10)

## 1. 核心架构概览

TLMC-Terminal 采用分层架构设计，确保 UI 逻辑、数据通信与系统安全之间的解耦。

### 1.1 逻辑分层模型

系统主要分为以下四个核心层级：

```mermaid
graph TD
    A["UI 交互层 - Textual/Rich"]
    B[业务逻辑层 - Facade Routes]
    C["通信与安全层 - API/Keyring"]
    D[后端服务层 - TLMC Server]

    A --> B
    B --> C
    C --> D
```

- **UI 交互层**：利用 Textual 框架实现响应式 TUI，支持三档宽度自适应布局。
- **业务逻辑层**：封装了 79 个 HTTP 端点（70 个 Facade 路由 + 9 个鉴权/审计/PDF/健康检查路由），涵盖监控（Monitor）与控制（Control）两大核心模块。
- **通信与安全层**：处理 HTTP/HTTPS 协议发现、SHA-256 证书指纹钉扎（TOFU）以及系统原生凭据存储。
- **后端服务层**：与远程 TLMC Server 进行数据交换。

Sources: [README.md:12-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L30), [README.zh-CN.md:12-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L12-L30)

## 2. 关键组件设计

### 2.1 凭据安全管理系统

系统通过集成 `keyring` 库，利用不同操作系统的原生安全存储机制来保存 Access Key，避免明文存储。

| 操作系统 | 存储后端实现 | 降级策略 |
| :--- | :--- | :--- |
| **macOS** | macOS Keychain | 钥匙串不可用时自动退化为内存临时会话 (`EphemeralMemoryBackend`) |
| **Windows** | Windows Credential Manager | 凭据库异常时自动退化为内存临时会话 (`EphemeralMemoryBackend`) |
| **Ubuntu/Linux** | GNOME Keyring / SecretService | 无头 SSH 或无 DBus 时自动退化为内存临时会话 (`EphemeralMemoryBackend`) |

Sources: [README.md:13-17](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L13-L17), [README.zh-CN.md:13-17](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L13-L17)

### 2.2 智能连接发现与 TLS 安全

在建立连接前，系统会执行自动探测流程，确保连接的安全性与可用性。

```mermaid
sequenceDiagram
    participant U as 用户/CLI
    participant C as TUI 客户端
    participant S as TLMC Server (HTTPS/HTTP)

    U->>+C: 输入 IP:Port 或 URL
    C->>+S: GET /healthz (未认证探测)
    S-->>C: 返回证书/状态
    deactivate C
    alt 证书未受信任
        C->>U: 显示 TLS 警告 (TOFU)
        U->>C: 信任并固定 SHA-256 指纹
    end
    C->>+S: 发送 Access Key (加密通道)
    S-->>C: 返回 Session Token
```

Sources: [README.md:11-12](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L11-L12), [src/tlmc_terminal/i18n/zh.py:75-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L75-L85)

## 3. 核心功能模块划分

系统功能严格划分为**监控（Monitor）**与**控制（Control）**两大体系，通过快捷键和导航栏进行切换。

### 3.1 监控体系 (Monitor)
- **Overview (概览)**：展示 KPI、生命周期漏斗及配额池。
- **Problems (题库)**：支持 Markdown 渲染与 LaTeX 公式转写。
- **Tasks (任务)**：管理流水线（Pipeline）与 Agent 运行轨迹（Trace）。
- **Statistics (统计)**：提供多维度的成功率、Token 用量与费用分析。

Sources: [src/tlmc_terminal/i18n/zh.py:10-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L10-L20), [src/tlmc_terminal/i18n/zh.py:590-610](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L590-L610)

### 3.2 控制体系 (Control)
- **AI & Routing**：四层路由架构（供应商 -> 账号 -> 配置集 -> 角色）。
- **Config (配置中心)**：支持基础与高级配置，包含受保护参数的审计锁定机制。
- **System (系统管理)**：监控守护进程状态、Redis 水位线及会话吊销。

Sources: [src/tlmc_terminal/i18n/zh.py:21-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L21-L30), [src/tlmc_terminal/ui/views/system.py:35-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/system.py#L35-L54)

## 4. 交互与响应式设计

系统支持三级响应式布局，根据终端列数（Cols）自动调整 UI 复杂度：
1. **宽屏 (>=120 cols)**：全功能展示。
2. **中屏 (90–119 cols)**：折叠部分非核心列。
3. **窄屏 (<90 cols)**：紧凑布局，隐藏侧边栏。

### 快捷键映射表

| 键位 | 功能描述 | 对应视图/操作 |
| :--- | :--- | :--- |
| `1-6, s` | 监控视图切换 | Overview, Problems, Tasks, PRs, Context, Activity, Statistics |
| `7-0, g` | 控制视图切换 | AI & Routing, GitHub, Rework, System, Config |
| `Ctrl+P` | 命令面板 | 跳转、暂停、主题、语言、登出 |
| `r / F5` | 全局刷新 | 触发遥测与当前视图更新 |

Sources: [README.md:18-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L18-L20), [src/tlmc_terminal/i18n/zh.py:476-490](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L476-L490), [src/tlmc_terminal/i18n/en.py:470-480](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L470-L480)

## 5. 总结

TLMC-Terminal 的架构设计体现了“终端优先”的理念，通过 `Textual` 实现了复杂的 Web 级功能。其 TOFU 证书校验机制与原生凭据库集成，为自动化数学证明任务提供了坚实的安全基础。

Sources: [README.md:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L5), [README.zh-CN.md:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L5)

---

## 相关章节

- [终端 Shell 与导航控制](./06-tui-shell-navigation.md)
- [API 发现与 TLS 策略](./04-api-discovery-tls.md)
