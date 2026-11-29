#!/usr/bin/env bash
set -euo pipefail

PLUGIN_DIR="$HOME/.gemini/config/plugins/token-usage-tracker"
CACHE_DIR="$HOME/.gemini/config/plugin_data/token-usage-tracker"
BIN_DIR="${AGY_TOKENS_BIN_DIR:-$HOME/.local/bin}"
PURGE_CACHE=0

for arg in "$@"; do
  case "$arg" in
    --purge-cache) PURGE_CACHE=1 ;;
    *)
      printf 'Usage: %s [--purge-cache]\n' "$0" >&2
      exit 1
      ;;
  esac
done

if [ -d "$PLUGIN_DIR" ]; then
  rm -rf "$PLUGIN_DIR"
  printf '[token-usage-tracker] Removed plugin: %s\n' "$PLUGIN_DIR"
fi

if [ -f "$BIN_DIR/agy-tokens" ]; then
  rm -f "$BIN_DIR/agy-tokens"
  printf '[token-usage-tracker] Removed CLI wrapper: %s/agy-tokens\n' "$BIN_DIR"
fi

if [ "$PURGE_CACHE" -eq 1 ] && [ -d "$CACHE_DIR" ]; then
  rm -rf "$CACHE_DIR"
  printf '[token-usage-tracker] Removed cache: %s\n' "$CACHE_DIR"
fi

printf '[token-usage-tracker] Uninstall complete.\n'
