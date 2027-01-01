"""Secret-free ephemeral DeepWiki-Open runner & static Markdown materializer."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.wiki.markdown_utils import (  # noqa: E402
    SCOPES,
    SUBMODULE_SCOPE_DIRS,
    materialize_scope_wiki,
    write_landing_pages_and_sidebar,
)

EXCLUDED_PATH_PREFIXES: tuple[str, ...] = (
    "var/",
    "SK/sk.json",
    "docs/wiki/",
    "docs/archive/",
    "docs/plans/",
    "docs/design/2026-12-23-account-manager-design",
    "docs/design/2026-12-26-decouple-coding-agent-and-account-design",
    "docs/design/2027-01-01-deepwiki-static-wiki-design",
    "scripts/wiki/",
    "scripts/generate-wiki.sh",
    "tests/test_wiki_",
    "The-Last-Math-Competition/",
    "The-Last-Math-Competition-AutoSolver-Dashboard-Server/",
    "The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/",
    "The-Last-Math-Competition-AutoSolver-Terminal/",
    ".venv/",
    "node_modules/",
    "captures/",
    "out/",
    "build-artifacts/",
)

EXCLUDED_FILENAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "poetry.lock",
        "uv.lock",
        ".DS_Store",
        "AGENTS.local.md",
        "config.json",
    }
)

EXCLUDED_SUFFIXES: tuple[str, ...] = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".icns",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".pdf",
    ".bundle",
    ".zip",
    ".tar.gz",
)

FULLSTACK_SYNTHETIC_README = """# TLMC AutoSolver — Full-Stack Multi-Repository Workspace

This unified source tree combines all four public repositories of **TLMC AutoSolver**:

