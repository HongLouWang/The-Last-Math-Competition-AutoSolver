"""Shared, prebuilt Mathlib template; task projects hard-link its .lake/packages."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from tlmc.config import LeanCfg
from tlmc.paths import lean_template_dir
from tlmc.proc import Runner, run_cmd

PACKAGE_NAME = "TlmcSubmission"
COPIED = ("lean-toolchain", "lake-manifest.json", "lakefile.toml")
MAIN_PLACEHOLDER = "import Mathlib\n\n-- Main theorem goes here. Main.lean must import every module of the proof.\n"


class LeanTemplateError(Exception):
    pass


def render_lakefile(mathlib_tag: str) -> str:
    return (
        f'name = "{PACKAGE_NAME}"\n'
        'defaultTargets = ["Main"]\n\n'
        "[[require]]\n"
        'name = "mathlib"\n'
        'git = "https://github.com/leanprover-community/mathlib4.git"\n'
        f'rev = "{mathlib_tag}"\n\n'
        "[[lean_lib]]\n"
        'name = "Main"\n'
    )


def _step(runner: Runner, args: list[str], cwd: Path, timeout: float) -> None:
    r = runner(args, cwd=cwd, timeout_s=timeout)
    if r.returncode != 0:
        raise LeanTemplateError(f"{' '.join(args)} failed: {r.stderr.strip()[-800:]}")


def ensure_template(cfg: LeanCfg, root: Path | None = None, runner: Runner = run_cmd) -> Path:
    root = root or lean_template_dir()
    stamp = root / ".tlmc-stamp"
    want = f"{cfg.toolchain} {cfg.mathlib_tag}"
    if stamp.exists() and stamp.read_text().strip() == want and (root / ".lake" / "packages" / "mathlib").exists():
        return root
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / "lean-toolchain").write_text(cfg.toolchain + "\n")
    (root / "lakefile.toml").write_text(render_lakefile(cfg.mathlib_tag))
    (root / "Main.lean").write_text("import Mathlib\n")
    _step(runner, ["lake", "update"], root, 3600)
    _step(runner, ["lake", "exe", "cache", "get"], root, 3600)
    _step(runner, ["lake", "build"], root, 7200)
    stamp.write_text(want + "\n")
    return root


def link_packages(dst: Path, template: Path) -> None:
    target = dst / ".lake" / "packages"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    src = str(template / ".lake" / "packages")
    try:
        subprocess.run(["cp", "-al", src, str(target)], check=True, capture_output=True)
    except subprocess.CalledProcessError:
        # Hard links need the same filesystem; fall back to a real copy.
        if target.exists():
            shutil.rmtree(target)
        subprocess.run(["cp", "-a", src, str(target)], check=True)


def instantiate_lean_project(dst: Path, template: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for name in COPIED:
        shutil.copy2(template / name, dst / name)
    if not (dst / "Main.lean").exists():
        (dst / "Main.lean").write_text(MAIN_PLACEHOLDER)
    (dst / ".gitignore").write_text(".lake/\n")
    link_packages(dst, template)
