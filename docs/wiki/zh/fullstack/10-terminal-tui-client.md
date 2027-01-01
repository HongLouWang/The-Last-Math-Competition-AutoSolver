---
title: "Terminal TUI 终端客户端"
outline: deep
---

# Terminal TUI 终端客户端

<details>
<summary>关联源码文件</summary>

- [`terminal/src/tlmc_terminal/ui/app.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py)
- [`terminal/src/tlmc_terminal/api/client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/client.py)
- [`terminal/src/tlmc_terminal/auth/keyring_store.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/auth/keyring_store.py)

</details>

Terminal TUI 是为 **TLMC AutoSolver** 项目开发的跨平台终端界面客户端。它基于 Python 的 **Rich** 和 **Textual** 库构建，旨在为开发者和运维人员提供一个高效、轻量且与 Web Dashboard 功能 100% 对齐的交互环境。

该客户端支持 macOS、Windows 和 Ubuntu 系统，并可通过 PyInstaller 打包为独立的单文件可执行程序。它不仅提供了完整的监控视图（如任务流水线、Agent 追踪、KPI 统计），还集成了复杂的控制功能（如 AI 路由配置、GitHub 凭据管理、系统守护进程控制）。

Sources: [terminal/README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L15), [terminal/README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10)

## 核心架构与技术栈

Terminal TUI 采用了现代化的终端 UI 框架，并针对安全性和易用性进行了深度优化。其架构设计确保了在不同操作系统下的原生体验。

### 技术组件
- **UI 框架**: 使用 `Textual` 处理异步交互逻辑，`Rich` 负责终端文本的美化与渲染。
- **凭据存储**: 集成系统原生 Keyring（macOS Keychain, Windows Credential Manager, GNOME Keyring），确保访问密钥（Access Key）不以明文形式存放在磁盘。
- **通信协议**: 通过 HTTPS/HTTP 与后端通信，支持 **TOFU (Trust On First Use)** SHA-256 证书指纹钉扎，增强了自签名证书环境下的安全性。

Sources: [terminal/README.zh-CN.md:17-24](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L17-L24), [terminal/README.md:17-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L17-L25)

### 认证与连接流程
下图展示了客户端启动并连接到远程服务器的逻辑流程：

```mermaid
graph TD
    Start[启动 tlmc-terminal] --> CheckProfile{"是否存在已保存配置?"}
    CheckProfile -- 是 --> LoadKeyring[从系统凭据库加载 Token]
    CheckProfile -- 否 --> InputServer[输入服务器地址]
    InputServer --> ProbeHealth["探测 /healthz"]
    ProbeHealth --> CheckTLS{"TLS 证书受信任?"}
    CheckTLS -- 否 --> TOFU[显示指纹并由用户固定]
    CheckTLS -- 是 --> InputKey[输入 Access Key]
    TOFU --> InputKey
    LoadKeyring --> VerifySession[验证会话有效性]
    InputKey --> VerifySession
    VerifySession -- 成功 --> LaunchUI[进入 TUI 主界面]
    VerifySession -- 失败 --> InputKey
```
Sources: [terminal/README.zh-CN.md:17-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L17-L20), [terminal/src/tlmc_terminal/i18n/zh.py:52-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L52-L85)

## 功能模块

客户端划分为两个主要维度：**监控（Monitor）** 与 **控制（Control）**，完整覆盖后端全部 **79** 个 HTTP 端点（70 条 `/api/v1/*` Facade 路由 + 9 条认证/审计/PDF/健康检查路由）。

### 监控视图
| 视图名称 | 功能描述 | 关键特性 |
| :--- | :--- | :--- |
| **Overview** | 核心 KPI 概览 | 生命周期漏斗、活跃任务、推理额度池 |
| **Problems** | 题目管理 | Markdown 渲染、LaTeX 公式切换、分诊评估 |
| **Tasks** | 任务详情 | 4 标签页布局、Agent Trace（含 6 维 Token 统计）、PDF 预览 |
| **Statistics** | 时间范围统计分析 | `all` / `24h` / `7d` / `30d` 与自定义时间窗的产出、Token 与美元花费细分 |
| **Activity** | 审计与日志 | 实时事件流、系统审计日志记录 |

Sources: [terminal/README.zh-CN.md:33-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L33-L40), [terminal/src/tlmc_terminal/i18n/zh.py:100-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L100-L110)

### 控制与配置
客户端提供了深度的系统管理能力，特别是针对 AI 路由和 GitHub 凭据的配置：
- **AI & Routing**: 四页签工作台，管理 Provider 模型单价、账号配额、Profile 预设及角色路由拓扑。
- **GitHub Pool**: 独立的 PAT 凭据池，支持同步与提交权限的细粒度控制。
- **System**: 监控守护进程心跳、Redis 水位线及会话吊销。

Sources: [terminal/README.zh-CN.md:41-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L41-L45), [terminal/src/tlmc_terminal/i18n/zh.py:476-512](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L476-L512)

## 交互与快捷键

为了提升终端操作效率，客户端设计了丰富的快捷键体系和自适应布局。

### 快捷键映射
| 快捷键 | 动作 |
| :--- | :--- |
| `1` - `0` | 快速切换主视图（1: Overview, 7: AI & Routing, 0: Config） |
| `Ctrl + P` | 打开命令面板（支持跳转、主题切换、语言切换） |
| `g` | 快速跳转至 GitHub PAT 池 |
| `r` / `F5` | 强制刷新当前视图及全局遥测数据 |
| `y` | 复制当前选中的 ID 或代码片段（支持 OSC 52 远程复制） |
| `/` | 聚焦搜索或过滤器输入框 |

Sources: [terminal/src/tlmc_terminal/i18n/en.py:462-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L484), [terminal/src/tlmc_terminal/i18n/zh.py:476-512](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L476-L512)

### 响应式布局
客户端支持三档终端宽度自适应：
- **宽屏 (>=120 列)**: 显示完整侧边栏与多列详情。
- **中等 (90–119 列)**: 压缩侧边栏，优化信息密度。
- **窄屏 (<90 列)**: 自动折叠侧边栏，切换为单列移动端风格布局。

Sources: [terminal/README.md:17-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L17-L33), [terminal/README.zh-CN.md:46-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L46-L50)

## 部署与开发

### 命令行用法
```bash
# 基础启动
tlmc-terminal

# 指定服务器与语言主题
tlmc-terminal --server 10.0.0.8:8080 --lang zh --theme dark

# 凭据管理
tlmc-terminal --logout --all
```
Sources: [terminal/README.zh-CN.md:52-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L52-L54)

### 构建工作流
项目通过 GitHub Actions 实现了自动化构建：
1. **CI**: 执行 Gitleaks 密钥扫描与 `pytest` 单元测试。
2. **Build**: 在 macOS、Windows 和 Ubuntu 上利用 PyInstaller 生成二进制文件。
3. **Bundle**: 汇总三大平台产物并生成 `SHA256SUMS.txt` 校验文件。

Sources: [terminal/README.zh-CN.md:54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L54), [terminal/README.md:35-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L35-L54)

## 总结
Terminal TUI 不仅仅是一个简单的命令行工具，它是 TLMC AutoSolver 全栈架构中的重要组成部分。通过与后端 Redis Streams 控制通道的签名通信，它实现了与 Web 端完全一致的操控体验，同时利用终端特有的快捷键和原生凭据存储，为专业用户提供了更安全、更高效的运维手段。

Sources: [core/README.zh-CN.md:142-182](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L142-L182), [core/AGENTS.zh-CN.md:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L30)

---

## 相关章节

- [React Web 控制台前端](./09-dashboard-web-frontend.md)