1. `core/` (`HongLouWang/The-Last-Math-Competition-AutoSolver`):
   - Autonomous Lean 4 + LaTeX conjecture proving, deterministic verification (`lake build`, `#print axioms`, `latexmk`, forbidden-token AST/token checks), and isolated AI review (`var/reviews/<task>/round-<n>/`).
   - Eight supervisord services (`account-manager`, `scheduler`, `resumer`, `pr-tracker`, `pr-rework`, `control`, `archiver`, plus per-task `worker` and `triage-batch`).
   - Unified 4-layer PostgreSQL AI routing (`tlmc.providers`, `tlmc.provider_models`, `tlmc.accounts`, `tlmc.agent_profiles`, `tlmc.profile_accounts`, `tlmc.role_routes`, `tlmc.role_route_steps`, `tlmc.github_accounts`, `tlmc.routing_revisions`), 6-rate USD model pricing (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`), and `tlmc stats` outcome/usage analytics.
2. `dashboard-server/` (`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server`):
   - Django + Uvicorn ASGI control-plane backend communicating with `core/` (`tlmc run control`) exclusively over the HMAC-SHA256 signed Redis Streams RPC channel (`tlmc:ctl:*`).
   - Scrypt access-key exchange + 30-day sliding Bearer sessions, 70+ `/api/v1/*` facade routes, redacted `AuditLog`, and a built-in stateless Streamable HTTP MCP server at `/mcp` exposing 77 1:1 tools and read-only `tlmc://*` resources.
3. `dashboard-frontend/` (`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`):
   - React + TypeScript + Vite monitoring & routing control web application (Overview, Statistics, Problems, Tasks & PDF report viewer, Pull Requests, Context full-text search, Activity, 4-tab AI & Routing workbench, GitHub PAT pool, Rework, System, Config) with bilingual (`en`/`zh`) and 3-state theme support in an unprivileged zero-CDN Nginx container.
4. `terminal/` (`HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal`):
   - Cross-platform Python Rich + Textual TUI client delivering 100% functional parity with the Web Frontend across all endpoints, featuring smart `IP:Port` & TOFU SHA-256 TLS pinning, native OS Keyring storage (with headless SSH in-memory degradation), and single-file PyInstaller executables for macOS, Windows, and Linux.
"""


def _git_tracked_files(repo_dir: Path) -> list[str]:
    out = subprocess.check_output(
        ["git", "-C", str(repo_dir), "ls-files"],
        text=True,
    )
    return [line.strip() for line in out.splitlines() if line.strip()]


def _should_copy(rel_path: str, *, is_core: bool) -> bool:
    name = Path(rel_path).name
    if name in EXCLUDED_FILENAMES:
        return False
    lower = rel_path.lower()
    if any(lower.endswith(sfx) for sfx in EXCLUDED_SUFFIXES):
        return False
    if rel_path == "SK/sk.json":
        return False
    if is_core and any(rel_path.startswith(pfx) for pfx in EXCLUDED_PATH_PREFIXES):
        return False
    if not is_core and rel_path.startswith(("docs/plans/", "docs/archive/", "node_modules/", ".venv/")):
        return False
    return True


def _copy_clean_tree(src_repo: Path, dst_dir: Path, *, is_core: bool) -> int:
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for rel in _git_tracked_files(src_repo):
        if not _should_copy(rel, is_core=is_core):
            continue
        src_file = src_repo / rel
        if not src_file.is_file() or src_file.is_symlink():
            continue
        target = dst_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, target)
        copied += 1
    return copied


def build_clean_snapshots(
    repo_root: Path,
    staging_dir: Path,
    *,
    scopes: tuple[str, ...] = SCOPES,
) -> dict[str, Path]:
    """Assemble clean `git ls-files` source trees for requested scopes under `staging_dir`."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o700)
    snapshots: dict[str, Path] = {}

    need_all_for_fullstack = "fullstack" in scopes
    individual_Order = ("core", "dashboard-server", "dashboard-frontend", "terminal")

    built_trees: dict[str, Path] = {}
    for key in individual_Order:
        if key not in scopes and not need_all_for_fullstack:
            continue
        src_dir = repo_root if key == "core" else (repo_root / SUBMODULE_SCOPE_DIRS[key])
        if not (src_dir / ".git").exists():
            continue
        snap_path = staging_dir / f"tlmc-{key}"
        _copy_clean_tree(src_dir, snap_path, is_core=(key == "core"))
        built_trees[key] = snap_path
        if key in scopes:
            snapshots[key] = snap_path

    if "fullstack" in scopes:
        fs_dir = staging_dir / "tlmc-fullstack"
        fs_dir.mkdir(parents=True, exist_ok=True)
        (fs_dir / "README.md").write_text(FULLSTACK_SYNTHETIC_README, encoding="utf-8")
        for key, tree in built_trees.items():
            shutil.copytree(tree, fs_dir / key, dirs_exist_ok=True)
        snapshots["fullstack"] = fs_dir

    return snapshots


OPENAI_COMPAT_CLIENTS_INIT = """\"\"\"Unify Adalflow compatible clients with OPENAI_BASE_URL + Chat Completions support.\"\"\"

import os
from typing import Any, Dict, Optional

from adalflow.components.model_client import AzureAIClient, GoogleGenAIClient
from adalflow.components.model_client.openai_client import OpenAIClient as _AdalOpenAIClient
from adalflow.core.types import ModelType
from openai import AsyncOpenAI, OpenAI

from .anthropic import AnthropicBedrockClient
from .bedrock import BedrockClient
from .dashscope import DashscopeClient
from .google_embedder import GoogleEmbedderClient
from .litellm import LiteLLMClient
from .ollama import OllamaClient
from .openrouter import OpenRouterClient


class OpenAIClient(_AdalOpenAIClient):
    \"\"\"OpenAI-compatible client honoring OPENAI_BASE_URL and /chat/completions for LLM streaming.\"\"\"

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        env_api_key_name: str = "OPENAI_API_KEY",
        organization: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        **kwargs: Any,
    ):
        resolved_base = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/") + "/"
        super().__init__(
            api_key=api_key,
            base_url=resolved_base,
            env_api_key_name=env_api_key_name,
            organization=organization,
            headers=headers,
            **kwargs,
        )

    def init_sync_client(self):
        api_key = self._api_key or os.getenv(self._env_api_key_name, "dummy")
        return OpenAI(
            api_key=api_key,
            base_url=self.base_url,
            organization=self.organization,
            default_headers=self.headers,
            timeout=180.0,
        )

    def init_async_client(self):
        api_key = self._api_key or os.getenv(self._env_api_key_name, "dummy")
        return AsyncOpenAI(
            api_key=api_key,
            base_url=self.base_url,
            organization=self.organization,
            default_headers=self.headers,
            timeout=180.0,
        )

    def convert_inputs_to_api_kwargs(
        self,
        input: Optional[Any] = None,
        model_kwargs: Dict[str, Any] = {},
        model_type: ModelType = ModelType.UNDEFINED,
    ) -> Dict[str, Any]:
        if model_type == ModelType.LLM:
            kwargs = dict(model_kwargs)
            kwargs["messages"] = [{"role": "user", "content": str(input or "")}]
            return kwargs
        return super().convert_inputs_to_api_kwargs(
            input=input,
            model_kwargs=model_kwargs,
            model_type=model_type,
        )

    def call(self, api_kwargs: Dict[str, Any] = {}, model_type: ModelType = ModelType.UNDEFINED):
        if model_type == ModelType.LLM:
            return self.sync_client.chat.completions.create(**api_kwargs)
        return super().call(api_kwargs=api_kwargs, model_type=model_type)

    async def acall(self, api_kwargs: Dict[str, Any] = {}, model_type: ModelType = ModelType.UNDEFINED):
        if model_type == ModelType.LLM:
            if self.async_client is None:
                self.async_client = self.init_async_client()
            return await self.async_client.chat.completions.create(**api_kwargs)
        return await super().acall(api_kwargs=api_kwargs, model_type=model_type)


OpenAIClient.__name__ = "OpenAIClient"

__all__ = [
    "AnthropicBedrockClient",
    "AzureAIClient",
    "BedrockClient",
    "DashscopeClient",
    "GoogleEmbedderClient",
    "GoogleGenAIClient",
    "LiteLLMClient",
    "OllamaClient",
    "OpenAIClient",
    "OpenRouterClient",
]
"""


def _write_deepwiki_configs(
    cfg_dir: Path,
    *,
    embed_model: str,
    models: list[str],
) -> tuple[Path, Path, Path]:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    embedder_cfg = {
        "embedder": {
            "client_class": "OpenAIClient",
            "initialize_kwargs": {
                "api_key": "${OPENAI_API_KEY}",
                "base_url": "${OPENAI_BASE_URL}",
            },
            "batch_size": 100,
            "model_kwargs": {
                "model": embed_model,
                "encoding_format": "float",
            },
        },
        "retriever": {"top_k": 20},
        "text_splitter": {
            "split_by": "word",
            "chunk_size": 350,
            "chunk_overlap": 100,
        },
    }
    model_entries: dict[str, dict[str, Any]] = {}
    for m in models:
        model_entries[m] = {"temperature": 0.4}

    generator_cfg = {
        "default_provider": "openai",
        "providers": {
            "openai": {
                "default_model": models[0],
                "supportsCustomModel": True,
                "models": model_entries,
            }
        },
    }
    emb_path = cfg_dir / "embedder.json"
    gen_path = cfg_dir / "generator.json"
    clients_init_path = cfg_dir / "clients_init.py"
    emb_path.write_text(json.dumps(embedder_cfg, indent=2) + "\n", encoding="utf-8")
    gen_path.write_text(json.dumps(generator_cfg, indent=2) + "\n", encoding="utf-8")
    clients_init_path.write_text(OPENAI_COMPAT_CLIENTS_INIT, encoding="utf-8")
    return emb_path, gen_path, clients_init_path


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: int = 60,
) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else None


def _wait_for_api(base_url: str, timeout_sec: int = 90) -> None:
    deadline = time.monotonic() + timeout_sec
    last_err = ""
    while time.monotonic() < deadline:
        try:
            res = _http_json("GET", f"{base_url}/", timeout=5)
            if isinstance(res, dict):
                return
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(1.5)
    raise RuntimeError(f"DeepWiki-Open API at {base_url} did not become ready: {last_err}")


def _ensure_deepwiki_image(image: str, staging_dir: Path) -> str:
    inspect = subprocess.run(
        ["docker", "image", "inspect", image],
        capture_output=True,
        text=True,
    )
    if inspect.returncode == 0:
        return image

    if image != "tlmc-deepwiki-backend:ephemeral":
        print(f"Pulling {image} ...", flush=True)
        pull = subprocess.run(["docker", "pull", image])
        if pull.returncode == 0:
            return image

    print("Pull failed; building backend-only image from AsyncFuncAI/deepwiki-open ...", flush=True)
    src_clone = staging_dir / "deepwiki-open-src"
    subprocess.run(
        ["git", "clone", "--depth", "1", "https://github.com/AsyncFuncAI/deepwiki-open.git", str(src_clone)],
        check=True,
    )
    backend_df = staging_dir / "Dockerfile.backend"
    backend_df.write_text(
        """FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl && rm -rf /var/lib/apt/lists/*
COPY api/pyproject.toml api/poetry.lock /api/
RUN python -m pip install --no-cache-dir poetry==2.0.1 && \\
    cd /api && poetry config virtualenvs.create true --local && \\
    poetry config virtualenvs.in-project true --local && \\
    poetry install --no-interaction --no-ansi --only main
ENV PATH="/api/.venv/bin:$PATH"
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken_cache
RUN mkdir -p "$TIKTOKEN_CACHE_DIR" && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
COPY api/ /app/api/
ENV PORT=8001
ENV NODE_ENV=production
CMD ["python", "-m", "api.main", "--port", "8001"]
""",
        encoding="utf-8",
    )
    local_tag = "tlmc-deepwiki-backend:ephemeral"
    subprocess.run(
        ["docker", "build", "-t", local_tag, "-f", str(backend_df), str(src_clone)],
        check=True,
    )
    return local_tag


def _run_one_wiki_task(
    base_url: str,
    *,
    scope: str,
    container_repo_path: str,
    language: str,
    models: list[str],
    comprehensive: bool,
    task_timeout_sec: int,
) -> dict[str, Any]:
    owner = "HongLouWang"
    repo_name = f"tlmc-{scope}"
    last_error = ""

    for model_name in models:
        print(f"Submitting DeepWiki task: scope={scope} lang={language} model={model_name}", flush=True)
        submit_payload = {
            "repo_url": container_repo_path,
            "type": "local",
            "owner": owner,
            "repo": repo_name,
            "provider": "openai",
            "model": model_name,
            "language": language,
            "comprehensive": comprehensive,
        }
        res = _http_json("POST", f"{base_url}/wiki/tasks", submit_payload, timeout=60)
        task_id = res["task_id"]
        status = res.get("status", "")
        print(f"  -> task_id={task_id} initial_status={status} from_cache={res.get('from_cache')}", flush=True)

        deadline = time.monotonic() + task_timeout_sec
        failed = False
        while status != "completed" and time.monotonic() < deadline:
            time.sleep(4.0)
            try:
                tstat = _http_json("GET", f"{base_url}/wiki/tasks/{task_id}", timeout=30)
            except urllib.error.HTTPError as herr:
                if herr.code == 404:
                    # Task left active registry -> check wiki_cache
                    break
                raise
            status = str(tstat.get("status") or "")
            done = tstat.get("pages_done", 0)
            total = tstat.get("pages_total", 0)
            cur = tstat.get("current_page_ids") or []
            print(f"  [{scope}/{language}/{model_name}] status={status} pages={done}/{total} current={cur}", flush=True)
            if status == "failed":
                last_error = str(tstat.get("error") or "unknown task failure")
                print(f"  !! Task failed with model {model_name}: {last_error}", file=sys.stderr, flush=True)
                failed = True
                break

        if not failed:
            qs = urllib.parse.urlencode(
                {
                    "owner": owner,
                    "repo": repo_name,
                    "repo_type": "local",
                    "language": language,
                }
            )
            cache = _http_json("GET", f"{base_url}/api/wiki_cache?{qs}", timeout=60)
            if isinstance(cache, dict) and cache.get("generated_pages"):
                pages = cache["generated_pages"]
                non_empty = [
                    p
                    for p in pages.values()
                    if isinstance(p, dict)
                    and len(str(p.get("content") or "").strip()) > 120
                    and not str(p.get("content") or "").lstrip().startswith("Error generating content")
                ]
                if len(non_empty) == len(pages) and len(pages) >= 4:
                    print(f"  OK {scope}/{language}: retrieved {len(pages)} complete pages.", flush=True)
                    return cache
                last_error = f"incomplete pages ({len(non_empty)}/{len(pages)} valid)"
                print(f"  !! Cache incomplete for {model_name}: {last_error}; deleting cache & retrying fallback...", flush=True)
                req = urllib.request.Request(f"{base_url}/api/wiki_cache?{qs}", method="DELETE")
                try:
                    urllib.request.urlopen(req, timeout=15).close()
                except Exception:  # noqa: BLE001
                    pass
            else:
                last_error = "wiki_cache empty after task completion/timeout"

    raise RuntimeError(f"All candidate models failed for scope={scope} language={language}: {last_error}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate static bilingual DeepWiki docs via an ephemeral container.")
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--prebuilt-snapshots-dir", type=Path, default=None, help="Optional directory containing prebuilt tlmc-<scope> snapshots")
    parser.add_argument("--wiki-root", type=Path, default=ROOT / "docs" / "wiki")
    parser.add_argument("--raw-cache-out", type=Path, default=None, help="Optional temp path to save raw WikiCacheData JSONs")
    parser.add_argument("--from-cache-dir", type=Path, default=None, help="Materialize directly from saved WikiCacheData JSONs without Docker")
    parser.add_argument("--scopes", default=",".join(SCOPES))
    parser.add_argument("--languages", default="en,zh")
    parser.add_argument("--model", default="gemini-3-flash-preview")
    parser.add_argument("--fallback-models", default="gemini-3.1-flash-lite,gpt-6.3-astra")
    parser.add_argument("--embed-model", default="text-embedding-3-small")
    parser.add_argument("--image", default="tlmc-deepwiki-backend:ephemeral")
    parser.add_argument("--port", type=int, default=18001)
    parser.add_argument("--task-timeout", type=int, default=900)
    parser.add_argument("--concise", action="store_true", help="Use concise mode instead of comprehensive")
    args = parser.parse_args(argv)

    selected_scopes = tuple(s.strip() for s in args.scopes.split(",") if s.strip())
    selected_langs = tuple(lang.strip() for lang in args.languages.split(",") if lang.strip())

    sidebars: dict[str, dict[str, list[dict[str, Any]]]] = {"en": {}, "zh": {}}
    sidebar_file = args.wiki_root / ".vitepress" / "sidebar.json"
    if sidebar_file.is_file():
        existing_sb = json.loads(sidebar_file.read_text(encoding="utf-8"))
        for k, v in existing_sb.items():
            if k.startswith("/zh/"):
                sidebars["zh"][k.strip("/")[3:].strip("/")] = v
            else:
                sidebars["en"][k.strip("/")] = v

    if args.from_cache_dir:
        for scope in selected_scopes:
            for lang in selected_langs:
                cfile = args.from_cache_dir / f"{scope}_{lang}.json"
                cache = json.loads(cfile.read_text(encoding="utf-8"))
                sidebars[lang][scope] = materialize_scope_wiki(args.wiki_root, scope, lang, cache)
        write_landing_pages_and_sidebar(args.wiki_root, sidebars)
        return 0

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    base_url_env = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
    if not api_key:
        print("ERROR: OPENAI_API_KEY must be provided in environment.", file=sys.stderr)
        return 2

    models = [args.model.strip()] + [m.strip() for m in args.fallback_models.split(",") if m.strip() and m.strip() != args.model.strip()]
    staging_dir = Path(tempfile.mkdtemp(prefix="tlmc-deepwiki-"))
    container_name = f"tlmc-deepwiki-ephemeral-{os.getpid()}"
    used_local_build = False

    try:
        if args.prebuilt_snapshots_dir:
            print(f"Using prebuilt clean snapshots from {args.prebuilt_snapshots_dir} ...", flush=True)
            snaps = {scope: args.prebuilt_snapshots_dir / f"tlmc-{scope}" for scope in selected_scopes}
            snapshots_mount_src = args.prebuilt_snapshots_dir.resolve()
        else:
            print(f"Building clean git snapshots in {staging_dir} ...", flush=True)
            snaps = build_clean_snapshots(args.repo_root, staging_dir / "snapshots", scopes=selected_scopes)
            snapshots_mount_src = (staging_dir / "snapshots").resolve()
        emb_cfg, gen_cfg, clients_init = _write_deepwiki_configs(
            staging_dir / "config",
            embed_model=args.embed_model,
            models=models,
        )
        adalflow_dir = staging_dir / "adalflow"
        adalflow_dir.mkdir(parents=True, exist_ok=True)

        image_to_run = _ensure_deepwiki_image(args.image, staging_dir)
        used_local_build = image_to_run == "tlmc-deepwiki-backend:ephemeral"

        public_local_repos = ":".join(f"/snapshots/{p.name}" for p in snaps.values())
        env_file = staging_dir / "dw.env"
        old_umask = os.umask(0o077)
        try:
            env_file.write_text(
                "\n".join(
                    [
                        f"OPENAI_API_KEY={api_key}",
                        f"OPENAI_BASE_URL={base_url_env}",
                        "PORT=8001",
                        "NODE_ENV=production",
                        "DEEPWIKI_EMBEDDER_TYPE=openai",
                        "DEEPWIKI_WIKI_PAGE_CONCURRENCY=4",
                        "DEEPWIKI_WIKI_PAGE_RETRIES=3",
                        f"DEEPWIKI_PUBLIC_LOCAL_REPOS={public_local_repos}",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
        finally:
            os.umask(old_umask)

        docker_cmd = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            container_name,
            "-p",
            f"127.0.0.1:{args.port}:8001",
            "--env-file",
            str(env_file),
            "-v",
            f"{snapshots_mount_src}:/snapshots:ro",
            "-v",
            f"{emb_cfg}:/app/api/config/embedder.json:ro",
            "-v",
            f"{gen_cfg}:/app/api/config/generator.json:ro",
            "-v",
            f"{clients_init}:/app/api/clients/__init__.py:ro",
            "-v",
            f"{adalflow_dir}:/root/.adalflow",
            image_to_run,
            "python",
            "-m",
            "api.main",
            "--port",
            "8001",
        ]
        subprocess.run(docker_cmd, check=True)
        # Immediately unlink env file after container start so secrets never sit on disk
        if env_file.exists():
            env_file.unlink()

        api_base = f"http://127.0.0.1:{args.port}"
        _wait_for_api(api_base, timeout_sec=90)
        print(f"Ephemeral DeepWiki-Open API ready on {api_base}", flush=True)

        if args.raw_cache_out:
            args.raw_cache_out.mkdir(parents=True, exist_ok=True)

        for scope in selected_scopes:
            container_repo_path = f"/snapshots/tlmc-{scope}"
            for lang in selected_langs:
                cache_data = _run_one_wiki_task(
                    api_base,
                    scope=scope,
                    container_repo_path=container_repo_path,
                    language=lang,
                    models=models,
                    comprehensive=not args.concise,
                    task_timeout_sec=args.task_timeout,
                )
                if args.raw_cache_out:
                    (args.raw_cache_out / f"{scope}_{lang}.json").write_text(
                        json.dumps(cache_data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                sidebars[lang][scope] = materialize_scope_wiki(args.wiki_root, scope, lang, cache_data)

        write_landing_pages_and_sidebar(args.wiki_root, sidebars)
        print("All requested scopes and languages materialized successfully.", flush=True)
        return 0
    finally:
        print(f"Cleaning up ephemeral container {container_name} and staging dir ...", flush=True)
        subprocess.run(["docker", "rm", "-f", container_name], capture_output=True)
        if used_local_build:
            subprocess.run(["docker", "rmi", "-f", "tlmc-deepwiki-backend:ephemeral"], capture_output=True)
        shutil.rmtree(staging_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
