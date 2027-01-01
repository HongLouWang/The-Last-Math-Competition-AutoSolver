---
title: "终端 Shell 与导航控制"
outline: deep
---

# 终端 Shell 与导航控制

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/ui/shell.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py)
- [`src/tlmc_terminal/ui/theme.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py)

</details>

TLMC AutoSolver Terminal 是一个基于 Python **Rich + Textual** 构建的跨平台 TUI（终端用户界面）客户端。其核心设计目标是与 Web 控制台保持 100% 的功能对齐，同时利用终端的特性提供高效的导航与控制体验。该系统通过响应式布局、多维快捷键和命令面板（Command Palette），实现了对复杂自动化证明流水线的深度监控与管理。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L10), [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10)

## 1. 导航架构与视图组织

终端 Shell 采用多层级视图组织架构，将功能划分为“监控”与“控制”两大核心板块。用户可以通过侧边栏导航或数字快捷键在不同的功能模块间快速切换。

### 1.1 视图分类
系统共对接 79 个后端 HTTP 端点（70 个 Facade 路由 + 9 个鉴权/审计/PDF/健康检查路由），12 个主要视图如下：

| 分类 | 视图名称 | 功能描述 | 快捷键 |
| :--- | :--- | :--- | :--- |
| **监控 (Monitor)** | Overview | 核心 KPI、生命周期漏斗、活跃任务与配额池 | `1` |
| | Problems | 题库列表、分诊状态、Markdown/LaTeX 切换 | `2` |
| | Tasks | 任务流水线、产物浏览、Agent 轨迹、事件日志 | `3` |
| | Pull Requests | PR 状态跟踪、提交链、评审评论 | `4` |
| | Context | 全文检索归档的 Agent 步骤 | `5` |
| | Activity | 实时事件流与审计日志 | `6` |
| | Statistics | 命题结果、用量统计、成功率分析 | `s` |
| **控制 (Control)** | AI & Routing | 供应商、账号池、配置集与角色路由编排 | `7` |
| | GitHub | GitHub PAT 凭据池与 Fork 仓库管理 | `g` |
| | Rework | PR 返工策略中心与拒稿跟踪 | `8` |
| | System | 守护进程监控、Redis 水位、会话管理 | `9` |
| | Config | 系统参数、安全配置、修订差异对比 | `0` |

Sources: [src/tlmc_terminal/i18n/zh.py:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L1-L25), [src/tlmc_terminal/i18n/zh.py:455-465](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L455-L465), [README.zh-CN.md:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L15-L25)

### 1.2 导航流程
导航控制逻辑支持从列表视图到详情视图的深度跳转（如从 Context 检索直接跳转至 Task Trace）。

```mermaid
graph TD
    Main[App Shell] --> Nav[导航控制层]
    Nav --> Monitor[监控板块]
    Nav --> Control[控制板块]
    
    Monitor --> Overview[总览 1]
    Monitor --> Problems[题库 2]
    Monitor --> Tasks[任务 3]
    
    Problems --> ProbDetail[题目详情]
    Tasks --> TaskDetail[任务详情]
    
    Control --> AIRouting[AI路由 7]
    Control --> Config[配置中心 0]
    
    subgraph Global[全局控制]
        CmdP[Ctrl+P 命令面板]
        HotKey["数字/字母快捷键"]
    end
    
    Global -.-> Nav
```

Sources: [src/tlmc_terminal/i18n/zh.py:455-470](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L455-L470), [README.md:18-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L18-L25)

## 2. 交互控制与快捷键系统

系统提供了丰富的键盘驱动交互模式，旨在减少鼠标依赖，提升运维效率。

### 2.1 全局控制快捷键
| 快捷键 | 功能描述 |
| :--- | :--- |
| `Ctrl+P` | 唤起命令面板，支持跳转、切换主题/语言、退出登录 |
| `[` / `Ctrl+B` | 折叠或展开左侧导航栏 |
| `r` / `F5` | 立即刷新全局遥测数据与当前活动视图 |
| `Esc` | 关闭当前抽屉、弹窗或返回上一级页面 |
| `/` | 快速聚焦当前页面的搜索或过滤输入框 |
| `y` | 复制选中 ID 或片段（支持系统剪贴板 + OSC 52） |
| `o` | 在外部系统浏览器中打开链接或 PDF |
| `?` | 显示/隐藏快捷键帮助速查表 |

Sources: [src/tlmc_terminal/i18n/zh.py:465-480](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L465-L480), [src/tlmc_terminal/i18n/en.py:470-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L470-L484)

### 2.2 命令面板 (Command Palette)
命令面板是 Shell 的核心调度中心，允许执行带参数的指令：
- **跳转控制**: `cmd.navigateTo` 允许快速切换至指定路由。
- **暂停级别**: 支持 `none`（恢复）、`drain`（排空）、`stop`（立即停止）三种调度状态切换。
- **环境切换**: 动态切换 `EN/中文` 语言及 `Dark/Light/System` 主题。

Sources: [src/tlmc_terminal/i18n/zh.py:495-515](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L495-L515), [tests/test_tui_stage4_lean_and_i18n.py:100-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L100-L110)

## 3. 响应式布局与适配

终端 Shell 具备三档宽度自适应布局，确保在不同尺寸的终端模拟器下均能正常显示。

- **宽屏 (>=120 cols)**: 显示完整侧边栏、多列数据表格及详情侧滑抽屉。
- **中屏 (90–119 cols)**: 侧边栏自动折叠为图标模式，表格列进行精简。
- **窄屏 (<90 cols)**: 隐藏非核心列，采用堆叠式布局。

Sources: [README.md:26-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L26-L28), [README.zh-CN.md:24-26](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L24-L26)

## 4. 国际化 (i18n) 与本地化

Shell 实现了完整的国际化支持，通过 `Translator` 类动态加载语言包。

- **多语言包**: 核心字典定义在 `src/tlmc_terminal/i18n/zh.py` 和 `en.py` 中。
- **动态切换**: 支持在运行时通过快捷键或命令面板无缝切换界面语言，无需重启应用。
- **测试覆盖**: 通过 `test_stage4_zh_locale_shell_and_help_modal` 验证了中文环境下的 UI 渲染与交互逻辑。

Sources: [src/tlmc_terminal/i18n/zh.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py), [src/tlmc_terminal/i18n/en.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py), [tests/test_tui_stage4_lean_and_i18n.py:95-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L95-L105)

## 5. 跨平台兼容性与部署

终端 Shell 针对不同操作系统进行了底层适配：

- **凭据存储**: 
  - macOS 使用 Keychain。
  - Windows 使用 Credential Manager。
  - Linux 使用 GNOME Keyring，并在 SSH 环境下支持降级至内存存储。
- **剪贴板**: 支持原生剪贴板与 **OSC 52** 协议，确保在远程 SSH 会话中也能实现双向复制。
- **打包**: 通过 PyInstaller 打包为 macOS、Windows、Ubuntu 的独立单文件可执行程序。

Sources: [README.zh-CN.md:10-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L10-L15), [tests/test_i18n_and_utils.py:50-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L50-L55)

---

## 相关章节

- [系统架构设计](./02-system-architecture.md)
- [视图组件详解](./07-view-components.md)
