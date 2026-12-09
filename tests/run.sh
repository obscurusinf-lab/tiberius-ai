#!/bin/bash
# Офлайн-проверка всего Тиберия (бот, приложение, программа Tiberius). Нужны python3, playwright и Chrome.
# Запуск: bash tests/run.sh — копия бота во временной папке, фейковые Ollama/ComfyUI, Telegram — заглушка.
set -e
export PYTHONUNBUFFERED=1  # тесты выходят через os._exit — без этого вывод в трубу теряется
cd "$(dirname "$0")"
T=$(mktemp -d)
cp ../bot.py ../app.py ../stats.py ../studio/catalog.json "$T"/ && cp -r ../web "$T"/ && mkdir -p "$T/knowledge"
printf 'TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:11499\nCOMFY_URL=http://127.0.0.1:8199\nOLLAMA_MODEL=gemma4:12b\nUNET=z_image_turbo_bf16.safetensors\n' > "$T/.env"
echo "== бот: все команды и кнопки (владелец, гость, чужой)"; python3 harness.py "$T" | grep -v "^нажатые"
echo "== гость жмёт админские кнопки"; python3 priv.py "$T"
P=$(mktemp -d); cp -r "$T"/. "$P"/; rm -rf "$P/knowledge" "$P/scenes.db"; mkdir -p "$P/knowledge"
echo "== песочницы гостей"; python3 sandbox.py "$P"
K=$(mktemp -d); cp -r "$T"/. "$K"/; rm -rf "$K/knowledge" "$K/scenes.db"; mkdir -p "$K/knowledge"
echo "== закрытые документы и фото"; python3 private_kb.py "$K"
S=$(mktemp -d); cp -r "$T"/. "$S"/; rm -rf "$S/knowledge" "$S/scenes.db" "$S/kb_public.json" "$S/kb_github.json"; mkdir -p "$S/knowledge"
echo "== база и GitHub: отдельный репозиторий, белый список"; python3 kbsync.py "$S"
F=$(mktemp -d); cp -r "$T"/. "$F"/; rm -f "$F/profile.json"
echo "== профиль клиента"; python3 profile.py "$F"
E=$(mktemp -d); cp -r "$T"/. "$E"/; rm -rf "$E/knowledge" "$E/scenes.db"; mkdir -p "$E/knowledge"
echo "== выгрузка и панель сцены"; python3 export.py "$E"
rm -f "$T/app_users.json" "$T/owner.txt"
echo "== приложение: API, права, веб-клиент"; mkdir -p /tmp/shots; python3 apptest.py "$T" | grep -v "^OK"
I=$(mktemp -d); cp ../bot.py ../app.py ../stats.py ../studio/catalog.json "$I"/ && cp -r ../web "$I"/ && mkdir -p "$I/knowledge"
printf 'TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:11499\nCOMFY_URL=http://127.0.0.1:8199\nOLLAMA_MODEL=gemma4:12b\nUNET=z_image_turbo_bf16.safetensors\n' > "$I/.env"
echo "== английская версия: словари, бот и приложение по-английски, русский как был, /lang"; python3 i18ntest.py "$I" | grep -v "^OK"
S=$(mktemp -d); cp -r "$T"/. "$S"/; rm -f "$S/state.json" "$S/users.json" "$S/owner.txt"; printf 'STUDIO=1\nBOT_NAME=Ассистент\n' >> "$S/.env"
echo "== режим студии"; python3 harness.py "$S" | grep -E "проблем|упоминания автора|^  "
if [ -f ../tools/scrub.py ]; then echo "== чистка: имена и выпуск"; python3 scrubtest.py | grep -v "^OK"; fi
echo "== обновления только по согласию"; python3 updtest.py | grep -v "^OK" | grep -v "^---\|^    /\|^$"
echo "== сообщить об ошибке"; python3 issuetest.py | grep -v "^OK"
echo "== распознавание: GigaAM и откат на Whisper"; python3 stttest.py | grep -v "^OK"
echo "== whisper: не висит в памяти, поднимается на записи, выгружается после простоя"; python3 whispertest.py | grep -v "^OK"
echo "== переключатель голоса: .env, установка, .bat"; python3 sttswitchtest.py | grep -v "^OK"
echo "== мозг Qwen4 (llama.cpp): перевод запросов, откат на Gemma, переключатель"; python3 llmtest.py | grep -v "^OK"
C=$(mktemp -d); cp -r "$T"/. "$C"/
echo "== кэш префикса: выдержка базы и поиск не в начале запроса"; python3 cachetest.py "$C" | grep -v "^OK"
HND=$(mktemp -d); cp -r "$T"/. "$HND"/
echo "== руки: песочница, подтверждение, только хозяин"; python3 handstest.py "$HND"
echo "== приборы: скорость ответов из цифр серверов, железо, /stats"; python3 statstest.py | grep -v "^OK"
echo "== рисовалка: почему ComfyUI не работает, кнопка запуска, COMFY_AT_BOOT"; python3 comfytest.py | grep -v "^OK"
echo "== режим тишины: закрывает и llama-server с Qwen4"; python3 quiettest.py | grep -v "^OK"
echo "== запуск мозга: видеопамять, сервер от прошлого бота, без цензуры → обычная"; python3 brainstarttest.py | grep -v "^OK"
echo "== туннель: только разрешённые команды Ollama"; python3 tunneltest.py | grep -v "^OK"
echo "== гонки: файлы пользователей под замком, замок видеокарты с таймаутом"; python3 racetest.py | grep -v "^OK"
echo "== установщик: pip переживает обрыв связи"; python3 piptest.py | grep -v "^OK"
echo "== установщик: ход скачивания, связь, продолжение незаконченной установки"; python3 nettest.py | grep -v "^OK"
echo "== резервная копия данных, поворот журнала, текст сообщений не в журнале"; python3 backuptest.py | grep -v "^OK"
echo "== режимы мастера: кто ты"; python3 modetest.py | grep -v "^OK"
if [ -f ../tools/agent_guard.py ]; then echo "== агенты: охрана, подпись, откат"; python3 agenttest.py | grep -v "^OK"; fi
echo "== программа Tiberius"; if [ -d "${MG_DIR:-/tmp/mg/proj}" ]; then python3 mgrtest.py | grep -v "^OK"; else echo "пропущено: нет тестовой установки ${MG_DIR:-/tmp/mg/proj}"; fi
echo "== ВСЕ ТЕСТЫ ДОШЛИ ДО КОНЦА"
