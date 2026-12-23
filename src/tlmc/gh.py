"""Thin wrapper over the `gh` CLI. The token (if any) is passed via GH_TOKEN only."""

from __future__ import annotations

import json
import os

from tlmc.proc import Runner, run_cmd

PR_LIST_FIELDS = "number,title,headRefName,author,files,url"
PR_VIEW_FIELDS = "number,state,mergedAt,closedAt,comments,reviews,url,reviewDecision,statusCheckRollup,headRefName"


class GhError(Exception):
    pass


class GhClient:
    def __init__(self, token: str | None, runner: Runner = run_cmd):
        self._token = token
        self._run = runner

    def _gh(self, *args: str) -> str:
        env = {**os.environ, "GH_PROMPT_DISABLED": "1"}
        if self._token:  # otherwise rely on the ambient `gh auth` login
            env["GH_TOKEN"] = self._token
        r = self._run(["gh", *args], env=env, timeout_s=180)
        if r.returncode != 0:
            raise GhError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: {r.stderr.strip()[:500]}")
        return r.stdout

    def list_open_prs(self, repo: str) -> list[dict]:
        return json.loads(self._gh("pr", "list", "--repo", repo, "--state", "open", "--limit", "1000",
                                   "--json", PR_LIST_FIELDS))

    def pr_view(self, repo: str, number: int) -> dict:
        return json.loads(self._gh("pr", "view", str(number), "--repo", repo, "--json", PR_VIEW_FIELDS))

    def pr_create(self, repo: str, head: str, base: str, title: str, body: str) -> tuple[int, str]:
        out = self._gh("pr", "create", "--repo", repo, "--head", head, "--base", base,
                       "--title", title, "--body", body)
        url = out.strip().splitlines()[-1].strip()
        return int(url.rstrip("/").rsplit("/", 1)[1]), url

    def repo_sync(self, fork: str) -> None:
        self._gh("repo", "sync", fork, "--branch", "main")

    def pr_inline_comments(self, repo: str, number: int) -> list[dict]:
        out = self._gh("api", f"repos/{repo}/pulls/{number}/comments", "--paginate").strip()
        return json.loads(out or "[]")

    def pr_failed_log(self, repo: str, run_id: str) -> str:
        return self._gh("run", "view", str(run_id), "--repo", repo, "--log-failed")[-8000:]

    def pr_close(self, repo: str, number: int, comment: str) -> None:
        self._gh("pr", "close", str(number), "--repo", repo, "--comment", comment)

    def pr_reopen(self, repo: str, number: int) -> None:
        self._gh("pr", "reopen", str(number), "--repo", repo)
