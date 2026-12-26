#!/usr/bin/env bash
set -euo pipefail

# Install TLMC-supported CodingAgent CLIs into /usr/local/bin.
# Usage:
#   tlmc-install-coding-agents [all|none|<comma-or-space-separated list>]
# Supported agents: zcode, opencode, mcode, agy, claudecode, codex

RAW_SPEC="${1:-all}"
SPEC="$(printf '%s' "$RAW_SPEC" | tr '[:upper:]' '[:lower:]' | tr ',' ' ')"

if [ -z "$SPEC" ] || [ "$SPEC" = "none" ]; then
  echo "[tlmc] Skipping CodingAgent CLI installation (TLMC_CODING_AGENTS=${RAW_SPEC:-empty})."
  exit 0
fi

ALL_AGENTS=(zcode opencode mcode agy claudecode codex)
SELECTED=()

if [ "$SPEC" = "all" ]; then
  SELECTED=("${ALL_AGENTS[@]}")
else
  for item in $SPEC; do
    case "$item" in
      zcode|opencode|mcode|agy|claudecode|codex)
        SELECTED+=("$item")
        ;;
      claude)
        SELECTED+=(claudecode)
        ;;
      *)
        echo "[tlmc] ERROR: Unsupported coding agent '${item}'. Expected one of: ${ALL_AGENTS[*]}, all, none." >&2
        exit 2
        ;;
    esac
  done
fi

if [ "${#SELECTED[@]}" -eq 0 ]; then
  echo "[tlmc] No coding agents selected; skipping."
  exit 0
fi

NPM_PACKAGES=()
INSTALL_AGY=0
VERIFY_BINS=()

for agent in "${SELECTED[@]}"; do
  case "$agent" in
    zcode)
      NPM_PACKAGES+=("@clid/zcode")
      VERIFY_BINS+=(zcode)
      ;;
    opencode)
      NPM_PACKAGES+=("@opencode/cli")
      VERIFY_BINS+=(opencode)
      ;;
    mcode)
      NPM_PACKAGES+=("@minimax-ai/code")
      VERIFY_BINS+=(mcode)
      ;;
    claudecode)
      NPM_PACKAGES+=("@anthropic-ai/claude-code")
      VERIFY_BINS+=(claude)
      ;;
    codex)
      NPM_PACKAGES+=("@openai/codex")
      VERIFY_BINS+=(codex)
      ;;
    agy)
      INSTALL_AGY=1
      VERIFY_BINS+=(agy)
      ;;
  esac
done

if [ "${#NPM_PACKAGES[@]}" -gt 0 ]; then
  echo "[tlmc] Installing npm CodingAgent packages: ${NPM_PACKAGES[*]}"
  npm install -g --no-audit --no-fund "${NPM_PACKAGES[@]}"
  npm cache clean --force
fi

if [ "$INSTALL_AGY" -eq 1 ]; then
  echo "[tlmc] Installing Antigravity CLI (agy) into /usr/local/bin"
  curl -fsSL https://antigravity.google/cli/install.sh | bash -s -- --dir /usr/local/bin
fi

for bin in "${VERIFY_BINS[@]}"; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "[tlmc] ERROR: Expected binary '${bin}' not found in PATH after installation." >&2
    exit 1
  fi
done

echo "[tlmc] Installed CodingAgent CLIs: ${VERIFY_BINS[*]}"
