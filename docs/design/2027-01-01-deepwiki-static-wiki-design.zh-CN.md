# TLMC AutoSolver — 基于 DeepWiki-Open 的双语静态 Wiki 与 GitHub Pages 架构设计规范

[English](./2027-01-01-deepwiki-static-wiki-design.md)

- **日期：** 2027-01-01
- **状态：** 已实现（现行规范）
- **前置规范：**
  - `docs/design/2026-12-22-tlmc-autosolver-design.zh-CN.md`
  - `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.zh-CN.md`
  - `docs/design/2026-12-26-unified-ai-routing-and-account-design.zh-CN.md`
  - `docs/design/2026-12-27-dashboard-mcp-server-design.zh-CN.md`
  - `docs/design/2026-12-29-statistics-page-design.zh-CN.md`
- **覆盖范围：**
  1. `The-Last-Math-Competition-AutoSolver`（无密钥可复现 DeepWiki-Open 生成与质量校验脚本、`docs/wiki/` 全栈统一视图 + 4 仓库中英双语 Markdown + Mermaid 静态文档集、`docs/wiki/` 内封闭隔离的 VitePress 静态文档站、`.github/workflows/wiki-pages.yml` GitHub Pages 发布工作流、`tests/test_wiki_docs.py` 单元测试门禁、双语 `README` 导航入口）
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server`（双语 `README.md` / `README.zh-CN.md` 增补对应分仓 Wiki 与在线站点直达入口）
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`（双语 `README.md` / `README.zh-CN.md` 增补 Wiki 入口）
  4. `The-Last-Math-Competition-AutoSolver-Terminal`（双语 `README.md` / `README.zh-CN.md` 增补 Wiki 入口）

---

## 1. 背景与目标

`TLMC AutoSolver` 由 4 个公开仓库协同组成：核心证明/校验/路由引擎（`tlmc`）、Django ASGI + Redis RPC + 77 工具 `/mcp` 服务端（`Dashboard-Server`）、React + TypeScript + Vite Web 前端（`Dashboard-Server-Frontend`）以及跨平台 Rich + Textual 终端客户端（`Terminal`）。虽然仓库已有 `docs/design/` 设计规范和 `docs/operations.zh-CN.md` 运维手册，但仍缺少一套图文并茂、带交互式架构图与源码精准跳转、同时覆盖**端到端全栈架构**与**各独立子仓库内部实现**的中英双语项目 Wiki。

### 1.1 核心目标

1. **原汁原味使用 DeepWiki-Open 检索引擎，且零常驻运维负担：** 按需在回环地址（`127.0.0.1`）临时拉起官方 `AsyncFuncAI/deepwiki-open` 后端容器，通过其原生 AdalFlow 代码分块 + FAISS 向量检索（`text-embedding-3-small`）与 `/wiki/tasks` + `/api/wiki_cache` + `/export/wiki` 接口生成 Comprehensive（深度模式）结构化 Wiki；导出并校验完毕后立即销毁容器与临时目录。
2. **全栈统一视图 + 4 仓独立浏览兼顾（共 10 套完整 Wiki）：** 覆盖 `fullstack`、`core`、`dashboard-server`、`dashboard-frontend`、`terminal` 5 大板块 × `en` / `zh` 2 种语言，统一拆分为结构化 Markdown + Mermaid 章节集中落盘于主仓 `docs/wiki/`。
3. **源码级事实核验与 Mermaid 图表 100% 可渲染：** 对导出初稿逐板块对照最新源码核验，剔除幻觉路径或已废弃的旧版路由描述，修复所有会导致渲染失败的 Mermaid 节点引号/转义问题，并将源码引用统一重写为指向 4 个公开 GitHub 仓库对应文件的可点击链接。
4. **Git 仓库直读 + VitePress GitHub Pages 双形态展示：** 所有章节既可在 GitHub 仓库网页直接阅读（原生支持 Mermaid 代码块渲染），又由 `vitepress` + `vitepress-plugin-mermaid` 构建为支持中英文一键切换、深浅色主题、本地全文搜索与图表缩放的在线静态站，通过 `.github/workflows/wiki-pages.yml` 自动发布到 GitHub Pages（CI 阶段零 LLM Token 消耗）。
5. **严格遵守开源安全基线：** 临时生成期间凭据仅驻留内存环境变量，绝不落盘任何密钥或服务器 IP，100% 满足 `tests/test_ci_workflows.py` 与 `.gitleaks.toml` 的全部安全审计断言。

### 1.2 非目标（Non-Goals）

