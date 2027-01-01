---
title: "CI/CD 与构建流程"
outline: deep
---

# CI/CD 与构建流程

<details>
<summary>关联源码文件</summary>

- [`.github/workflows/ci.yml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/ci.yml)
- [`.github/workflows/build.yml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/build.yml)
- [`.github/workflows/package-bundle.yml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/package-bundle.yml)

</details>

tlmc-terminal 项目采用 GitHub Actions 实现自动化的持续集成（CI）与持续交付（CD）流程。该流程涵盖了从代码提交后的安全扫描、质量检查、单元测试，到多平台独立可执行文件的构建、打包以及发布产物的汇总。

整个流水线旨在确保跨平台（macOS, Windows, Ubuntu）的兼容性，并利用 PyInstaller 将 Python 代码打包为无需环境依赖的单文件程序。

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [README.zh-CN.md:42-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L42-L50)

## 自动化工作流架构

项目定义了三个核心工作流文件，分别负责不同的阶段：

| 工作流文件 | 触发条件 | 主要职责 |
| :--- | :--- | :--- |
| `ci.yml` | `push` (main), `pull_request` | 密钥扫描、代码规范检查、单元测试 |
| `build.yml` | `push` (main/tags), `workflow_dispatch` | 多平台二进制构建、冒烟测试 |
| `package-bundle.yml` | 依赖于 `build.yml` 完成 | 汇总各平台产物，生成校验和与清单 |

Sources: [.github/workflows/ci.yml:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/ci.yml#L1-L10), [README.zh-CN.md:42-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L42-L50)

### 持续集成 (CI) 流程

`ci.yml` 是质量保证的第一道防线。它在 Ubuntu 环境下运行，包含静态分析和动态测试。

```mermaid
graph TD
    A["代码提交/PR"] --> B[Checkout 仓库]
    B --> C[Gitleaks 密钥扫描]
    C --> D[安装 Python 3.12 环境]
    D --> E["安装依赖 & Ruff 检查"]
    E --> F[运行 pytest 单元测试]
```

Sources: [.github/workflows/ci.yml:15-49](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/ci.yml#L15-L49), [README.zh-CN.md:43-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L43-L45)

## 构建与分发流程

项目的构建流程通过 `build.yml` 实现，支持 macOS、Windows 和 Ubuntu 三大主流操作系统。其核心目标是生成单文件可执行程序。

### 多平台构建矩阵

构建任务利用 GitHub Actions 的 `strategy.matrix` 在不同操作系统的 runner 上并行执行。

```mermaid
sequenceDiagram
    participant G as GitHub Runner
    participant P as PyInstaller
    participant T as Test Suite

    G->>+P: 执行打包指令 (pyproject.toml/requirements)
    P-->>G: 生成单文件可执行程序
    G->>+T: 运行 --version / --info 冒烟测试
    T-->>G: 测试通过
    G->>GitHub: 上传构建产物 (Artifacts)
```

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [README.zh-CN.md:46-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L46-L48)

### 产物汇总与打包 (Package Bundle)

在所有平台的构建任务完成后，`package-bundle.yml` 会被触发，将离散的二进制文件整合为最终的发布包。

1.  **下载产物**：从 GitHub Actions 存储中下载 macOS、Windows 和 Ubuntu 的二进制文件。
2.  **生成校验和**：计算所有文件的 SHA-256 哈希值并存入 `SHA256SUMS.txt`。
3.  **生成清单**：创建 `manifest.json` 记录版本与文件元数据。
4.  **汇总打包**：将所有内容压缩为 `tlmc-terminal-bundle`。

Sources: [README.zh-CN.md:49-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L49-L50)

## 开发与测试环境

为了保证 CI 流程的本地可复现性，项目提供了标准的开发环境配置与测试指令。

### 本地测试指令

开发者可以在本地执行与 CI 类似的测试流程：

```bash
# 安装开发依赖
pip install -e '.[dev]'

# 运行单元测试
pytest -v
```

Sources: [README.zh-CN.md:35-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L35-L40), [tests/test_i18n_and_utils.py:44-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L44-L94)

### 关键检查项

| 检查类型 | 工具/方法 | 说明 |
| :--- | :--- | :--- |
| 密钥安全 | Gitleaks | 扫描代码库中是否包含意外提交的 API Key 或 Token |
| 代码风格 | Ruff | 执行 Lint 检查与格式化校验 |
| 单元测试 | pytest | 涵盖 i18n 翻译、工具函数、GitHub 链接生成等逻辑 |
| 冒烟测试 | CLI Args | 构建后验证 `--version` 和 `--info` 是否正常输出 |

Sources: [.github/workflows/ci.yml:25-49](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/ci.yml#L25-L49), [README.zh-CN.md:27-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L27-L33), [tests/test_i18n_and_utils.py:44-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L44-L94)

## 总结

tlmc-terminal 的 CI/CD 流程通过高度自动化的 GitHub Actions 工作流，实现了从代码质量把控到多平台分发的完整闭环。特别是针对 TUI 应用的特性，通过单文件打包和跨平台冒烟测试，确保了终端用户在不同系统环境下均能获得一致的运行体验。
