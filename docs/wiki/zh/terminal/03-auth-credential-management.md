---
title: "身份验证与凭据存储"
outline: deep
---

# 身份验证与凭据存储

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/auth/keyring_store.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/auth/keyring_store.py)
- [`src/tlmc_terminal/ui/views/auth_gate.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/auth_gate.py)

</details>

TLMC Terminal 客户端实现了一套安全且自动化的身份验证机制，旨在为用户提供便捷的服务器连接体验，同时确保敏感凭据（如 Access Key 和 OAuth Token）在不同操作系统环境下的安全性。该系统支持多种凭据存储后端，并具备自动探测服务器健康状态及 TLS 证书指纹校验的功能。

## 身份验证流程架构

身份验证过程始于客户端对服务器地址的探测。系统支持多种格式的服务器地址输入，并在建立连接前进行环境检查。

### 登录与连接生命周期

1.  **免认证预检与 TLS 校验**：客户端首先在发送任何凭据前请求免认证 `GET /healthz`；对于 HTTPS 连接，在此阶段完成 CA 校验或 TOFU SHA-256 证书指纹拦截与钉扎（若已固定指纹发生变更则阻断并告警）。
2.  **凭据输入与交换**：仅在 TLS 通道受信任且 `/healthz` 可达后，客户端才将用户输入的访问密钥（Access Key）发送至 `POST /api/auth/login` 换取会话令牌，并按需存入系统原生凭据库。
3.  **会话建立**：验证通过后，系统建立活跃会话并进入主监控界面。

```mermaid
graph TD
    A[输入服务器地址] --> B{"免认证探测 GET /healthz & TLS 校验"}
    B -- 不可达 --> D[提示服务器不可达]
    B -- 证书未受信任/指纹变更 --> G["TLS 警告 / TOFU 指纹钉扎"]
    G -- 确认信任并固定 --> C["输入并发送 Access Key (POST /api/auth/login)"]
    B -- 证书受信任且健康 --> C
    C --> H[换取会话令牌并进入主界面]
```

Sources: [src/tlmc_terminal/i18n/zh.py:54-72](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L54-L72), [README.zh-CN.md:35-39](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L35-L39)

## 凭据存储后端

系统利用 `keyring` 库对接不同操作系统的原生凭据管理服务，确保 Access Key 不以明文形式存储在磁盘上。

### 支持的存储后端

| 操作系统 | 凭据存储实现 | 说明 |
| :--- | :--- | :--- |
| macOS | `keyring.backends.macOS.Keyring` | 使用 macOS 系统的“钥匙串” (Keychain) |
| Windows | `keyring.backends.Windows.WinVaultKeyring` | 使用 Windows 凭据管理器 (Credential Manager) |
| Ubuntu / Linux | `keyring.backends.SecretService.Keyring` | 使用 GNOME Keyring 或 SecretService |
| Headless Linux | 内存临时会话 | 在无桌面环境的 SSH 会话中自动降级，不写入磁盘 |

Sources: [README.zh-CN.md:40-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L40-L45), [README.md:12-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L16)

## TLS 安全性与指纹固定 (TOFU)

为了支持自签名证书或直接通过 IP 访问的 HTTPS 服务器，系统引入了“首次使用信赖”(TOFU) 机制。

### 证书校验逻辑

*   **指纹钉扎 (Pinning)**：系统会记录服务器证书的 SHA-256 指纹。
*   **指纹变更警告**：如果后续连接时发现指纹不匹配，会提示 `tls.mismatchTitle`（警告：TLS 证书指纹已发生变化！）。
*   **自定义 CA**：支持用户通过命令行参数 `--ca-bundle` 指定自定义 PEM 证书包。

```mermaid
sequenceDiagram
    participant U as 用户
    participant C as 客户端
    participant S as 服务器
    U->>+C: 输入服务器 URL
    C->>+S: 发起 HTTPS 请求
    S-->>C: 返回证书指纹
    deactivate C
    alt 首次连接
        C->>U: 显示指纹并请求信任
        U->>C: 信任并固定 (Trust & Pin)
    else 指纹匹配
        C->>S: 继续身份验证
    else 指纹不匹配
        C->xU: 触发安全警告 (Mismatch Warning)
    end
```

Sources: [src/tlmc_terminal/i18n/zh.py:73-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L73-L81), [README.zh-CN.md:35-39](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L35-L39)

## 命令行凭据管理

用户可以通过 CLI 参数直接管理本地存储的凭据和会话。

### 常用命令参考

| 命令参数 | 功能描述 |
| :--- | :--- |
| `--logout` | 清除当前活跃服务器保存的令牌/密钥 |
| `--logout --all` | 清除所有已保存服务器配置的凭据 |
| `--info` | 打印当前使用的 keyring 后端信息 |
| `--ca-bundle <path>` | 指定用于 TLS 校验的自定义 CA 证书路径 |

Sources: [README.zh-CN.md:27-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L27-L33), [README.md:33-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L33-L40)

## 错误处理与反馈

在身份验证过程中，系统会针对不同的失败场景提供详细的中文反馈。

*   **401 错误**：`auth.errInvalidKey` (访问密钥错误)。
*   **429 错误**：`auth.errRateLimited` (尝试次数过多，需等待重试)。
*   **503 错误**：`auth.errNotConfigured` (服务端尚未配置访问密钥)。
*   **会话过期**：`auth.errSessionExpired` (会话已过期，请重新输入)。

Sources: [src/tlmc_terminal/i18n/zh.py:67-72](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L67-L72), [src/tlmc_terminal/i18n/en.py:67-72](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L67-L72)

## 总结

身份验证与凭据存储模块通过集成操作系统原生安全特性，实现了在终端环境下的高安全性。其核心优势在于对 TLS 证书的精细化控制以及对多平台凭据后端的无缝支持，确保了 TLMC 自动求解器在各种部署环境下的稳健运行。

---

## 相关章节

- [API 发现与 TLS 策略](./04-api-discovery-tls.md)
