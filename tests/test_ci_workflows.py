import re
import subprocess
from pathlib import Path

from tlmc.config import repo_root

SHA_PIN_RE = re.compile(r"@[0-9a-f]{40}(?:\s+#.*)?$")
IPV4_RE = re.compile(r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b")
ALLOWED_IPV4_RE = re.compile(r"^(?:127\.0\.0\.1|0\.0\.0\.0|10\.0\.0\.\d+|192\.0\.2\.\d+)$")
FORBIDDEN_HOST_PORT_RE = re.compile(
    r"\b(?:" + "|".join(["80" + "89", "22" + "08", "63" + "84", "54" + "33"]) + r")\b"
)

SUBMODULE_DIRS = (
    "The-Last-Math-Competition-AutoResolver-Dashboard-Server",
    "The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend",
    "The-Last-Math-Competition-AutoResolver-Terminal",
)


def _repo_dirs() -> list[Path]:
    root = repo_root()
    dirs = [root]
    for dirname in SUBMODULE_DIRS:
        subdir = root / dirname
        if (subdir / ".github" / "workflows").is_dir():
            dirs.append(subdir)
    return dirs


def _extract_run_blocks(text: str) -> list[tuple[int, str]]:
    """Extract inline and block `run:` scripts from GitHub Actions YAML using stdlib only."""
    lines = text.splitlines()
    blocks: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip(" ")
        if stripped.startswith("#"):
            i += 1
            continue
        match = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", line)
        if not match:
            i += 1
            continue

        base_indent = len(match.group(1))
        if line.lstrip(" ").startswith("- "):
            base_indent += 2
        rest = match.group(2).strip()
        start_line = i + 1

        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            collected: list[str] = []
            i += 1
            block_indent: int | None = None
            while i < len(lines):
                cur = lines[i]
                if not cur.strip():
                    collected.append("")
                    i += 1
                    continue
                cur_indent = len(cur) - len(cur.lstrip(" "))
                if cur_indent <= base_indent:
                    break
                if block_indent is None:
                    block_indent = cur_indent
                collected.append(cur[block_indent:] if len(cur) >= block_indent else cur.lstrip(" "))
                i += 1
            blocks.append((start_line, "\n".join(collected)))
            continue

        blocks.append((start_line, rest))
        i += 1
    return blocks


def test_no_auto_server_deployment_workflows_or_scripts_exist() -> None:
    root = repo_root()
    assert not (root / "scripts" / "server-ci-deploy.sh").exists()

    forbidden_tokens = (
        "DEPLOY_SSH_",
        "AUTO_DEPLOY_ENABLED",
        "server-ci-deploy",
        "tlmc-ci-deploy",
        "deploy-main",
        "deploy-dashboard-",
    )

    for repo_dir in _repo_dirs():
        wf_dir = repo_dir / ".github" / "workflows"
        assert (wf_dir / "ci.yml").is_file(), f"Missing ci.yml in {repo_dir}"
        assert not (wf_dir / "deploy.yml").exists(), f"deploy.yml must not exist in {repo_dir}"

        for wf in sorted(wf_dir.glob("*.yml")):
            text = wf.read_text(encoding="utf-8")
            for token in forbidden_tokens:
                assert token not in text, f"{wf} must not reference {token}"
            assert re.search(r"^\s{2}deploy:\s*$", text, re.MULTILINE) is None, (
                f"{wf} must not define a deploy job"
            )


def test_no_exposed_server_ips_or_custom_host_ports() -> None:
    for repo_dir in _repo_dirs():
        ls_out = subprocess.check_output(["git", "-C", str(repo_dir), "ls-files"], text=True)
        candidates = {repo_dir / rel for rel in ls_out.splitlines() if rel != "package-lock.json"}
        for extra_dir in (repo_dir / ".github",):
            if extra_dir.is_dir():
                candidates.update(p for p in extra_dir.rglob("*") if p.is_file())

        for path in sorted(candidates):
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue

            for m in IPV4_RE.finditer(text):
                ip = m.group(0)
                assert ALLOWED_IPV4_RE.match(ip), f"Non-allowlisted IPv4 {ip} found in {path}"

            port_match = FORBIDDEN_HOST_PORT_RE.search(text)
            assert port_match is None, f"Forbidden host port {port_match.group(0)} found in {path}"


def test_all_workflows_pin_action_shas_avoid_run_interpolation_and_guard_cache_writes() -> None:
    for repo_dir in _repo_dirs():
        wf_dir = repo_dir / ".github" / "workflows"
        for wf in sorted(wf_dir.glob("*.yml")):
            text = wf.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                stripped = line.lstrip()
                if stripped.startswith("#"):
                    continue
                uses_match = re.match(r"^(?:-\s+)?uses:\s*([^\s#]+)", stripped)
                if uses_match:
                    ref = uses_match.group(1)
                    if not ref.startswith("./"):
                        assert SHA_PIN_RE.search(line), f"{wf}:{lineno} uses unpinned action: {ref}"

                cache_match = re.match(r"^cache-to:\s*(.+)$", stripped)
                if cache_match:
                    assert "github.event_name != 'pull_request'" in cache_match.group(1), (
                        f"{wf}:{lineno} must prevent pull_request cache writes"
                    )

            for lineno, block in _extract_run_blocks(text):
                assert "${{" not in block, f"{wf}:{lineno} interpolates ${{{{...}}}} directly inside run:"
