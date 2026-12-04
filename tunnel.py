# -*- coding: utf-8 -*-
"""
Туннель «телефон → сервер → ноутбук» для доступа к Ollama откуда угодно (с VPN и без).
Ноутбук сам ходит на сервер за запросами (входящих подключений нет), выполняет их у локальной Ollama
и отдаёт ответ потоком. Серверная часть — deploy/tiberius-relay в репозитории игры.
Только стандартная библиотека. Настройки в .env: TUNNEL_SERVER (https://…/tiberius-tunnel), TUNNEL_AUTH (Basic …).
"""
import base64, http.client, json, os, threading, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for line in open(os.path.join(HERE, ".env"), encoding="utf-8"):
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.strip().split("=", 1)
        ENV[k.strip()] = v.strip()
SERVER = urllib.parse.urlsplit(ENV["TUNNEL_SERVER"])
AUTH = ENV["TUNNEL_AUTH"]
OLLAMA = ("127.0.0.1", 11434)
LOG = os.path.join(HERE, "tunnel.log")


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


def handle(job):
    """Выполнить запрос телефона у локальной Ollama и потоком отдать ответ на сервер"""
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
        log(job["method"], job["path"], f"{time.time() - t0:.1f} c")
    except Exception as e:
        log("не отдал ответ:", job["path"], e)


def main():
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