- 不部署常驻运行的 DeepWiki-Open 在线服务，不暴露在线 RAG 问答端口或新增 Apache 反向代理站点。
- 不在 GitHub Actions CI 中调用任何外部 LLM 或 Embedding API（`wiki-pages.yml` 仅在 `docs/wiki/**` 静态文档变更时编译静态网页）。
- 不修改 `src/tlmc/` 运行时代码、PostgreSQL 数据库表结构或 Redis 通信协议。
- 不在主仓库根目录引入 `package.json` 或 `node_modules`（VitePress 构建依赖完全封闭在 `docs/wiki/` 子目录内）。

---

## 2. 系统架构

```mermaid
flowchart TD
    subgraph Gen["按需生成环境（临时回环容器，用完即焚）"]
        Git["git ls-files 纯净源码快照<br/>（5 大板块：fullstack + 4 个分仓）"] --> DW["临时 DeepWiki-Open 后端容器<br/>127.0.0.1:18001 (Docker)"]
        Creds["内存级 API 凭据注入<br/>（OPENAI_BASE_URL + API Key）"] -. "仅进程环境变量注入" .-> DW
        DW -- "AdalFlow + FAISS<br/>text-embedding-3-small" --> Idx["临时向量索引目录"]
        DW -- "POST /wiki/tasks (en & zh)<br/>gemini-3-flash-preview + 自动回退" --> Cache["WikiCacheData 结构化缓存<br/>(/api/wiki_cache & /export/wiki)"]
    end

    subgraph Post["分章落盘与质量核验管线"]
        Cache --> Mat["scripts/wiki/generate_deepwiki.py<br/>多章节拆分与 GitHub 源码链接重写"]
        Mat --> Audit["源码级事实核验 &<br/>scripts/wiki/validate_wiki.py"]
        Audit --> Corpus["docs/wiki/（英文根路径 + zh/）<br/>Markdown + Mermaid 文档集"]
    end

    subgraph Pub["零 Token 静态发布与四仓导航联动"]
        Corpus --> GHView["GitHub 仓库网页原生阅读"]
        Corpus --> GHA[".github/workflows/wiki-pages.yml<br/>（VitePress + Mermaid 静态构建）"]
        GHA --> Pages["GitHub Pages 在线静态 Wiki 站<br/>双语切换 + 全文搜索 + 交互式架构图"]
        SubReadmes["主仓 + 3 个子模块双语 README"] --> Pages
        SubReadmes --> GHView
    end
```

### 2.1 临时 DeepWiki-Open 运行与检索模型

1. **基于 `git ls-files` 的纯净快照组装：**
   启动容器前，`scripts/wiki/generate_deepwiki.py` 在 `0700` 临时目录下构造 5 个纯净只读源码树：
   - `tlmc-core`：主仓跟踪的源码、Alembic 迁移、Docker 编排、模板与核心设计/运维文档（物理排除 `var/`、`SK/`、上游题目镜像 `The-Last-Math-Competition/`、`.venv/`、`build-artifacts/` 以及 `docs/wiki/` 自身）。
   - `tlmc-dashboard-server`：`Dashboard-Server` 子模块全部受控源码与文档。
   - `tlmc-dashboard-frontend`：`Dashboard-Server-Frontend` 子模块受控源码与文档（排除 `package-lock.json` 噪音）。
   - `tlmc-terminal`：`Terminal` 子模块受控源码与文档。
   - `tlmc-fullstack`：将上述 4 个纯净源码树按 `core/`、`dashboard-server/`、`dashboard-frontend/`、`terminal/` 子目录聚合挂载，并附带顶层跨仓拓扑导览说明（串联 PostgreSQL `tlmc` schema、`tlmc:ctl:*` 签名 Redis Streams RPC、`/api/v1/*` 门面接口与 `/mcp` 77 工具端点）。

2. **容器安全隔离与模型通道配置：**
   - 使用官方 `AsyncFuncAI/deepwiki-open` 镜像以 `--rm` 模式在后台临时启动，仅映射 `127.0.0.1:<临时端口>:8001` 并直启 FastAPI 后端 `python -m api.main --port 8001`（无需启动 3000 端口的 Next.js 前端）。
   - 快照目录以只读（`:ro`）挂载至 `/snapshots/<slug>`，并写入容器环境变量 `DEEPWIKI_PUBLIC_LOCAL_REPOS` 白名单。
   - 以只读方式挂载定制 `embedder.json`（`OpenAIClient` + `text-embedding-3-small`）与 `generator.json`（`openai` 兼容通道配置 `gemini-3-flash-preview`，并配置 `gemini-3.1-flash-lite` 与 `gpt-6.3-astra` 作为长耗时超时或限流时的回退模型，单次请求超时放宽至 180 秒）。
   - API 凭据仅在运行期从环境变量或内存解密读取注入，不向仓库、日志或持久化磁盘写入任何密钥；脚本通过 `try ... finally` / `trap` 保证无论成功或中断均强制执行 `docker rm -f` 及临时快照清理。

