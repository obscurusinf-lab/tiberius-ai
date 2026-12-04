#!/bin/bash
# Офлайн-проверка всего Тиберия (бот, приложение, программа Tiberius). Нужны python3, playwright и Chrome.
# Запуск: bash tests/run.sh — копия бота во временной папке, фейковые Ollama/ComfyUI, Telegram — заглушка.
set -e
cd "$(dirname "$0")"
T=$(mktemp -d)
cp ../bot.py ../app.py ../studio/catalog.json "$T"/ && cp -r ../web "$T"/ && mkdir -p "$T/knowledge"
printf 'TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:11499\nCOMFY_URL=http://127.0.0.1:8199\nOLLAMA_MODEL=gemma4:12b\nUNET=z_image_turbo_bf16.safetensors\n' > "$T/.env"
echo "== бот: все команды и кнопки (владелец, гость, чужой)"; python3 harness.py "$T" | grep -v "^нажатые"
echo "== гость жмёт админские кнопки"; python3 priv.py "$T"
P=$(mktemp -d); cp -r "$T"/. "$P"/; rm -rf "$P/knowledge" "$P/scenes.db"; mkdir -p "$P/knowledge"
echo "== песочницы гостей"; python3 sandbox.py "$P"
F=$(mktemp -d); cp -r "$T"/. "$F"/; rm -f "$F/profile.json"
echo "== профиль клиента"; python3 profile.py "$F"
E=$(mktemp -d); cp -r "$T"/. "$E"/; rm -rf "$E/knowledge" "$E/scenes.db"; mkdir -p "$E/knowledge"
echo "== выгрузка и панель сцены"; python3 export.py "$E"
rm -f "$T/app_users.json" "$T/owner.txt"
echo "== приложение: API, права, веб-клиент"; mkdir -p /tmp/shots; python3 apptest.py "$T" | grep -v "^OK"
S=$(mktemp -d); cp -r "$T"/. "$S"/; rm -f "$S/state.json" "$S/users.json" "$S/owner.txt"; printf 'STUDIO=1\nBOT_NAME=Ассистент\n' >> "$S/.env"
echo "== режим студии"; python3 harness.py "$S" | grep -E "проблем|упоминания Петра|^  "
if [ -f ../tools/scrub.py ]; then echo "== чистка: имена и выпуск"; python3 scrubtest.py | grep -v "^OK"; fi
echo "== обновления только по согласию"; python3 updtest.py | grep -v "^OK" | grep -v "^---\|^    /\|^$"
echo "== сообщить об ошибке"; python3 issuetest.py | grep -v "^OK"
echo "== программа Tiberius"; if [ -d "${MG_DIR:-/tmp/mg/proj}" ]; then python3 mgrtest.py | grep -v "^OK"; else echo "пропущено: нет тестовой установки ${MG_DIR:-/tmp/mg/proj}"; fi
