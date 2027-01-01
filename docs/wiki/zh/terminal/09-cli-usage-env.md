---
title: "CLI 用法与环境变量"
outline: deep
---

# CLI 用法与环境变量

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/cli.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/cli.py)
- [`entrypoint.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/entrypoint.py)

</details>

`tlmc-terminal` 是一个面向 **TLMC AutoSolver** 项目的跨平台终端 (TUI) 客户端。它通过命令行界面 (CLI) 提供灵活的启动配置，并支持通过环境变量进行非交互式身份验证和系统配置。该工具旨在实现与 Web 控制面板 100% 的功能对齐，同时利用系统原生凭据库确保安全性。

Sources: [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L15), [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10)

## CLI 命令行参数

`tlmc-terminal` 提供了一系列参数用于控制连接行为、界面偏好以及会话管理。

### 核心连接参数

| 参数 | 描述 | 示例 |
| :--- | :--- | :--- |
| `--server` | 指定服务器地址（支持 IP、域名、`IP:Port` 或完整 URL）。支持自动探测协议。 | `--server 10.0.0.8:8080` |
| `--profile` | 按 ID 或标签激活已保存的服务器配置。 | `--profile prod` |
| `--ca-bundle` | 指定用于 TLS 校验的自定义 PEM 格式 CA 证书包。 | `--ca-bundle /path/to/ca.pem` |

Sources: [README.zh-CN.md:27-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L27-L40), [README.md:35-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L35-L45)

### 界面与会话管理

| 参数 | 描述 | 示例 |
| :--- | :--- | :--- |
| `--lang` | 覆盖界面语言（支持 `zh` 或 `en`）。 | `--lang zh` |
| `--theme` | 覆盖配色主题（支持 `dark`、`light` 或 `system`）。 | `--theme dark` |
| `--logout` | 清除当前活跃服务器保存的令牌或密钥。 | `--logout` |
| `--logout --all` | 清除所有已保存服务器配置的凭据。 | `--logout --all` |
| `--version` | 打印程序版本号。 | `--version` |
| `--info` | 打印操作系统、Python 环境及当前启用的 Keyring 后端信息。 | `--info` |

Sources: [README.zh-CN.md:41-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L41-L54), [src/tlmc_terminal/i18n/zh.py:25-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L25-L35)

## 环境变量支持

除了 CLI 参数外，系统还支持通过环境变量进行配置。这在自动化脚本或无头服务器环境中尤为有用。

| 环境变量 | 对应功能 |
| :--- | :--- |
| `TLMC_SERVER` | 默认连接的服务器地址。 |
| `TLMC_CA_BUNDLE` | 默认使用的自定义 CA 证书路径。 |
| `TLMC_ACCESS_KEY` | 用于身份验证的访问密钥。 |
| `TLMC_TOKEN` | 已获取的会话令牌。 |
| `TLMC_LANG` | 默认界面语言覆盖（`zh` 或 `en`，优先级高于 `LC_ALL` / `LANG`）。 |

Sources: [README.zh-CN.md:54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L54), [README.md:54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L54)

## 启动与连接逻辑

`tlmc-terminal` 在启动时会经历一个多阶段的探测与认证流程，包括智能协议发现和证书指纹钉扎 (TOFU)。

### 连接流程图

该流程描述了从输入服务器地址到进入 TUI 界面的逻辑：

```mermaid
graph TD
    A[启动程序] --> B{"是否存在 CLI 参数?"}
    B -- 是 --> C[应用 CLI 参数]
    B -- 否 --> D[检查环境变量]
    C --> E[检查 Keyring 凭据]
    D --> E
    E --> F["执行 /healthz 探测"]
    F --> G{"协议是否匹配?"}
    G -- 否 --> H["尝试 HTTP/HTTPS 切换"]
    G -- 是 --> I{"证书是否受信任?"}
    I -- 否 --> J[触发 TOFU 指纹钉扎]
    I -- 是 --> K[进入 TUI 主界面]
    J --> K
```

Sources: [README.zh-CN.md:17-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L17-L25), [src/tlmc_terminal/i18n/zh.py:75-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L75-L90)

### 智能协议发现 (Smart Discovery)

系统会自动探测目标服务器的 `80/443` 端口以及 `HTTP/HTTPS` 协议。在发送任何敏感凭据前，客户端会先通过免认证的 `GET /healthz` 端点进行健康检查。

Sources: [README.md:12-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L16), [src/tlmc_terminal/i18n/zh.py:70-74](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L70-L74)

## 系统凭据存储 (Keyring)

为了安全性，`tlmc-terminal` 不会将明文密钥写入磁盘，而是利用操作系统的原生凭据库：

*   **macOS**: 使用 macOS Keychain (`keyring.backends.macOS.Keyring`)。
*   **Windows**: 使用 Windows 凭据管理器 (`keyring.backends.Windows.WinVaultKeyring`)。
*   **Ubuntu/Linux**: 使用 GNOME Keyring 或 SecretService。在无头 SSH 环境下，会自动降级为内存临时会话。

Sources: [README.zh-CN.md:27-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L27-L35), [README.md:20-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L20-L25)

## TUI 内部快捷键与命令面板

进入 TUI 后，用户可以通过快捷键执行 CLI 类似的操作。

### 全局控制快捷键

| 快捷键 | 功能描述 |
| :--- | :--- |
| `Ctrl+P` | 打开命令面板（支持跳转、暂停、主题、语言切换、退出登录）。 |
| `r` / `F5` | 立即刷新全局遥测数据与当前视图。 |
| `[` / `Ctrl+B` | 折叠或展开左侧导航栏。 |
| `y` | 复制当前选中 ID 或片段（支持系统剪贴板与 SSH OSC 52）。 |
| `o` | 在外部浏览器中打开链接或 PDF。 |

Sources: [src/tlmc_terminal/i18n/zh.py:476-490](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L476-L490), [tests/test_tui_stage4_lean_and_i18n.py:100-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L100-L110)

### 交互序列：切换语言与主题

```mermaid
sequenceDiagram
    participant U as 用户
    participant T as TUI 引擎
    participant I as i18n 模块
    participant S as 渲染引擎
    
    U->>+T: 按下 Ctrl+P
    T->>+I: 请求可用命令列表
    I-->>T: 返回 "切换语言", "切换主题" 等
    deactivate T
    T->>U: 显示命令面板
    U->>T: 选择 "切换语言 (zh)"
    T->>+I: 设置 Locale 为 zh
    I-->>T: 加载 ZH_MESSAGES
    T->>+S: 触发全局重绘
    S-->>T: 更新界面文本
    T-->>U: 界面显示为中文
```

Sources: [src/tlmc_terminal/i18n/zh.py:495-510](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L495-L510), [src/tlmc_terminal/i18n/en.py:501-515](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L501-L515), [tests/test_tui_stage4_lean_and_i18n.py:105-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L105-L113)

## 总结

`tlmc-terminal` 的 CLI 与环境变量系统提供了强大的配置能力，既满足了日常交互使用的便捷性（通过 `Ctrl+P` 和自动重连），也兼顾了自动化环境下的安全性（通过 Keyring 和环境变量）。其核心的智能探测机制确保了在复杂的网络环境下（如自签名证书或非标准端口）依然能够稳定连接。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L10), [README.md:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L5)
