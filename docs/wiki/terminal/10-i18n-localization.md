---
title: "I18n & Localization"
outline: deep
---

# I18n & Localization

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/i18n/translator.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py)
- [`src/tlmc_terminal/i18n/en.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py)
- [`src/tlmc_terminal/i18n/zh.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py)

</details>

The I18n (Internationalization) and Localization system in `tlmc-terminal` provides a robust framework for delivering a bilingual terminal user interface (TUI). It supports English (`en`) and Chinese (`zh`) languages, enabling seamless switching of UI text, status indicators, and formatted messages. The system is designed to ensure strict parity between language catalogs and provides automatic locale detection based on system environment variables.

## Architecture Overview

The localization architecture relies on a centralized `Translator` class that interfaces with static message catalogs. These catalogs are Python dictionaries containing key-value pairs where keys represent unique identifiers for UI strings and values are the localized templates.

### Core Components

| Component | Description |
| :--- | :--- |
| `Translator` | The primary engine for resolving keys into localized strings and formatting status messages. |
| `EN_MESSAGES` | The English message catalog containing templates for all UI elements. |
| `ZH_MESSAGES` | The Chinese message catalog, maintained with 1:1 key parity with the English version. |
| Locale Detection | Logic to determine the user's preferred language from environment variables like `LANG`. |

Sources: [src/tlmc_terminal/i18n/translator.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py), [src/tlmc_terminal/i18n/en.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py), [src/tlmc_terminal/i18n/zh.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py)

### Localization Flow

The following diagram illustrates how the application resolves a localized string during runtime.

```mermaid
graph TD
    App[App Initialization] --> Detect[Detect Locale]
    Detect --> Env{"Check TLMC_LANG / LC_ALL / LC_MESSAGES / LANG"}
    Env -->|zh_CN| SetZH["Set Locale to 'zh'"]
    Env -->|en_US| SetEN["Set Locale to 'en'"]
    SetZH --> Trans[Instantiate Translator]
    SetEN --> Trans
    Trans --> UI[UI Widget Request]
    UI --> GetKey["tr.t 'key'"]
    GetKey --> Lookup{Lookup in Catalog}
    Lookup --> Result[Return Localized String]
```

Sources: [src/tlmc_terminal/i18n/translator.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py#L1-L40), [tests/test_i18n_and_utils.py:24-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L24-L28)

## Message Catalogs and Parity

The system enforces strict parity between `en.py` and `zh.py`. Every key present in the English catalog must exist in the Chinese catalog, and placeholders (e.g., `{count}`, `{id}`) must match exactly to prevent runtime formatting errors.

### Key Categories
Messages are organized using a dot-notation prefix system to categorize UI sections:
*   `nav.*`: Navigation and routing labels.
*   `taskDetail.*`: Labels and buttons specific to the Task Detail view.
*   `stats.*`: Statistics window headers and data labels.
*   `common.*`: Reusable strings like "Required" or "Cancel".

Sources: [src/tlmc_terminal/i18n/en.py:462-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L484), [src/tlmc_terminal/i18n/en.py:589-625](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L589-L625), [tests/test_tui_stage4_lean_and_i18n.py:25-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L25-L35)

### Placeholder Validation
The test suite utilizes `string.Formatter().parse()` to extract and compare placeholders across languages, ensuring that a translation does not omit or rename a variable required by the application logic.

Sources: [tests/test_tui_stage4_lean_and_i18n.py:19-23](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L19-L23), [tests/test_tui_stage4_lean_and_i18n.py:29-32](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L29-L32)

## Status Formatting

Beyond simple string lookup, the `Translator` handles complex status formatting. This is particularly important for problem and task states (e.g., `PROVED`, `DISPROVED`, `IN_PROGRESS`).

### `format_status` Logic
The `format_status` method maps raw backend status enums through `_ZH_ENUM_LABELS` in `translator.py`. In the Chinese locale, enabling `show_raw_in_zh=True` joins the localized label and canonical enum with a middle dot (`f"{zh} · {raw}"`, e.g., `"待审批 · READY_TO_SUBMIT"`) to assist operators familiar with canonical pipeline states.

```mermaid
sequenceDiagram
    participant V as View
    participant T as Translator
    participant E as _ZH_ENUM_LABELS
    
    V->>+T: format_status("READY_TO_SUBMIT", show_raw_in_zh=True)
    T->>E: Lookup "READY_TO_SUBMIT"
    E-->>T: "待审批"
    Note right of T: Join with middle dot if locale is 'zh'
    T-->>V: "待审批 · READY_TO_SUBMIT"
```

Sources: [src/tlmc_terminal/i18n/translator.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py), [tests/test_i18n_and_utils.py:29-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L29-L30)

## Implementation Details

### Locale Detection
The `detect_default_locale` function inspects `("TLMC_LANG", "LC_ALL", "LC_MESSAGES", "LANG")` in priority order, selecting `zh` if the first non-empty variable starts with `"zh"`, and falling back to `locale.getlocale()` (defaulting to `en`).

Sources: [src/tlmc_terminal/i18n/translator.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/translator.py), [tests/test_i18n_and_utils.py:27-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L27-L28)

### Integration in TUI
The `tlmc-terminal` CLI allows users to override the detected locale using the `--lang` flag.

```bash
tlmc-terminal --lang zh --theme dark
```

Sources: [README.md:33-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L33-L45), [README.zh-CN.md:27-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L27-L35)

### Usage in Widgets
Widgets access the translator through the main application instance. The common pattern is to call `tr.t("key")` for static text or `tr.format_status(status)` for dynamic data.

Sources: [src/tlmc_terminal/ui/views/task_detail.py:230-235](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L230-L235), [src/tlmc_terminal/ui/views/problem_detail.py:192-195](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L192-L195)

## Summary

The I18n & Localization system provides a scalable way to manage bilingual support in a terminal environment. By enforcing strict key and placeholder parity through automated tests and providing specialized status formatting, the system ensures a consistent user experience across both English and Chinese locales while maintaining technical accuracy for developers and operators.

---

## Related Chapters

- [TUI Components & Theming](./09-tui-components-theming.md)