3. **原生异步任务驱动与向量索引复用：**
   - 驱动器针对 `5 个板块 × 2 种语言 = 10` 个组合依次调用 `POST /wiki/tasks`（`type: "local"`, `comprehensive: true`），轮询 `GET /wiki/tasks/{task_id}` 直至 `completed`，随后从 `GET /api/wiki_cache` 提取完整的 `WikiCacheData`（含层级 `sections`、`rootSections` 与每页 `filePaths`、`relatedPages`、`content`），同时调用 `POST /export/wiki` 归档核对。
   - 由于 `deepwiki-open` 的 FAISS 向量缓存按 `(repo_type, owner, repo)` 命名且与输出自然语言解耦，每个板块先执行 `en` 任务即可一次性完成代码分块与向量化建库，紧接着执行 `zh` 任务将直接命中已就绪的 FAISS 索引，嵌入开销减半。

---

## 3. 目录布局与章节文件规范

所有静态 Wiki 产物与 VitePress 配置统一收敛于主仓库 `docs/wiki/` 下：

```text
docs/wiki/
├── .gitignore                     # 忽略 node_modules/, .vitepress/cache/, .vitepress/dist/
├── package.json                   # 独立封闭的 VitePress + vitepress-plugin-mermaid 依赖
├── package-lock.json
├── .vitepress/
│   ├── config.mts                 # 双语（根路径 EN + /zh/）导航、本地搜索与 Mermaid 渲染配置
│   ├── sidebar.json               # 自动生成的确定性中英双语侧边栏结构树
│   └── theme/
│       ├── index.ts               # 默认主题扩展与宽幅 Mermaid 图表样式优化
│       └── custom.css
├── index.md                       # 英文版 Wiki 首页（Hero + 5 大板块导览卡片）
├── fullstack/                     # 英文版：端到端全栈统一架构
├── core/                          # 英文版：主仓 AutoSolver 引擎
├── dashboard-server/              # 英文版：Dashboard 服务端与 /mcp
├── dashboard-frontend/            # 英文版：Web 前端
├── terminal/                      # 英文版：Terminal TUI 客户端
└── zh/
    ├── index.md                   # 简体中文版 Wiki 首页
    ├── fullstack/                 # 中文版：端到端全栈统一架构
    ├── core/                      # 中文版：主仓 AutoSolver 引擎
    ├── dashboard-server/          # 中文版：Dashboard 服务端与 /mcp
    ├── dashboard-frontend/        # 中文版：Web 前端
    └── terminal/                  # 中文版：Terminal TUI 客户端
```

### 3.1 章节结构与跨仓 GitHub 源码链接重写

每个生成的章节文件 `<NN>-<page-slug>.md` 包含：
1. 标准 YAML Frontmatter（`title`、`outline: deep`）。
2. **关联源码文件（Relevant Source Files）** 折叠区：将 `WikiPage.filePaths` 中的路径精确映射为对应公开 GitHub 仓库 `main` 分支的可点击 URL（`fullstack` 下的 `core/...`、`dashboard-server/...`、`dashboard-frontend/...`、`terminal/...` 前缀自动拆解路由至各自所属的 GitHub 仓库）。
3. 正文内 DeepWiki 生成的本地代码行号引用（如 `[path/to/file.py:L10-L25]()`）自动规范化为有效的 `https://github.com/HongLouWang/.../blob/main/path/to/file.py#L10-L25` 外链，确保 GitHub 网页与 VitePress 死链检查零报错。
4. 章节底部的相关章节（Related Pages）同语言内部跳转导航。

---

## 4. 质量门禁、源码事实核验与 Mermaid 语法净化

针对 LLM 自动生成文档常见的路径幻觉、旧版架构残留与 Mermaid 节点特殊字符未加引号等问题，设置双层质量门禁：

1. **自动化结构与安全校验器（`scripts/wiki/validate_wiki.py`）：**
   - **双语对称与完整性：** 校验 `en` 与 `zh` 下 5 大板块目录、`index.md`、章节文件及 `sidebar.json` 齐全非空，全文无 `TBD` / `TODO` 占位符。
   - **代码块与 Mermaid 合法性：** 校验代码块闭合配对、Mermaid 图类型受支持（`flowchart`、`graph`、`sequenceDiagram`、`stateDiagram-v2`、`classDiagram`、`erDiagram`）、节点括号与引号配平，并通过 VitePress 生产构建与无头浏览器真实渲染抽检。
   - **链接有效性：** 校验所有内部相对链接均指向真实存在的 `.md` 章节，所有源码链接均指向 4 个公开 GitHub 仓库，绝无 `/snapshots/...` 或宿主机本地绝对路径残留。
   - **防泄漏合规：** 扫描全部文件确保零密钥、零非白名单 IPv4 地址。

