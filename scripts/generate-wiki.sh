#!/usr/bin/env bash
set -euo pipefail

# Secret-free reproducible wrapper to generate docs/wiki/ via an ephemeral
# loopback-bound AsyncFuncAI/deepwiki-open container and destroy it on exit.
#
# Required environment variables:
#   OPENAI_API_KEY   - API key for OpenAI-compatible LLM + Embedding provider
# Optional environment variables:
#   OPENAI_BASE_URL  - Custom base URL (default: https://api.openai.com/v1)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PYTHON_BIN="${REPO_ROOT}/.venv/bin/python"
else
  PYTHON_BIN="python3"
fi

"${PYTHON_BIN}" "${REPO_ROOT}/scripts/wiki/generate_deepwiki.py" --repo-root "${REPO_ROOT}" "$@"
"${PYTHON_BIN}" "${REPO_ROOT}/scripts/wiki/validate_wiki.py" --wiki-root "${REPO_ROOT}/docs/wiki"

