"""Туннель к Ollama: только чат и список моделей; pull/delete/create и обход пути — 403."""
import base64, json, os, sys, tempfile, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)

import tunnel as T  # noqa: E402

PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


# --- импорт без .env ---
check("модуль импортируется без .env", T.SERVER is None and "TUNNEL_SERVER" not in T.ENV)

# --- разрешённые команды (Reins, обычные Ollama- и OpenAI-клиенты) ---
ALLOWED = [
    ("GET", "/"),
    ("HEAD", "/"),
    ("GET", "/api/version"),
    ("HEAD", "/api/tags"),
    ("GET", "/api/tags"),
    ("GET", "/api/ps"),
    ("POST", "/api/show"),
    ("POST", "/api/chat"),
    ("POST", "/api/generate"),
    ("POST", "/api/embed"),
    ("POST", "/api/embeddings"),
    ("GET", "/v1/models"),
    ("GET", "/v1/models/gemma4:12b"),
    ("GET", "/v1/models/hf.co/someone/Model-GGUF:Q4"),
    ("POST", "/v1/chat/completions"),
    ("POST", "/v1/completions"),
    ("POST", "/v1/embeddings"),
    ("OPTIONS", "/api/chat"),
    ("OPTIONS", "/v1/models/gemma4:12b"),
]
for method, path in ALLOWED:
    check(f"пускает {method} {path}", T.allowed(method, path))

check("query не подменяет путь чата", T.allowed("POST", "/api/chat?x=/api/pull"))
check("хвостовой слэш чата", T.allowed("POST", "/api/chat/"))
check("двойной слэш в чате", T.allowed("POST", "/api//chat"))
check("точка-сегмент", T.allowed("GET", "/./api/tags"))
check("регистр метода", T.allowed("post", "/api/chat"))
check("префикс /tiberius, если Caddy его не снял", T.allowed("POST", "/tiberius/api/chat"))
check("GET /tiberius/", T.allowed("GET", "/tiberius/"))
check("query у tags", T.allowed("GET", "/api/tags?digest=true"))

# --- опасные команды ---
REFUSED = [
    ("POST", "/api/pull"),
    ("POST", "/api/push"),
    ("POST", "/api/copy"),
    ("POST", "/api/create"),
    ("DELETE", "/api/delete"),
    ("POST", "/api/delete"),
    ("DELETE", "/api/chat"),  # удаление не из списка, даже на разрешённом пути
    ("POST", "/api/blobs/sha256:abc"),
    ("HEAD", "/api/blobs/sha256:abc"),
    ("GET", "/api/blobs/sha256:abc"),
    ("POST", "/api/blobs"),
    ("PUT", "/api/blobs/sha256:abc"),
    ("GET", "/api/pull"),
    ("POST", "/api/generate/../pull"),
    ("POST", "/api/chat/../pull"),
    ("POST", "/api/chat/../../api/pull"),
    ("POST", "/api/../api/pull"),
    ("POST", "/api/%2e%2e/pull"),
    ("POST", "/api/chat%2f../pull"),
    ("POST", "/api%2fpull"),
    ("POST", "/%2fapi/pull"),
    ("POST", "//api/pull"),
    ("POST", "/api/pull?x=/api/chat"),
    ("POST", "/api/pull#/api/chat"),
    ("POST", "http://127.0.0.1:11434/api/chat"),  # полный URL — отказ (не свой путь)
    ("POST", "http://127.0.0.1:11434/api/pull"),
    ("POST", "/api/chat/../../../api/pull"),
    ("POST", "/api/..%2fpull"),
    ("POST", "/api/pull%00"),
    ("POST", "/api\\pull"),
    ("POST", "/api/chat/..\\/pull"),
    ("POST", "/api/%2e%2e/%2e%2e/api/pull"),
    ("POST", "/api/%252e%252e/pull"),
    ("POST", "/API/PULL"),
    ("POST", "/api/create/"),
    ("GET", "/api/create"),
    ("POST", "/v1/models/../api/pull"),
    ("GET", "/v1/models/../../api/pull"),
    ("POST", ""),
    ("POST", "/api/chat\x00/../pull"),
]
for item in REFUSED:
    method, path = item[0], item[1]
    check(f"отклоняет {method} {path!r}", not T.allowed(method, path))

check("normalize: обход через .. — None", T.normalize_path("/api/chat/../pull") is None)
check("normalize: %2f — None", T.normalize_path("/api%2fpull") is None)
check("normalize: chat остаётся /api/chat", T.normalize_path("/api/chat?x=1") == "/api/chat")