2. **源码级关键事实核对清单：**
   - **Core (`tlmc`)：** 8 个 supervisord 守护进程 + 单任务 `worker` + `triage-batch`；PostgreSQL 四层统一 AI 路由（`providers`、`provider_models`、`accounts`、`agent_profiles`、`role_routes` 等）与独立 `github_accounts`；6 项模型费率（含 `30m`/`12h` 缓存写入）；确定性校验门禁（禁用词、`lake build`、`#print axioms`、`latexmk`）与独立审核沙箱。
   - **Dashboard Server：** Django + Uvicorn ASGI、scrypt 访问密钥与 30 天滑动 Bearer 会话、`tlmc:ctl:*` HMAC-SHA256 签名 Redis Streams 控制通道、70+ `/api/v1/*` 门面接口、无状态 `/mcp` 端点（77 个 1:1 工具 + `tlmc://*` 资源）及敏感字段脱敏审计。
   - **Dashboard Frontend：** React + TypeScript + Vite、非特权 Nginx 容器、运行时 `/config.js`、监控与控制全视图（含 `Statistics`、`AI & Routing`、`GitHub`）、三态主题与中英双语、零外部 CDN。
   - **Terminal TUI：** Python Rich + Textual、全接口对齐、智能 `IP:Port` 探测与 TOFU SHA-256 证书指纹锁定、系统原生 Keyring（无头 SSH 自动退化为纯内存态）、PyInstaller 三端单文件可执行构建。

---

## 5. GitHub Pages 工作流与 CI 安全边界

新增 `.github/workflows/wiki-pages.yml`，严格满足 `tests/test_ci_workflows.py` 的全部安全基线断言：

- **命名合规：** 工作流命名为 `wiki-pages.yml`（避开禁用的 `deploy.yml`），Job 命名为 `build-wiki` 与 `publish-pages`（避开禁用的 `deploy:` Job 名）。
- **触发条件：** `main` 分支 `push` 与 `pull_request`（仅监听 `docs/wiki/**` 与 `.github/workflows/wiki-pages.yml` 变更），以及手动 `workflow_dispatch`；PR 仅执行 `build-wiki` 静态编译验证，合并入 `main` 后才执行 `publish-pages`。
- **最小权限与 SHA 锁定：** 顶层声明 `permissions: contents: read`，仅在 `publish-pages` Job 按需声明 `pages: write` 与 `id-token: write`；全部第三方 Action 锁定 40 位 Commit SHA，所有 `run:` 脚本块内零 `${{ ... }}` 直接插值。
- **工程隔离：** 主仓 `.gitignore` 与 `.dockerignore` 忽略 `docs/wiki/node_modules/`、`docs/wiki/.vitepress/dist/` 与 `docs/wiki/.vitepress/cache/`；`tests/test_wiki_docs.py` 直接在既有 `unit-tests` Python Job 中快速执行。

---

## 6. 四仓导航入口联动

1. **主仓库（`README.md` & `README.zh-CN.md`）：** 在文档导览区新增醒目的 **Project Wiki (DeepWiki)** 入口（同时指向在线 GitHub Pages 站点与仓库内 `docs/wiki/` 目录），并将主仓 GitHub `homepageUrl` 设置为在线 Wiki 地址。
2. **三个伴生子模块（`Dashboard-Server`、`Dashboard-Server-Frontend`、`Terminal`）：** 在各自双语 `README.md` 与 `README.zh-CN.md` 中添加跳转到对应分仓在线 Wiki 板块与 `docs/wiki/<scope>/` 的双语导航链接，分别提交推送至子模块 `main` 分支并同步更新主仓子模块指针。

---

## 7. 一键可复现重生成流程

后续架构演进时，维护者可在任意装有 Docker 且具备 OpenAI 兼容生成/Embedding 接口的机器上一键重跑更新：

```bash
# 凭据仅通过环境变量传入内存，不写入任何仓库文件：
OPENAI_BASE_URL="https://api.example.com/v1" \
OPENAI_API_KEY="..." \
./scripts/generate-wiki.sh --model gemini-3-flash-preview --embed-model text-embedding-3-small

# 运行结构、Mermaid 语法、死链与安全门禁校验：
.venv/bin/python scripts/wiki/validate_wiki.py
.venv/bin/pytest tests/test_wiki_docs.py tests/test_ci_workflows.py

# 本地构建静态站点验证：
npm --prefix docs/wiki ci
npm --prefix docs/wiki run build
```

