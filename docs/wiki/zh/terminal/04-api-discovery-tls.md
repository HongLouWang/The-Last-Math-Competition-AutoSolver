---
title: "API 发现与 TLS 策略"
outline: deep
---

# API 发现与 TLS 策略

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/api/discovery.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/discovery.py)
- [`src/tlmc_terminal/api/tls.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/tls.py)
- [`src/tlmc_terminal/api/client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/client.py)

</details>

TLMC Terminal 作为一个跨平台的终端客户端，具备高度智能的后端服务发现机制与严密的 TLS 安全策略。其核心目标是在不牺牲安全性的前提下，简化用户连接到非官方 TLMC AutoSolver 后端的过程，特别是在处理自签名证书、裸 IP 访问以及复杂的网络环境时提供自动化支持。

该系统集成了自动协议探测、TOFU（首次使用信任）证书指纹钉扎以及系统级凭据存储，确保与 Web Dashboard 保持 100% 的功能对齐。

## 智能服务器发现机制

TLMC Terminal 支持多种格式的服务器地址输入，并能自动识别最优的通信协议。系统在发送任何敏感凭据（如 Access Key）之前，会首先通过免认证的健康检查接口进行探测。

### 地址解析与探测流程

客户端能够处理裸 IPv4/IPv6 地址、域名、带端口的地址或完整的 `http(s)://` URL。如果用户未指定协议，系统将默认优先尝试 HTTPS（端口 443）和 HTTP（端口 80）。

```mermaid
graph TD
    A[用户输入地址] --> B{"是否包含协议?"}
    B -- 否 --> C["尝试探测 HTTPS:443"]
    B -- 是 --> D[使用指定协议探测]
    C -- 失败 --> E["尝试探测 HTTP:80"]
    C -- 成功 --> F[进入 TLS 校验]
    E -- 成功 --> G[建立连接]
    D -- 成功 --> G
    G --> H["调用 /healthz 接口"]
    H --> I{"返回状态?"}
    I -- 200 OK --> J[后端与 Redis 正常]
    I -- 降级 --> K[服务器可达但状态异常]
```

Sources: [README.zh-CN.md:36-39](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L36-L39), [src/tlmc_terminal/i18n/zh.py:69-73](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L69-L73)

### 健康检查接口
系统通过 `GET /healthz` 接口验证后端的可用性。根据返回结果，界面会显示不同的状态信息：
- **正常**：后端服务与 Redis 缓存均运行正常。
- **降级**：服务器可达，但后端内部组件（如数据库或 Redis）可能存在故障。
- **不可达**：网络连接超时或拒绝连接。

Sources: [src/tlmc_terminal/i18n/zh.py:70-73](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L70-L73)

## TLS 安全与证书策略

针对非官方服务器常使用的自签名证书或裸 IP HTTPS 环境，TLMC Terminal 实现了一套完整的 TLS 校验与信任管理机制。

### TOFU 证书指纹钉扎
系统采用 **TOFU (Trust On First Use)** 策略。当首次连接到使用自签名证书的服务器时，系统会计算并展示证书的 SHA-256 指纹，由用户确认后进行“钉扎”（Pinning）。

| 功能项 | 描述 | 国际化键值 |
| :--- | :--- | :--- |
| 证书指纹校验 | 提取证书的 SHA-256 摘要进行比对 | `tls.pinAndContinue` |
| 变更警告 | 若已记录的指纹发生变化，系统将触发高风险警告 | `tls.mismatchTitle` |
| 自定义 CA | 支持用户提供 PEM 格式的 CA 证书包进行校验 | `tls.useCustomCa` |

Sources: [README.zh-CN.md:38-39](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L38-L39), [src/tlmc_terminal/i18n/zh.py:78-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L78-L83)

### 证书异常处理流程
当 TLS 校验失败时，系统会提供多条路径供用户选择，以平衡安全与可用性。

```mermaid
sequenceDiagram
    participant U as 用户
    participant C as 客户端
    participant S as 服务器
    autonumber

    C->>+S: 发起 TLS 握手
    S-->>C: 返回证书 (自签名/不匹配)
    Note over C: 校验失败
    C->>U: 显示警告 (tls.untrustedTitle)
    alt 信任并固定
        U->>C: 点击 "信任并固定 SHA-256"
        C->>C: 将指纹存入本地配置
    else 使用自定义 CA
        U->>C: 提供 --ca-bundle 路径
        C->>S: 使用指定 CA 重新校验
    else 降级
        U->>C: 选择 "改用 HTTP 连接"
        C->>S: 发起非加密请求
    end
```

Sources: [src/tlmc_terminal/i18n/zh.py:78-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L78-L85), [src/tlmc_terminal/i18n/zh.py:503-510](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L503-L510)

## 凭据存储与环境集成

为了支持自动续登并保护敏感信息，TLMC Terminal 利用各操作系统的原生凭据库存储 Access Key 和 Token。

### 原生凭据库支持
系统根据运行平台自动选择最优的 Keyring 后端，确保密钥不以明文形式存储在磁盘上。

| 操作系统 | 后端实现类 | 存储位置 |
| :--- | :--- | :--- |
| **macOS** | `keyring.backends.macOS.Keyring` | macOS 钥匙串 (Keychain) |
| **Windows** | `keyring.backends.Windows.WinVaultKeyring` | Windows 凭据管理器 |
| **Ubuntu/Linux** | `keyring.backends.SecretService.Keyring` | GNOME Keyring / SecretService |

在无头（Headless）SSH 服务器上，系统会自动降级为内存临时会话，确保安全性。

Sources: [README.zh-CN.md:41-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L41-L46), [README.md:12-17](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L17)

### 命令行与环境变量
用户可以通过 CLI 参数或环境变量覆盖 API 发现与 TLS 行为：
- `--ca-bundle /path/to/ca.pem`：指定自定义 CA 证书包。
- `TLMC_CA_BUNDLE`：对应的环境变量。
- `--info`：打印当前正在使用的 Keyring 后端信息。

Sources: [README.zh-CN.md:28-32](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L28-L32), [README.md:34-38](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L34-L38)

## 总结

TLMC Terminal 的 API 发现与 TLS 策略通过自动化的协议探测和灵活的证书管理，解决了复杂网络环境下的接入难题。其核心的 TOFU 指纹钉扎机制在保证自签名证书可用性的同时，通过指纹变更预警提供了必要的安全防护。结合系统原生的凭据存储方案，该客户端为用户提供了一个既安全又便捷的自动化证明监控环境。

---

## 相关章节

- [身份验证与凭据存储](./03-auth-credential-management.md)
