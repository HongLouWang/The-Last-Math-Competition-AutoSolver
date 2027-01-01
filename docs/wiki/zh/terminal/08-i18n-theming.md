---
title: "多语言与主题系统"
outline: deep
---

# 多语言与主题系统

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/i18n/translator.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py)
- [`src/tlmc_terminal/i18n/zh.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py)
- [`src/tlmc_terminal/ui/theme.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py)

</details>

多语言（i18n）与主题系统是 tlmc-terminal 的核心交互基础，旨在为全球用户提供一致且可定制的终端用户界面（TUI）。该系统基于 Python 的 Rich 和 Textual 库构建，实现了中英文双语的实时切换，并支持深色、浅色及系统自适应三种主题模式。

该系统不仅负责静态文本的翻译，还处理动态占位符注入、日期时间格式化以及针对终端环境优化的 UI 布局自适应。

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [README.zh-CN.md:1-32](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L32)

## 多语言（i18n）架构

多语言系统采用中心化的翻译器模式，通过键值对映射实现 UI 文本的解耦。

### 核心组件与流程

系统主要由 `Translator` 类驱动，它负责加载不同语言的字典文件（如 `zh.py` 和 `en.py`），并根据当前区域设置（Locale）返回对应的文本。

```mermaid
graph TD
    A[应用启动]
    A --> B{"按序检测 TLMC_LANG / LC_ALL / LC_MESSAGES / LANG"}
    B -->|"首项以 zh 开头"| C["初始化 Translator: zh"]
    B -->|其他| D["初始化 Translator: en"]
    C --> E[加载 ZH_MESSAGES]
    D --> F[加载 EN_MESSAGES]
    E --> G[UI 组件调用 .t 方法]
    F --> G
    G --> H[返回格式化文本]
```

Sources: [src/tlmc_terminal/i18n/translator.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py), [tests/test_i18n_and_utils.py:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L15-L25)

### 语言包定义与校验

语言包以 Python 字典形式存储，确保了类型安全和快速访问。为了保证中英文功能的 100% 对齐，系统在测试阶段会进行严格的键值对匹配检查。

| 特性 | 描述 | 源代码引用 |
| :--- | :--- | :--- |
| **键值对对齐** | 确保 `EN_MESSAGES` 和 `ZH_MESSAGES` 拥有完全相同的 Key | [tests/test_tui_stage4_lean_and_i18n.py:32-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L32-L40) |
| **占位符校验** | 检查翻译字符串中的 `{id}`、`{count}` 等占位符在各语言中是否一致 | [tests/test_tui_stage4_lean_and_i18n.py:42-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L42-L45) |
| **动态注入** | 支持使用 `.format()` 语法在运行时注入动态数据 | [src/tlmc_terminal/i18n/zh.py:605-615](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L605-L615) |

### 自动探测逻辑

系统按 `("TLMC_LANG", "LC_ALL", "LC_MESSAGES", "LANG")` 的优先级依次检查环境变量，若均未设置则回退检查 `locale.getlocale()`：

```python
def detect_default_locale(env: Mapping[str, str] | None = None) -> Locale:
    source = os.environ if env is None else env
    for key in ("TLMC_LANG", "LC_ALL", "LC_MESSAGES", "LANG"):
        val = source.get(key, "").strip().lower()
        if val:
            return "zh" if val.startswith("zh") else "en"
    # 回退至 locale.getlocale()，默认返回 "en"
```
Sources: [tests/test_i18n_and_utils.py:23-24](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L23-L24)

## 主题系统

主题系统提供了三种视觉模式，以适应不同的终端环境和用户偏好。

### 主题模式分类

1.  **深色模式 (Dark)**：默认模式，适用于大多数编程终端。
2.  **浅色模式 (Light)**：适用于高亮度环境。
3.  **系统模式 (System)**：跟随宿主操作系统的颜色偏好。

Sources: [README.md:25-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L25-L28), [src/tlmc_terminal/i18n/zh.py:27-29](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L27-L29)

### 响应式布局自适应

除了颜色主题，系统还根据终端宽度（列数）进行三档布局调整：
-   **宽屏 (>=120 列)**：显示完整侧边栏和多列数据。
-   **中屏 (90–119 列)**：折叠部分非核心信息。
-   **窄屏 (<90 列)**：切换为紧凑型单列布局。

Sources: [README.md:25-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L25-L28), [README.zh-CN.md:25-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L25-L28)

## 交互控制与快捷键

多语言与主题的切换可以通过 TUI 界面或命令行参数进行控制。

### 命令行参数
用户可以在启动时强制指定语言和主题：
-   `--lang zh`: 强制使用中文界面。
-   `--theme dark`: 强制使用深色主题。

Sources: [README.md:38-42](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L38-L42), [README.zh-CN.md:38-42](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L38-L42)

### 命令面板 (Command Palette)
通过 `Ctrl+P` 唤起命令面板，用户可以实时执行以下操作：
-   `cmd.toggleLocale`: 在 EN / 中文之间切换。
-   `cmd.cycleTheme`: 循环切换深色、浅色和系统主题。

Sources: [src/tlmc_terminal/i18n/zh.py:485-493](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L485-L493), [src/tlmc_terminal/i18n/en.py:470-475](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L470-L475)

## 翻译示例与占位符

系统支持复杂的统计信息渲染，利用占位符实现精确的数据展示。

```python
# 摘自 src/tlmc_terminal/i18n/zh.py
"stats.usage": "用量：总 token {total}（输入 {input} / 输出 {output}）· 费用 ${cost} · 运行 {runs}",
"stats.perTask": "每个 task（{n} 个）：token {tokens} · 费用 ${cost} · 耗时 {dur}s",
```
Sources: [src/tlmc_terminal/i18n/zh.py:610-612](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L610-L612)

## 总结

tlmc-terminal 的多语言与主题系统通过严格的自动化测试（如 `test_stage4_i18n_en_zh_strict_parity`）确保了中英文界面的功能对齐。其架构设计充分考虑了终端环境的特殊性，通过环境变量探测、响应式布局和系统原生凭据库集成，为用户提供了原生且流畅的跨平台交互体验。

Sources: [tests/test_tui_stage4_lean_and_i18n.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L1-L10), [README.md:10-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L10-L15)
