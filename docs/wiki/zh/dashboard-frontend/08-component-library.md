---
title: "UI 组件库与设计规范"
outline: deep
---

# UI 组件库与设计规范

<details>
<summary>关联源码文件</summary>

- [`src/components/ui/Button.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/ui/Button.tsx)
- [`src/components/domain/MarkdownMath.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/MarkdownMath.tsx)
- [`src/styles/tokens.css`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css)

</details>

TLMC AutoSolver Dashboard 的 UI 架构基于 React 19、Tailwind CSS 4.0 和一系列高度定制的原子组件构建。该设计规范旨在为复杂的数学竞赛自动化求解过程提供清晰、专业且具备学术感的视觉呈现，同时确保在深色（Dark Carbon）和浅色（Light Academic Paper）模式下的一致性体验。

## 视觉风格与设计令牌 (Design Tokens)

系统的视觉基础由 CSS 变量定义的令牌系统驱动，支持三态主题切换（深色、浅色、跟随系统）。

### 核心调色板
系统采用了语义化的颜色命名，确保在不同主题下功能逻辑的一致性。

| 类别 | 变量名 | 深色模式 (Dark Carbon) | 浅色模式 (Light Academic) |
| :--- | :--- | :--- | :--- |
| **画布背景** | `--bg-canvas` | `#09090b` | `#fafafa` |
| **表面背景** | `--bg-surface` | `#121215` | `#ffffff` |
| **主文字** | `--fg-primary` | `#fafafa` | `#09090b` |
| **主色调** | `--accent-primary` | `#10b981` (Emerald) | `#059669` |
| **边框** | `--border-subtle` | `#27272a` | `#e4e4e7` |

Sources: [src/styles/tokens.css:1-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L75)

### 字体系统
为了兼顾阅读体验与代码调试，系统集成了零外部 CDN 的自托管字体：
*   **无衬线字体**: `Geist Variable`，用于界面文字。
*   **等宽字体**: `JetBrains Mono Variable`，用于 ID、Token 计数及代码块。
*   **数学公式**: 集成 `KaTeX` 专用字体，确保数学符号的精确排版。

Sources: [src/styles/tokens.css:4-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L4-L10), [package.json:33-34](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L33-L34)

---

## 核心组件架构

### 1. 状态徽章 (StatusBadge)
`StatusBadge` 是系统中最重要的视觉反馈组件之一，用于展示任务、PR 和命题的生命周期状态。它支持双语显示，并能同时展示本地化标签与原始枚举值。

```mermaid
graph TD
    A[Status Value] --> B{Theme Mode}
    B -->|Dark| C[Semi-transparent BG]
    B -->|Light| D[Solid Light BG]
    C --> E[StatusBadge Component]
    D --> E
    E --> F[Localized Label]
    E --> G[Canonical Tooltip]
```

Sources: [src/components/domain/StatusBadge.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/StatusBadge.tsx), [src/components/domain/DomainComponents.test.tsx:31-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/DomainComponents.test.tsx#L31-L43)

### 2. 响应式数据表格 (ResponsiveTable)
针对移动端和桌面端的差异化展示，`ResponsiveTable` 实现了双重渲染逻辑：
*   **桌面端**: 标准 HTML `<table>` 结构，支持自定义列渲染。
*   **移动端**: 自动转换为卡片流布局（Card Stream），通过 `renderMobileCard` 属性定义。

Sources: [src/components/domain/ResponsiveTable.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/ResponsiveTable.tsx), [src/components/domain/DomainComponents.test.tsx:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/DomainComponents.test.tsx#L45-L55)

### 3. 数学公式渲染 (MarkdownMath)
该组件结合了 `react-markdown` 和 `rehype-katex`，专门用于渲染包含 LaTeX 语法的数学命题。为了安全性，它在渲染前会过滤掉 `script` 和 `img` 等潜在的 XSS 攻击标签。

Sources: [src/components/domain/MarkdownMath.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/MarkdownMath.tsx), [src/components/domain/DomainComponents.test.tsx:18-29](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/DomainComponents.test.tsx#L18-L29), [package.json:42-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L42-L45)

---

## 国际化 (i18n) 规范

系统内置了完善的中英文双语支持，所有界面字符串均通过 `useI18n` 钩子进行管理。

### 翻译键值结构
翻译文件（如 `zh.ts`）严格对应功能模块：
*   `common.*`: 通用操作（保存、取消、重试）。
*   `nav.*`: 侧边栏与导航。
*   `config.*`: 复杂的系统配置项描述。
*   `taskDetail.*`: 任务执行轨迹与 Token 消耗明细。

Sources: [src/i18n/messages/zh.ts:1-107](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1-L107), [src/i18n/messages/zh.ts:922-1015](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L922-L1015)

---

## 交互与反馈规范

### 按钮与操作
`Button` 组件提供 4 种标准变体（`ButtonVariant`）以区分操作优先级：
*   **`primary`**: 关键主动作（如“解锁进入”、“保存更改”）。
*   **`secondary`**: 常规次要动作（如“刷新”、“重置筛选”）。
*   **`ghost`**: 轻量内联辅助动作（如“复制 ID”、图标按钮）。
*   **`danger`**: 高风险或破坏性动作（如“吊销会话”、“移除账号”）。

Sources: [src/components/ui/Button.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/ui/Button.tsx), [src/features/github/GitHubPage.tsx:322-330](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/github/GitHubPage.tsx#L322-L330)

### 确认对话框 (ConfirmDialog)
对于高风险操作（如“移除账号”、“同步所有任务”），系统强制使用 `ConfirmDialog` 进行二次确认，并支持在受保护配置变更时要求填写“变更原因”。

```mermaid
sequenceDiagram
    participant U as User
    participant C as Component
    participant D as ConfirmDialog
    participant A as API
    
    U->>C: Click Delete/Save Protected
    C->>+D: Open Dialog
    opt If Protected
        U->>D: Enter Reason & Check Confirm
    end
    U->>D: Click Confirm
    D->>+A: POST /api/v1/...
    A-->>D: Success
    deactivate D
    D-->>C: Close & Reload
```

Sources: [src/features/config/ConfigFullCoverage.test.tsx:179-204](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L204), [src/i18n/messages/zh.ts:435-445](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L435-L445)

---

## 总结
本项目的 UI 组件库通过严格的 Design Tokens 和响应式设计，解决了数学竞赛自动化平台中信息密度高、状态切换频繁的痛点。通过自托管资源和健壮的国际化支持，确保了系统在各种网络环境和语言偏好下的专业性。

---

## 相关章节

- [多语言与主题系统](./09-i18n-theming.md)
