# -*- coding: utf-8 -*-
"""
Туннель «телефон → сервер → ноутбук» для доступа к Ollama откуда угодно (с VPN и без).
Ноутбук сам ходит на сервер за запросами (входящих подключений нет), выполняет их у локальной Ollama
и отдаёт ответ потоком. Серверная часть — deploy/tiberius-relay в репозитории игры.
Только стандартная библиотека. Настройки в .env: TUNNEL_SERVER (https://…/tiberius-tunnel), TUNNEL_AUTH (Basic …).

Через туннель пропускаются только команды чата, списка моделей и версии (Reins и обычные Ollama-клиенты).
Скачать, удалить, скопировать или создать модель (pull/delete/copy/create/push/blobs) нельзя — ответ 403.
Список можно расширить в .env: TUNNEL_OLLAMA_ALLOW=GET /api/tags, POST /api/chat, GET /v1/models/*
"""
import base64, http.client, json, os, threading, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
SERVER = None
AUTH = None
OLLAMA = ("127.0.0.1", 11434)
LOG = os.path.join(HERE, "tunnel.log")

# То, чем пользуются Reins и обычные Ollama/OpenAI-клиенты для чата. Нельзя менять модели на диске.
DEFAULT_ALLOW = (
    ("GET", "/"),
    ("HEAD", "/"),
    ("GET", "/api/version"),
    ("HEAD", "/api/version"),
    ("GET", "/api/tags"),
    ("HEAD", "/api/tags"),
    ("GET", "/api/ps"),
    ("HEAD", "/api/ps"),
    ("POST", "/api/show"),
    ("POST", "/api/chat"),
    ("POST", "/api/generate"),
    ("POST", "/api/embed"),
    ("POST", "/api/embeddings"),
    ("GET", "/v1/models"),
    ("HEAD", "/v1/models"),
    ("POST", "/v1/chat/completions"),
    ("POST", "/v1/completions"),
    ("POST", "/v1/embeddings"),
)
# OpenAI-клиенты смотрят карточку модели: GET /v1/models/<имя>, имя может содержать «/».
DEFAULT_PREFIX = (
    ("GET", "/v1/models/"),
    ("HEAD", "/v1/models/"),
)
REFUSE_MSG = "Эта команда через туннель запрещена."
_ENCODED_SEP = ("%2f", "%5c", "%00")


def read_env(path=None):
    out = {}
    try:
        for line in open(path or os.path.join(HERE, ".env"), encoding="utf-8"):
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def parse_allow(text):
    """Разобрать TUNNEL_OLLAMA_ALLOW: «METHOD path, METHOD path». Путь с хвостовым /* — префикс."""
    allow, prefixes = [], []
    if not text or not str(text).strip():
        return None, None
    for part in str(text).replace("\n", ",").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split(None, 1)
        if len(bits) != 2:
            continue
        method, path = bits[0].strip().upper(), bits[1].strip()
        if path.endswith("/*"):
            path = path[:-1]  # /v1/models/
            if not path.startswith("/"):
                path = "/" + path
            prefixes.append((method, path.lower()))
        else:
            if not path.startswith("/"):
                path = "/" + path
            path = path.lower().rstrip("/") or "/"
            allow.append((method, path))
    return tuple(allow), tuple(prefixes)


def _configured_lists():
    allow, prefixes = parse_allow(ENV.get("TUNNEL_OLLAMA_ALLOW", ""))
    if allow is None:
        return DEFAULT_ALLOW, DEFAULT_PREFIX
    return allow, prefixes


def normalize_path(raw):
    """Путь без query и фрагмента, или None если запрос пытается обойти проверку."""
    if not isinstance(raw, str) or not raw or "\x00" in raw or "\\" in raw:
        return None
    # Полный URL или «//хост/путь» не пропускаем.
    if raw[0] not in "/?" and "://" in raw[:16]:
        return None
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        return None
    path = parsed.path or "/"
    if "\\" in path or "\x00" in path:
        return None
    low = path.lower()
    if any(tok in low for tok in _ENCODED_SEP):
        return None
    try:
        decoded = urllib.parse.unquote(path, errors="strict")
    except Exception:
        return None
    if "\\" in decoded or "\x00" in decoded or any(tok in decoded.lower() for tok in _ENCODED_SEP):
        return None
    # Повторное декодирование не должно открыть «..» или разделитель.
    again = urllib.parse.unquote(decoded)
    if again != decoded and ("\\" in again or "\x00" in again or ".." in again.split("/") or
                             any(tok in again.lower() for tok in _ENCODED_SEP)):
        return None
    parts = decoded.split("/")
    if any(p == ".." for p in parts):
        return None
    # Схлопнуть пустые сегменты и «.», оставить ведущий /.
    # Если Caddy не снял префикс /tiberius, снимаем сами (только этот префикс).
    clean = [p for p in parts if p not in ("", ".")]
    if clean and clean[0].lower() == "tiberius":
        clean = clean[1:]
    return "/" + "/".join(clean)


