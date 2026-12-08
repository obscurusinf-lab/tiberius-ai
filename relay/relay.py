"""
Ретранслятор Tiberius для сервера СТУДИИ (свой VPS студии; ставится relay/install.sh).
Компьютер с Tiberius в студии не принимает входящих — он сам ходит сюда за запросами (long-poll)
и отдаёт ответы потоком. Сервер только передаёт трафик, ничего не хранит и не считает.

  :8082 — люди (Caddy, весь сайт, вход проверяет сам Tiberius)  ↔  :8083 — Tiberius студии (/tiberius-app-tunnel, ключ)
Сторона Tiberius: GET /poll забирает запрос, POST /resp/<id> отдаёт ответ (первая строка — JSON {status, headers}),
GET /ping — проверка ключа из менеджера (ничего не забирает).
Только стандартная библиотека Python. Порты слушают только 127.0.0.1 — снаружи только через Caddy (HTTPS).
Основа — deploy/tiberius-relay/relay.py в репозитории игры (сервер автора).
"""
import base64, json, queue, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Pair:
    def __init__(self, offline):
        self.jobs = queue.Queue()
        self.pending = {}  # id -> {"head": Queue(1), "body": Queue()}
        self.last_poll = 0.0
        self.offline = offline


HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authorization", "authorization", "host", "content-length"}


def read_body(h):
    """Тело запроса: по Content-Length или chunked — целиком (для запросов телефона)"""
    if h.headers.get("Transfer-Encoding", "").lower() == "chunked":
        return b"".join(iter_chunked(h.rfile))
    n = int(h.headers.get("Content-Length") or 0)
    return h.rfile.read(n) if n else b""


def iter_chunked(f):
    while True:
        line = f.readline()
        if not line:
            return
        size = int(line.split(b";")[0].strip() or b"0", 16)
        if size == 0:
            while f.readline() not in (b"\r\n", b"\n", b""):
                pass
            return
        yield f.read(size)
        f.readline()


class Phone(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    pair = None

    def log_message(self, *a):
        pass

    def handle_any(self):
        P = self.pair
        if time.time() - P.last_poll > 60:
            return self.plain(502, P.offline)
        jid = uuid.uuid4().hex
        slot = {"head": queue.Queue(1), "body": queue.Queue()}
        P.pending[jid] = slot
        P.jobs.put({"id": jid, "method": self.command, "path": self.path,
                  "headers": {k: v for k, v in self.headers.items() if k.lower() not in HOP},
                  "body": base64.b64encode(read_body(self)).decode()})
        try:
            head = slot["head"].get(timeout=60)
        except queue.Empty:
            P.pending.pop(jid, None)
            return self.plain(504, "Tiberius не ответил за минуту.")
        try:
            self.send_response(head.get("status", 502))
            for k, v in head.get("headers", {}).items():
                if k.lower() not in HOP:
                    self.send_header(k, v)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                chunk = slot["body"].get(timeout=900)
                if chunk is None:
                    break
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (queue.Empty, BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        finally:
            P.pending.pop(jid, None)

    def plain(self, code, text):
        b = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = handle_any


class Laptop(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    pair = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/ping"):
            b = json.dumps({"relay": "tiberius", "tiberius_online": time.time() - self.pair.last_poll < 60}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        if not self.path.startswith("/poll"):
            return self.send_error(404)
        P = self.pair
        P.last_poll = time.time()
        try:
            job = P.jobs.get(timeout=25)
        except queue.Empty:
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        b = json.dumps(job).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
        P.last_poll = time.time()

    def do_POST(self):
        if not self.path.startswith("/resp/"):
            return self.send_error(404)
        slot = self.pair.pending.get(self.path[6:])
        chunks = iter_chunked(self.rfile) if self.headers.get("Transfer-Encoding", "").lower() == "chunked" else iter([read_body(self)])
        buf, head_sent = b"", False
        for c in chunks:
            if slot is None:
                continue  # телефон уже ушёл — дочитываем и выбрасываем
            if not head_sent:
                buf += c
                if b"\n" not in buf:
                    continue
                line, buf = buf.split(b"\n", 1)
                slot["head"].put(json.loads(line))
                head_sent = True
                c, buf = buf, b""
            if c:
                slot["body"].put(c)
        if slot is not None:
            if not head_sent:
                slot["head"].put({"status": 502, "headers": {}})
            slot["body"].put(None)
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()


def serve(port, base, pair):
    handler = type(base.__name__, (base,), {"pair": pair})
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


if __name__ == "__main__":
    app = Pair("Tiberius сейчас не на связи: компьютер в студии выключен, спит или нет интернета.")
    threading.Thread(target=serve, args=(8082, Phone, app), daemon=True).start()
    print("relay: люди :8082 ↔ Tiberius :8083", flush=True)
    serve(8083, Laptop, app)
