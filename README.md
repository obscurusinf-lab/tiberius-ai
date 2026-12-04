# Тиберий — собственный ИИ на вашем компьютере

Локальный ассистент для небольшой команды: языковые модели и генерация картинок работают на одном ноутбуке или ПК с видеокартой. Переписка, сценарии и документы не уходят в облачные нейросети.

Сделан фокус-пуллером для съёмочной площадки, поэтому главный инструмент — **разбор сценария**: две модели независимо размечают каждую сцену (реквизит, костюм, грим, транспорт, массовка, трюки, спецэффекты), человек решает спорное, а Тиберий следит за континьюити предметов от сцены к сцене.

![Разбор сценария](docs/screenshots/desk-script.png)

## Что умеет

- **Разговор** через Ollama (по умолчанию Gemma 4 12B, запасная Qwen). Вопросы о фактах проверяет поиском и даёт ссылки.
- **База знаний**: Word, PDF, Excel, Final Draft, .txt, .md. Отвечает по документам и называет источник, а если ответа нет — говорит «не знаю».
- **Разбор сценария** — отдельное окно:
  - сценарий в американской раскладке, метки подсвечены прямо в тексте;
  - у каждой метки есть цитата и владелец («чей»); метку можно переименовать, удалить или вернуть;
  - точное имя предмета («сумка Нины») модели запоминают и используют в следующих сценах;
  - разделы «Персонажи», «Предметы», «Локации», «Таймлайн», «Карта связей»;
  - чат про конкретную сцену;
  - выгрузка листов цехам.
- **Картинки** через ComfyUI: FLUX.2 klein, Z-Image Turbo, Qwen Image. Модель выбирается под задачу, есть правка фото и надписи по-русски.
- **Голос**: распознавание (Whisper) и ответ голосом (Piper).
- **Где работает**: Telegram-бот, PWA-приложение для телефона и окно на самом компьютере. У гостей отдельные права и свои папки в базе.
- **Самопроверка**: сам поднимает Ollama и ComfyUI, а если они не стартуют — объясняет почему (порт занят, мало видеопамяти, ошибка в журнале).
- **Установщик Tiberius Studio** (Windows): подбирает модели под железо, ставит Ollama и ComfyUI, обновляет по подписанным выпускам (ed25519).

| | |
|---|---|
| ![Персонажи](docs/screenshots/desk-chars.png) | ![Предметы и континьюити](docs/screenshots/desk-items.png) |
| ![Таймлайн](docs/screenshots/desk-days.png) | ![Локации](docs/screenshots/desk-places.png) |

Скриншоты сняты на выдуманном демо-сценарии «Ливень».

## Как устроено

- `bot.py` — весь бот: Telegram, модели, база знаний, разбор сценария. Python 3.13+, только стандартная библиотека; Pillow нужен лишь для надписей на картинках.
- `app.py` + `web/` — приложение (API, вход по паролю, окно «Разбор сценария»).
- `tunnel.py`, `relay/` — доступ с телефона, когда у компьютера нет белого адреса: ноутбук сам ходит на ваш сервер за запросами.
- `studio/` — установщик и менеджер обновлений; `studio/release.py` подписывает выпуски.
- `tests/` — офлайн-проверка: фейковые Ollama, ComfyUI и Telegram, браузерные тесты через Playwright.

## Установка (вручную)

1. Поставить [Ollama](https://ollama.com) и скачать модель: `ollama pull gemma4:12b`. Для базы знаний ещё `ollama pull bge-m3`.
2. Для картинок — ComfyUI (Comfy Desktop) и модели (`download-models.bat`, `download-flux.bat`).
3. Скопировать `.env.example` в `.env` и вписать `TELEGRAM_TOKEN` от @BotFather. `TUNNEL_SERVER` и `TELEGRAM_PROXY` — по желанию. Свой сервер обновлений для установщика — переменная окружения `TIBERIUS_UPDATE_URL`.
4. Запустить `python bot.py` (на Windows — `start.bat`). Первый, кто напишет боту `/start`, становится хозяином.
5. Окно на компьютере: `python tiberius_app.pyw`, адрес `http://127.0.0.1:8095`.

На Windows проще всего готовый установщик `Tiberius-Setup-*.exe` (ссылка в описании репозитория) или `studio/Установщик.bat` из исходников: мастер сам покажет, какие модели потянет ваша видеокарта. Установщик не подписан — Windows предупредит о «неизвестном издателе».

Проверки: `bash tests/run.sh` (нужны python3, Playwright и Chromium).

## Лицензия

[AGPL-3.0](LICENSE). Пользоваться, менять и разворачивать у себя — можно. Если даёте доступ к изменённой версии другим людям (в том числе по сети), откройте им её исходный код.

У каждой модели своя лицензия: например, Qwen Image — только для некоммерческого использования. Установщик показывает лицензию рядом с моделью.

Автор — Пётр, фокус-пуллер. Связь: Telegram [@zloy_karlik](https://t.me/zloy_karlik) или Issues.

---

**English.** Tiberius is a self-hosted AI assistant for small film crews. Chat, knowledge base, image generation and voice all run locally on one GPU laptop through Ollama and ComfyUI, so nothing goes to cloud LLMs. Its main tool is screenplay breakdown: two local models tag every scene (props, wardrobe, makeup, vehicles, extras, stunts, SFX), a human resolves the disagreements, and item continuity is tracked across scenes. It also has character, location, timeline and relationship views. You can use it through Telegram, a PWA, or a desktop window. Pure Python standard library, AGPL-3.0. The UI is in Russian. Contact: Telegram [@zloy_karlik](https://t.me/zloy_karlik).
