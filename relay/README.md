# Сервер студии: доступ к Tiberius из интернета

Tiberius работает на компьютере студии и сам ходит на сервер студии за запросами (long-poll), входящих подключений к студии нет. Сервер — любой VPS студии (Ubuntu/Debian, 1 ядро/1 ГБ): только передаёт трафик, ничего не хранит. HTTPS заканчивается на сервере студии, третьих лиц в цепочке нет.

**Поставить** (на VPS, root):

    curl -fsSL https://your-server.example/tiberius-updates/relay/install.sh | sudo bash
    # свой домен (A-запись уже на сервер):  … | sudo DOMAIN=ai.studio.ru bash

Ставит Caddy 2.10.2 (GitHub, иначе apt) и `relay.py` в /opt/tiberius-relay, службы `tiberius-relay` и `tiberius-caddy`, печатает адрес и ключ. Повторный запуск безопасен (ключ сохраняется). Без домена — `https://<ip-через-дефисы>.sslip.io`.

**Подключить**: менеджер Tiberius на компьютере студии → «Из интернета» → адрес + ключ. В .env пишутся `APP_TUNNEL`, `APP_TUNNEL_AUTH` (Basic studio:ключ), `APP_PUBLIC_URL`; Tiberius перезапускается и начинает ходить на сервер.

- `relay.py` — урезанная копия deploy/tiberius-relay/relay.py из репозитория игры (только приложение, порты 8082/8083 на 127.0.0.1, плюс `GET /ping` для менеджера).
- Защита входа: в app.py кроме 5 попыток на логин — 20 неудачных входов с одного адреса за 15 минут → блок (адрес из X-Forwarded-For, который ставит Caddy).
- Файлы публикуются тем же `studio/release.py` в `tiberius-updates/relay/` (не версионно — всегда последняя).
