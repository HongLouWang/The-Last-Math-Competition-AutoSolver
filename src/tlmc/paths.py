"""Canonical runtime paths. Everything mutable lives under var/ (git-ignored)."""

import os
from pathlib import Path

from tlmc.config import repo_root


def var_dir() -> Path:
    env = os.environ.get("TLMC_VAR_DIR", "").strip()
    return Path(env) if env else repo_root() / "var"


def mirror_dir() -> Path:
    return var_dir() / "mirror"


def runs_dir() -> Path:
    return var_dir() / "runs"


def reviews_dir() -> Path:
    return var_dir() / "reviews"


def archive_dir() -> Path:
    return var_dir() / "archive"


def lean_template_dir() -> Path:
    return var_dir() / "lean-template"


def templates_dir() -> Path:
    return repo_root() / "templates"


def accounts_dir() -> Path:
    return var_dir() / "accounts"