def _log_path(raw):
    """Для журнала: путь без query и без тела."""
    if not isinstance(raw, str):
        return "?"
    return raw.split("?", 1)[0].split("#", 1)[0]


def allowed(method, raw_path, allow=None, prefixes=None):
    """Можно ли выполнить этот запрос у локальной Ollama."""
    if allow is None or prefixes is None:
        allow, prefixes = _configured_lists()
    method = (method or "").strip().upper()
    path = normalize_path(raw_path)
    if not method or path is None:
        return False
    key = path.lower() or "/"
    if method == "OPTIONS":
        return any(p == key for _, p in allow) or any(key.startswith(p) for _, p in prefixes)
    if (method, key) in allow or (method, key.rstrip("/") or "/") in allow:
        return True
    return any(method == m and key.startswith(p) for m, p in prefixes)


def log(*a):
    s = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    print(s, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(s + "\n")
    except Exception:
        pass


def conn(timeout):
    return http.client.HTTPSConnection(SERVER.hostname, SERVER.port or 443, timeout=timeout)


def _reply(job, status, body, content_type="text/plain; charset=utf-8"):
    payload = body if isinstance(body, (bytes, bytearray)) else str(body).encode()

    def stream():
        yield (json.dumps({"status": status, "headers": {"Content-Type": content_type}}) + "\n").encode()
        yield payload

    try:
        c = conn(900)
        c.request("POST", SERVER.path.rstrip("/") + "/resp/" + job["id"], body=stream(), encode_chunked=True,
                  headers={"Authorization": AUTH, "Transfer-Encoding": "chunked"})
        c.getresponse().read()
    except Exception as e:
        log("не отдал ответ:", _log_path(job.get("path")), e)


def handle(job):
    """Выполнить запрос телефона у локальной Ollama и потоком отдать ответ на сервер"""
    method, path = job.get("method") or "", job.get("path") or ""
    if not allowed(method, path):
        log("отклонён", method, _log_path(path))
        return _reply(job, 403, REFUSE_MSG)
    t0 = time.time()
    try:
        oc = http.client.HTTPConnection(*OLLAMA, timeout=900)
        hdrs = {k: v for k, v in job["headers"].items() if k.lower() not in ("origin", "referer")}
        oc.request(job["method"], job["path"], body=base64.b64decode(job["body"]) or None, headers=hdrs)
        r = oc.getresponse()
        head = {"status": r.status, "headers": {k: v for k, v in r.getheaders()}}

        def stream():
            yield (json.dumps(head) + "\n").encode()
            while True:
                b = r.read1(16384)
                if not b:
                    break
                yield b
    except Exception as e:
        msg = f"Ollama на ноутбуке не ответила: {e}".encode()

        def stream():
            yield (json.dumps({"status": 502, "headers": {"Content-Type": "text/plain; charset=utf-8"}}) + "\n").encode()
            yield msg
    try:
        c = conn(900)
        c.request("POST", SERVER.path.rstrip("/") + "/resp/" + job["id"], body=stream(), encode_chunked=True,
                  headers={"Authorization": AUTH, "Transfer-Encoding": "chunked"})
        c.getresponse().read()
        log(job["method"], _log_path(job["path"]), f"{time.time() - t0:.1f} c")
    except Exception as e:
        log("не отдал ответ:", _log_path(job.get("path")), e)


def main():
    global ENV, SERVER, AUTH
    ENV = read_env()
    if not ENV.get("TUNNEL_SERVER") or not ENV.get("TUNNEL_AUTH"):
        raise SystemExit("в .env нужны TUNNEL_SERVER и TUNNEL_AUTH")
    SERVER = urllib.parse.urlsplit(ENV["TUNNEL_SERVER"])
    AUTH = ENV["TUNNEL_AUTH"]
    log("туннель запущен:", ENV["TUNNEL_SERVER"])
    fails = 0
    while True:
        try:
            c = conn(40)
            c.request("GET", SERVER.path.rstrip("/") + "/poll", headers={"Authorization": AUTH})
            r = c.getresponse()
            data = r.read()
            if r.status == 200:
                threading.Thread(target=handle, args=(json.loads(data),), daemon=True).start()
            elif r.status != 204:
                raise RuntimeError(f"сервер ответил {r.status}: {data[:200]!r}")
            if fails:
                log("связь восстановлена")
            fails = 0
        except Exception as e:
            fails += 1
            if fails in (1, 10) or fails % 100 == 0:
                log("нет связи с сервером:", e)
            time.sleep(min(30, 2 * fails))


if __name__ == "__main__":
    main()
