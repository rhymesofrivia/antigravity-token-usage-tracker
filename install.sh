#!/usr/bin/env bash
set -euo pipefail

REPO_SLUG="${AGY_TOKENS_REPO:-rhymesofrivia/antigravity-token-usage-tracker}"
BRANCH="${AGY_TOKENS_BRANCH:-main}"
PLUGIN_DIR="$HOME/.gemini/config/plugins/token-usage-tracker"
BIN_DIR="${AGY_TOKENS_BIN_DIR:-$HOME/.local/bin}"

log() { printf '[token-usage-tracker] %s\n' "$*"; }
err() { printf '[token-usage-tracker] Error: %s\n' "$*" >&2; }

find_python() {
  for cmd in python3 python; do
    if command -v "$cmd" >/dev/null 2>&1; then
      if "$cmd" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null; then
        printf '%s\n' "$cmd"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python || true)"
if [ -z "$PYTHON_BIN" ]; then
  err "Python 3.8+ is required. Install Python 3 and re-run."
  exit 1
fi
log "Using Python: $PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))"

# Determine source directory (local checkout vs curl | bash)
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

TMP_DIR=""
cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/plugin.json" ] && [ -f "$SCRIPT_DIR/scripts/usage_report.py" ]; then
  SRC_DIR="$SCRIPT_DIR"
  log "Installing from local directory: $SRC_DIR"
else
  if ! command -v curl >/dev/null 2>&1; then
    err "curl is required for remote installation."
    exit 1
  fi
  if ! command -v tar >/dev/null 2>&1; then
    err "tar is required for remote installation."
    exit 1
  fi
  TMP_DIR="$(mktemp -d)"
  ARCHIVE_URL="https://github.com/$REPO_SLUG/archive/refs/heads/$BRANCH.tar.gz"
  log "Downloading $ARCHIVE_URL..."
  curl -fsSL "$ARCHIVE_URL" -o "$TMP_DIR/repo.tar.gz"
  tar -xzf "$TMP_DIR/repo.tar.gz" -C "$TMP_DIR"
  SRC_DIR="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  if [ -z "$SRC_DIR" ] || [ ! -f "$SRC_DIR/plugin.json" ]; then
    err "Downloaded archive did not contain plugin.json."
    exit 1
  fi
fi

mkdir -p "$PLUGIN_DIR" "$PLUGIN_DIR/assets" "$PLUGIN_DIR/skills/token-usage" "$PLUGIN_DIR/scripts" "$BIN_DIR"

cp "$SRC_DIR/plugin.json" "$PLUGIN_DIR/plugin.json"
cp "$SRC_DIR/README.md" "$PLUGIN_DIR/README.md"
[ -f "$SRC_DIR/LICENSE" ] && cp "$SRC_DIR/LICENSE" "$PLUGIN_DIR/LICENSE"
cp "$SRC_DIR/assets/logo.svg" "$PLUGIN_DIR/assets/logo.svg"
[ -f "$SRC_DIR/assets/preview.svg" ] && cp "$SRC_DIR/assets/preview.svg" "$PLUGIN_DIR/assets/preview.svg"
cp "$SRC_DIR/skills/token-usage/SKILL.md" "$PLUGIN_DIR/skills/token-usage/SKILL.md"
cp "$SRC_DIR/scripts/usage_report.py" "$PLUGIN_DIR/scripts/usage_report.py"
chmod +x "$PLUGIN_DIR/scripts/usage_report.py"

cp "$SRC_DIR/bin/agy-tokens" "$BIN_DIR/agy-tokens"
chmod +x "$BIN_DIR/agy-tokens"

log "Plugin installed to: $PLUGIN_DIR"
log "CLI wrapper installed to: $BIN_DIR/agy-tokens"

case ":${PATH}:" in
  *":$BIN_DIR:"*)
    log "Ready! Run: agy-tokens"
    ;;
  *)
    log "Note: $BIN_DIR is not in your PATH."
    log "Add it with:"
    printf '\n  export PATH="%s:$PATH"\n\n' "$BIN_DIR"
    log "Then run: agy-tokens"
    ;;
esac
