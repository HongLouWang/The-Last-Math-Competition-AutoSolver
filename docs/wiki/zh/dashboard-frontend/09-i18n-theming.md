---
title: "多语言与主题系统"
outline: deep
---

# 多语言与主题系统

<details>
<summary>关联源码文件</summary>

- [`src/i18n/I18nContext.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/I18nContext.tsx)
- [`src/i18n/messages/zh.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts)
- [`src/app/ThemeContext.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/ThemeContext.tsx)
- [`index.html`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/index.html)

</details>

TLMC AutoSolver Dashboard 前端实现了一套完整的多语言（Internationalization, i18n）与主题切换系统。该系统旨在为用户提供一致的视觉体验和本地化支持，同时确保在不同环境下的可访问性。系统核心依赖于 `localStorage` 进行状态持久化，并通过 CSS 变量实现零运行时的样式切换。

## 1. 多语言系统 (i18n)

多语言系统支持英文（默认）与简体中文的实时切换。系统不仅涵盖了静态文本的翻译，还处理了复杂的业务逻辑翻译，如状态枚举、审计日志和动态错误提示。

### 1.1 架构与实现
前端通过 `tlmc.locale` 键值将语言首选项持久化在 `localStorage` 中。技术实现上，系统保留了规范的技术枚举名和点分配置路径，确保在不同语言下底层逻辑的一致性。

```mermaid
graph TD
    A[用户切换语言] --> B{更新状态}
    B --> C["localStorage: tlmc.locale"]
    B --> D[I18nProvider 状态更新]
    D --> E[重新渲染 UI 组件]
    E --> F["加载 zh.ts / en.ts 资源"]
    F --> G[显示本地化文本]
```
Sources: [README.zh-CN.md:68-71](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L68-L71), [src/i18n/messages/zh.ts:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1-L20)

### 1.2 关键特性
*   **双语支持**：内置英文 (`en`) 和简体中文 (`zh`)。
*   **状态枚举映射**：`StatusBadge` 等组件支持将后端返回的原始枚举值（如 `READY_TO_SUBMIT`）映射为本地化标签（如“待审批”），并可选同时显示原始值。
*   **动态插值**：支持在翻译字符串中使用变量占位符，例如 `config.unsavedCount` 对应“有 {count} 项未保存更改”。

Sources: [src/i18n/messages/zh.ts:395](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L395), [src/components/domain/DomainComponents.test.tsx:28-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/DomainComponents.test.tsx#L28-L43)

### 1.3 翻译资源分布
主要的中文翻译资源存储在 `src/i18n/messages/zh.ts` 中，按功能模块划分为多个命名空间：

| 命名空间 | 描述 |
| :--- | :--- |
| `common` | 通用操作按钮（保存、取消、重试等） |
| `auth` | 访问密钥门禁与登录错误提示 |
| `nav` | 侧边栏导航菜单项 |
| `config` | 系统配置、受保护项审计与变更记录 |
| `routing` | 模型路由、配置档 (Profiles) 与角色分配 |
| `taskDetail` | 任务流水线、Agent 轨迹与确定性检查矩阵 |

Sources: [src/i18n/messages/zh.ts:4-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L4-L100), [src/i18n/messages/zh.ts:392-550](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L392-L550), [src/i18n/messages/zh.ts:856-945](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L856-L945)

## 2. 主题系统 (Theme System)

系统提供“三态主题”切换功能，支持深色碳黑（Dark Carbon）、浅色学术纸张（Light Academic Paper）以及跟随系统设置。

### 2.1 主题定义与 CSS 变量
主题切换完全基于 CSS 变量（Custom Properties）实现。通过在 HTML 根元素或特定容器上切换 `data-theme` 属性来触发样式变更。

```mermaid
graph TD
    A[Theme Switcher] --> B{选择模式}
    B --> C["dark: 碳黑主题"]
    B --> D["light: 学术纸张主题"]
    B --> E["system: 媒体查询检测"]
    C --> F["设置 data-theme='dark'"]
    D --> G["设置 data-theme='light'"]
    F --> H[应用 tokens.css 变量]
    G --> I[应用 tokens.css 变量]
```
Sources: [src/styles/tokens.css:1-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L65), [README.zh-CN.md:64-67](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L64-L67)

### 2.2 核心设计令牌 (Design Tokens)
系统在 `src/styles/tokens.css` 中定义了精细的颜色与字体规范：

| 变量类别 | 深色模式 (Dark) | 浅色模式 (Light) |
| :--- | :--- | :--- |
| `--bg-canvas` | `#09090b` (碳黑) | `#fafafa` (浅灰) |
| `--bg-surface` | `#121215` | `#ffffff` |
| `--accent-primary` | `#10b981` (翠绿) | `#059669` |
| `--fg-primary` | `#fafafa` | `#09090b` |
| `--status-ok-fg` | `#34d399` | `#065f46` |

Sources: [src/styles/tokens.css:10-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L10-L60)

### 2.3 字体与静态资源
为了实现零外部 CDN 依赖，系统将所有字体资源本地化打包：
*   **无衬线字体**：`Geist Variable`，用于主要 UI 文本。
*   **等宽字体**：`JetBrains Mono Variable`，用于代码、日志及数学公式源码。
*   **数学渲染**：集成 `KaTeX` 字体，用于渲染复杂的数学猜想陈述。

Sources: [package.json:32-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L32-L33), [src/styles/tokens.css:6-9](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L6-L9), [README.zh-CN.md:72-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L72-L75)

## 3. 系统集成与初始化

### 3.1 初始化流程
主题与语言的初始化在页面首帧绘制前完成，以避免界面闪烁（FOUC）。

```mermaid
sequenceDiagram
    participant Browser as 浏览器
    participant Storage as LocalStorage
    participant DOM as Document Root
    
    Browser->>+Storage: 读取 tlmc.theme & tlmc.locale
    Storage-->>Browser: 返回用户首选项
    alt 存在主题偏好
        Browser->>DOM: 设置 [data-theme] 属性
    else 无偏好
        Browser->>DOM: 默认应用 dark
    end
    Browser->>DOM: 初始化 I18nContext
```
Sources: [README.zh-CN.md:66-67](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L66-L67), [README.md:76-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L76-L78)

### 3.2 自动化测试保障
系统通过 `Vitest` 和 `React Testing Library` 确保多语言渲染的正确性。测试用例涵盖了：
*   **无硬编码检测**：验证中文模式下不应出现硬编码的英文文本。
*   **交互验证**：模拟用户修改配置后，验证“未保存更改”提示条（UnsavedChangesBar）是否正确显示本地化内容。
*   **安全隔离**：验证受保护项在解锁状态下的本地化提示。

Sources: [src/features/config/ConfigFullCoverage.test.tsx:208-227](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L208-L227), [src/components/domain/DomainComponents.test.tsx:28-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/DomainComponents.test.tsx#L28-L43)

## 4. 总结
多语言与主题系统是 TLMC Dashboard 前端架构的基础设施。通过 `localStorage` 的持久化、CSS 变量的解耦设计以及本地化资源的静态打包，系统在保证高性能的同时，提供了灵活的个性化配置能力。这种设计确保了在隔离环境（如无外网 Docker 部署）下，用户依然能获得完整的双语和视觉体验。

Sources: [README.zh-CN.md:72-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L72-L75), [src/styles/tokens.css:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L10)

---

## 相关章节

- [UI 组件库与设计规范](./08-component-library.md)