# --- свой список из .env ---
allow, prefixes = T.parse_allow("GET /api/tags, POST /api/chat, GET /v1/models/*")
check("свой список: tags можно", T.allowed("GET", "/api/tags", allow=allow, prefixes=prefixes))
check("свой список: generate нельзя", not T.allowed("POST", "/api/generate", allow=allow, prefixes=prefixes))
check("свой список: префикс моделей", T.allowed("GET", "/v1/models/x", allow=allow, prefixes=prefixes))
check("свой список: pull всё равно нельзя", not T.allowed("POST", "/api/pull", allow=allow, prefixes=prefixes))
check("пустой TUNNEL_OLLAMA_ALLOW — как по умолчанию", T.parse_allow("  ") == (None, None))
check("пустой список не открывает pull", not T.allowed("POST", "/api/pull"))

# переопределение через ENV
old_env = dict(T.ENV)
T.ENV = {"TUNNEL_OLLAMA_ALLOW": "GET /api/version"}
try:
    check("ENV: только version", T.allowed("GET", "/api/version") and not T.allowed("POST", "/api/chat"))
finally:
    T.ENV = old_env
check("после сброса ENV снова пускает чат", T.allowed("POST", "/api/chat"))


# --- handle: отказ не идёт в Ollama, в журнале только метод и путь ---
class FakeResp:
    def __init__(self, status=200, body=b""):
        self.status = status
        self._body = body
        self._sent = False

    def read(self):
        return self._body

    def read1(self, n):
        if self._sent:
            return b""
        self._sent = True
        return self._body

    def getheaders(self):
        return [("Content-Type", "application/json")]


calls = {"ollama": [], "resp": []}


class FakeOllama:
    def __init__(self, *a, **k):
        pass

    def request(self, method, path, body=None, headers=None):
        calls["ollama"].append({"method": method, "path": path, "body": body, "headers": headers})

    def getresponse(self):
        return FakeResp(200, b'{"ok":true}')


class FakeServer:
    def request(self, method, url, body=None, headers=None, **k):
        data = b""
        if body is not None and not isinstance(body, (bytes, bytearray)):
            data = b"".join(body)
        elif body:
            data = body
        calls["resp"].append({"method": method, "url": url, "data": data, "headers": headers})

    def getresponse(self):
        return FakeResp()


logf = tempfile.NamedTemporaryFile("w+", encoding="utf-8", delete=False)
logf.close()
T.LOG = logf.name

def _quiet_log(*a):
    s = __import__("time").strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    with open(T.LOG, "a", encoding="utf-8") as f:
        f.write(s + "\n")

T.log = _quiet_log
T.SERVER = urllib.parse.urlsplit("https://example.test/tiberius-tunnel")
T.AUTH = "Basic testdata"
T.http.client.HTTPConnection = FakeOllama
T.conn = lambda timeout: FakeServer()


def job(method, path, body=b"secret-body", headers=None):
    return {
        "id": "job1",
        "method": method,
        "path": path,
        "headers": headers or {"Authorization": "Basic super-secret", "Content-Type": "application/json"},
        "body": base64.b64encode(body).decode(),
    }


def logtxt():
    return open(logf.name, encoding="utf-8").read()


calls["ollama"].clear(); calls["resp"].clear(); open(logf.name, "w").close()
T.handle(job("POST", "/api/pull", body=b'{"name":"evil"}'))
data = calls["resp"][0]["data"] if calls["resp"] else b""
check("отклонённый pull не идёт в Ollama", calls["ollama"] == [])
check("на сервер уходит 403", b'"status": 403' in data and T.REFUSE_MSG.encode() in data)
check("в журнале есть метод и путь pull", "отклонён" in logtxt() and "POST" in logtxt() and "/api/pull" in logtxt())
check("в журнале нет тела и заголовков", "secret-body" not in logtxt() and "super-secret" not in logtxt() and '{"name"' not in logtxt())

for path in ("/api/delete", "/api/create", "/api/copy", "/api/push", "/api/blobs/sha256:aa", "/api/chat/../pull", "/api%2fpull"):
    calls["ollama"].clear(); calls["resp"].clear()
    T.handle(job("POST" if "delete" not in path else "DELETE", path))
    check(f"handle не зовёт Ollama для {path}", calls["ollama"] == [] and calls["resp"] and b'"status": 403' in calls["resp"][0]["data"])

calls["ollama"].clear(); calls["resp"].clear(); open(logf.name, "w").close()
T.handle(job("POST", "/api/chat", body=b'{"model":"gemma"}'))
check("разрешённый чат идёт в Ollama", len(calls["ollama"]) == 1 and calls["ollama"][0]["path"] == "/api/chat")
check("чат отдаётся не 403", calls["resp"] and b'"status": 200' in calls["resp"][0]["data"] and b'"status": 403' not in calls["resp"][0]["data"])
check("журнал чата без тела", "gemma" not in logtxt() and "super-secret" not in logtxt())

# файл доедет обновлением с GitHub (список в bot.py не меняем)
botsrc = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
import re
m = re.search(r"^CODE_FILES = \((.*?)\)", botsrc, re.S | re.M)
listed = re.findall(r'"([^"]+)"', m.group(1)) if m else []
check("CODE_FILES уже содержит tunnel.py", "tunnel.py" in listed, listed)

print("ТУННЕЛЬ: провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
