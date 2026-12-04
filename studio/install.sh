#!/bin/sh
# Тиберий для студии — установка на Linux и macOS. Нужен python3 (на Mac: xcode-select --install или python.org).
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Нет python3 — поставь его и запусти снова"; exit 1; }
exec python3 install.py "$@"
