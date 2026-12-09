"""Мозг Qwen4 через llama.cpp: перевод запросов Ollama <-> llama-server (OpenAI), откат на Gemma, маршрут моделей,
переключатель llm_switch.py (.env, докачка, проверка сервера) и .bat. Без GPU и без модели: llama-server и Ollama — фейковые."""
import hashlib, json, os, re, shutil, socket, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
PROB = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------- фейковые Ollama и llama-server ----------
LL = {"mode": "ok", "health": 200, "bodies": [], "script": []}
OL = {"bodies": []}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, obj, code=200, ctype="application/json"):
        b = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")


class Ollama(H):
    def do_GET(self):
        if self.path.startswith("/api/tags"):
            return self.out({"models": [{"name": n} for n in ("gemma4:12b", "qwen3.5:9b", "bge-m3:latest")]})
        if self.path.startswith("/api/ps"):
            return self.out({"models": [{"name": n} for n in OL.get("loaded", [])]})
        self.out({}, 404)

    def do_POST(self):
        b = self.body()
        if self.path == "/api/chat":
            OL["bodies"].append(b)
            if b.get("stream"):
                lines = [{"message": {"content": "ответ "}}, {"message": {"content": "gemma"}, "done": True}]
                return self.out(b"".join(json.dumps(x).encode() + b"\n" for x in lines), ctype="application/x-ndjson")
            return self.out({"message": {"role": "assistant", "content": "ответ gemma"}})
        if self.path == "/api/generate" and b.get("keep_alive") == 0:
            OL.setdefault("unloaded", []).append(b.get("model"))
        self.out({})


class Llama(H):
    def do_GET(self):
        if self.path == "/health":
            return self.out({"status": "ok"} if LL["health"] == 200 else {"error": "loading"}, LL["health"])
        if self.path == "/props":
            body = {"modalities": {"vision": bool(LL.get("vision"))}}
            if LL.get("model_path"):
                body["model_path"] = LL["model_path"]
            return self.out(body)
        self.out({}, 404)

    def do_POST(self):
        b = self.body()
        LL["bodies"].append(b)
        if LL["mode"] == "error":
            return self.out({"error": {"code": 500, "message": "boom"}}, 500)
        msg = LL["script"].pop(0) if LL["script"] else {"role": "assistant", "content": "ответ qwen4"}
        if not b.get("stream"):
            return self.out({"choices": [{"index": 0, "message": msg, "finish_reason": "stop"}], "timings": {"predicted_per_second": 15.5}})
        ev = []
        if msg.get("reasoning_content"):
            ev.append({"reasoning_content": msg["reasoning_content"]})
        for part in re.findall(r".{1,4}", msg.get("content") or "", re.S):
            ev.append({"content": part})
        for i, tc in enumerate(msg.get("tool_calls") or []):
            a = tc["function"]["arguments"]
            ev.append({"tool_calls": [{"index": i, "id": tc["id"], "type": "function", "function": {"name": tc["function"]["name"], "arguments": a[:5]}}]})
            ev.append({"tool_calls": [{"index": i, "function": {"arguments": a[5:]}}]})
        data = b"".join(b"data: " + json.dumps({"choices": [{"index": 0, "delta": d}]}, ensure_ascii=False).encode() + b"\n\n" for d in ev)
        self.out(data + b"data: [DONE]\n\n", ctype="text/event-stream")


def serve(cls, port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


OPORT, LPORT = free_port(), free_port()
serve(Ollama, OPORT)
LSRV = serve(Llama, LPORT)

# ---------- бот в отдельной папке со своим .env ----------
T = tempfile.mkdtemp()
for f in ("bot.py", "llm_switch.py", "stt_switch.py"):
    shutil.copy(os.path.join(ROOT, f), T)
open(os.path.join(T, ".env"), "w").write(f"TELEGRAM_TOKEN=123:TEST\nOLLAMA_URL=http://127.0.0.1:{OPORT}\nOLLAMA_MODEL=gemma4:12b\n"
                                         f"LLM_ENGINE=llamacpp\nLLAMA_PORT={LPORT}\n")
sys.path.insert(0, T)
os.chdir(T)
import bot as B  # noqa: E402
import llm_switch as LS  # noqa: E402

LOG = []
B.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
KICK = []
B.llama_kick = lambda: KICK.append(1)

check("настройки: LLM_ENGINE=llamacpp, адрес llama-server только 127.0.0.1 и порт из .env",
      B.LLM_ENGINE == "llamacpp" and B.LLAMA_URL == f"http://127.0.0.1:{LPORT}")

# 1. сообщения Ollama -> OpenAI
msgs = [{"role": "system", "content": "Ты Тиберий."}, {"role": "system", "content": "Выдержки из базы."},
        {"role": "user", "content": "Погода?"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "погода Москва"}}},
                                                             {"function": {"name": "script_scenes", "arguments": {"place": "кухня"}}}]},
        {"role": "tool", "content": "сцены: 3", "tool_name": "script_scenes"},
        {"role": "tool", "content": "+5, ясно", "tool_name": "web_search"},
        {"role": "system", "content": "Поиск закончен."}]
om = B.llama_messages(msgs)
check("системные из начала — одно сообщение", om[0] == {"role": "system", "content": "Ты Тиберий.\n\nВыдержки из базы."} and om[1]["role"] == "user")
tc = om[2]["tool_calls"]
check("вызовы инструментов: id, type=function, аргументы — строка JSON (кириллица как есть)",
      [c["id"] for c in tc] == ["call_0", "call_1"] and all(c["type"] == "function" for c in tc)
      and json.loads(tc[0]["function"]["arguments"]) == {"query": "погода Москва"} and "погода" in tc[0]["function"]["arguments"])
check("ответы инструментов связаны с вызовами по имени (tool_call_id)",
      om[3] == {"role": "tool", "tool_call_id": "call_1", "content": "сцены: 3"} and om[4]["tool_call_id"] == "call_0")
check("системное посреди разговора → пользовательское с пометкой (шаблон Qwen не терпит системное не в начале)",
      om[5] == {"role": "user", "content": "[Указание программы] Поиск закончен."})
check("картинки и лишние поля Ollama не уходят", all(set(m) <= {"role", "content", "tool_calls", "tool_call_id"} for m in om))

# 2. тело запроса
b = B.llama_body([{"role": "user", "content": "x"}], think=False, tools=B.SEARCH_TOOL, temperature=0.3, num_predict=400)
check("тело: модель qwen4, температура, max_tokens, инструменты как есть, без размышления",
      b["model"] == "qwen4" and b["temperature"] == 0.3 and b["max_tokens"] == 400 and b["tools"] == B.SEARCH_TOOL
      and b["reasoning_effort"] == "none" and b["chat_template_kwargs"] == {"enable_thinking": False} and b["stream"] is False)
b = B.llama_body([{"role": "user", "content": "x"}], think=True)
check("think=True → enable_thinking, без max_tokens, если не задан", b["chat_template_kwargs"] == {"enable_thinking": True}
      and "reasoning_effort" not in b and "max_tokens" not in b)
check("think='low' → reasoning_effort=low", B.llama_body([{"role": "user", "content": "x"}], think="low")["reasoning_effort"] == "low")
schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
check("JSON-схема (fmt) → response_format json_schema", B.llama_body([{"role": "user", "content": "x"}], fmt=schema)["response_format"]
      == {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}})
check("fmt='json' → json_object", B.llama_body([{"role": "user", "content": "x"}], fmt="json")["response_format"] == {"type": "json_object"})

# 3. ответ OpenAI -> Ollama
r = B.llama_msg({"content": None, "reasoning_content": "думаю", "tool_calls": [
    {"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": "{\"query\": \"курс\"}"}},
    {"id": "c2", "type": "function", "function": {"name": "web_search", "arguments": "не json"}}]})
check("ответ: tool_calls как у Ollama (аргументы — словарь), thinking, content строка",
      r == {"content": "", "tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "курс"}}},
                                          {"function": {"name": "web_search", "arguments": "не json"}}], "thinking": "думаю"})

# 4. ollama_chat → llama-server
LL["bodies"].clear(); OL["bodies"].clear()
r = B.ollama_chat([{"role": "system", "content": "s"}, {"role": "user", "content": "привет"}], num_predict=50, temperature=0.2)
check("основная модель → llama-server (Ollama не трогается)", r.get("content") == "ответ qwen4" and len(LL["bodies"]) == 1 and not OL["bodies"], (r, OL["bodies"]))
check("в llama-server ушли температура и предел длины", LL["bodies"][0]["temperature"] == 0.2 and LL["bodies"][0]["max_tokens"] == 50)
r = B.ollama_chat([{"role": "user", "content": "x"}], model=B.cur_model())
check("model = текущая основная → тоже llama-server", r.get("content") == "ответ qwen4")
LL["bodies"].clear()
B.ollama_chat([{"role": "user", "content": "сцены"}], fmt=schema, temperature=0)
check("ответ по схеме уходит с response_format", LL["bodies"][0].get("response_format", {}).get("type") == "json_schema")

# 5. маршрут: что остаётся на Ollama
for name, kw in (("голосовая модель (TALK_MODEL)", {"model": B.talk_model()}), ("«Подумать глубже» (DEEP_MODEL)", {"model": B.DEEP_MODEL}),
                 ("судья/разметка с явной моделью", {"model": "gigachat-lightning:q4"})):
    LL["bodies"].clear(); OL["bodies"].clear()
    r = B.ollama_chat([{"role": "user", "content": "x"}], **kw)
    check(f"{name} → Ollama", r.get("content") == "ответ gemma" and not LL["bodies"] and OL["bodies"][0]["model"] == kw["model"], (kw, OL["bodies"][:1]))
LL["bodies"].clear(); OL["bodies"].clear()
r = B.ollama_chat([{"role": "user", "content": "что на фото?", "images": ["AAAA"]}])
check("сообщение с картинкой → Ollama (Qwen4 запущен без зрения)", r.get("content") == "ответ gemma" and not LL["bodies"])
check("голосовая модель — не основная (иначе тест маршрута ничего не проверяет)", B.talk_model() != B.cur_model(), B.talk_model())
B.LLM_ENGINE = "ollama"
LL["bodies"].clear(); OL["bodies"].clear()
r = B.ollama_chat([{"role": "user", "content": "x"}])
check("LLM_ENGINE=ollama → всё как раньше, llama-server не трогается", r.get("content") == "ответ gemma" and not LL["bodies"])
B.LLM_ENGINE = "llamacpp"

# 6. откат на Gemma
LL["mode"] = "error"; OL["bodies"].clear(); LOG.clear()
r = B.ollama_chat([{"role": "user", "content": "x"}])
check("llama-server ответил ошибкой → эту фразу отвечает Gemma, в журнале причина",
      r.get("content") == "ответ gemma" and OL["bodies"] and OL["bodies"][0]["model"] == "gemma4:12b" and any("отвечаю Gemma" in l for l in LOG), LOG)
LL["mode"] = "ok"; LL["health"] = 503; KICK.clear(); OL["bodies"].clear(); LOG.clear(); B.LLAMA["told"] = 0
r = B.ollama_chat([{"role": "user", "content": "x"}])
check("llama-server ещё грузится / не отвечает → Gemma сразу, сервер поднимается в фоне",
      r.get("content") == "ответ gemma" and KICK and any("не отвечает" in l for l in LOG), (r, LOG))
LL["health"] = 200
LL["mode"] = "ok"
LSRV.shutdown(); LSRV.server_close()
OL["bodies"].clear(); LOG.clear(); B.LLAMA["told"] = 0
r = B.ollama_chat([{"role": "user", "content": "x"}])
check("llama-server выключен совсем → Gemma", r.get("content") == "ответ gemma" and OL["bodies"])
LSRV = serve(Llama, LPORT)

# 7. поток: текст по кускам, размышление, вызов инструмента по частям
seen = []
LL["script"] = [{"role": "assistant", "content": "Привет, автор-мир!", "reasoning_content": "хм"}]
r = B.ollama_chat([{"role": "user", "content": "x"}], on_text=lambda t, th: seen.append((t, th)))
check("поток: итог собран, on_text получает растущий текст", r["content"] == "Привет, автор-мир!" and seen[-1] == ("Привет, автор-мир!", False)
      and len(seen) > 3 and r.get("thinking") == "хм")
check("поток: сначала сигнал «думает»", seen[0] == ("", True))
check("поток: stream=true в запросе", LL["bodies"][-1]["stream"] is True)
LL["script"] = [{"role": "assistant", "content": "", "tool_calls": [{"id": "abc", "type": "function",
                                                                  "function": {"name": "web_search", "arguments": "{\"query\": \"новости\"}"}}]}]
r = B.ollama_chat([{"role": "user", "content": "x"}], tools=B.SEARCH_TOOL, on_text=lambda t, th: None)
check("поток: вызов инструмента из кусков → как у Ollama", r["tool_calls"] == [{"function": {"name": "web_search", "arguments": {"query": "новости"}}}], r)

# 8. полный круг chat_answer с поиском
B.web_search = lambda q, pages=2: f"найдено по «{q}»: +3"
LL["bodies"].clear()
LL["script"] = [{"role": "assistant", "content": "", "tool_calls": [{"id": "x7", "type": "function",
                                                                  "function": {"name": "web_search", "arguments": "{\"query\": \"погода\"}"}}]},
                {"role": "assistant", "content": "Сейчас +3."}]
ans = B.chat_answer([{"role": "system", "content": "s"}, {"role": "user", "content": "погода?"}], False, search=True)
second = LL["bodies"][1]["messages"] if len(LL["bodies"]) > 1 else []
check("chat_answer: поиск через llama-server и ответ по найденному", ans == "Сейчас +3." and len(LL["bodies"]) == 2, (ans, len(LL["bodies"])))
check("второй круг: вызов с id и ответ инструмента с тем же tool_call_id",
      any(m.get("tool_calls") for m in second) and any(m.get("role") == "tool" and m.get("tool_call_id") == "call_0" and "+3" in m["content"] for m in second)
      and next(m for m in second if m.get("tool_calls"))["tool_calls"][0]["id"] == "call_0", second)

# 9. видеокарта и запуск
STOP = []
orig_stop = B.llama_stop
B.llama_stop = lambda why="": STOP.append(why)
B.free_llm()
check("free_llm (рисование, 27B, игра) закрывает и llama-server", STOP)
B.llama_stop = orig_stop
B.LLAMA["fail"] = 0
LL["health"] = 503
LOG.clear()
ok = B.llama_start(wait=1)
check("llama.cpp не установлен → llama_start False, подсказка про llm-qwen4.bat", ok is False and any("llm-qwen4.bat" in l for l in LOG) and B.LLAMA["fail"] > 0, LOG)
LL["health"] = 200
check("llama_start: сервер уже отвечает → True без запуска", B.llama_start(wait=1) is True)
src = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
boot = src[src.index("def services_boot"):src.index("def _ollama_ok():", src.index("def services_boot"))]
check("запуск Тиберия: при LLM_ENGINE=llamacpp поднимает llama-server и не грузит Gemma в видеокарту",
      "llama_kick()" in boot and 'if LLM_ENGINE != "llamacpp":' in boot)

# ---------- llm_switch.py ----------
say_log = []
LS.say = lambda *a: say_log.append(" ".join(str(x) for x in a))
cfg = LS.config({}, "/x")
check("настройки по умолчанию: порт 8081, окно 32768, папка llm, эксперты 40 слоёв в памяти, кэш 5120, -ub 2048, MTP 1, без mmap",
      cfg["port"] == 8081 and cfg["ctx"] == 32768 and cfg["dir"] == os.path.join("/x", "llm") and cfg["cpu_moe"] == "40" and cfg["fit_target"] == 2048
      and cfg["moe_cache"] == 5120 and cfg["ubatch"] == 2048 and cfg["mtp"] == 1 and cfg["load_mode"] == "none")
cmd = LS.server_cmd(cfg, "/x/llama-server")
s = " ".join(cmd)
check("команда: 127.0.0.1, порт, окно, alias qwen4, flash attention, кэш q8_0, engram с диска, без зрения",
      all(x in s for x in ("--host 127.0.0.1", "--port 8081", "-c 32768", "--alias qwen4", "-fa on", "-ctk q8_0", "-ctv q8_0",
                           "--lazy-mode on", "-ot per_layer_token_embd=CPU", "--no-mmproj", "--jinja"))
      and cmd[2].endswith("Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf"))
# 06.12.2026: --fit вместе с -ot у llama.cpp не работает (abort → все слои в видеокарту → 7,7 ГБ в общей памяти, 5 ток/с).
# По замеру на ноуте (tools/llm_bench.py) быстрее всего: эксперты в памяти + кэш 5 ГБ + -ub 2048 + MTP 1 + без mmap — 76 ток/с
check("по умолчанию — без автоподбора: --fit off -ngl all --n-cpu-moe 40 --moe-cache-mib 5120 -ub/-b 2048, MTP 1, --load-mode none",
      "--fit off -ngl all --n-cpu-moe 40 --moe-cache-mib 5120" in s and "-ub 2048 -b 2048" in s
      and "--spec-type draft-mtp --spec-draft-n-max 1" in s and "--load-mode none" in s and "--fit on" not in s and "--fit-target" not in s)
s = " ".join(LS.server_cmd(LS.config({"LLAMA_CPU_MOE": "auto", "LLAMA_MOE_CACHE": "0", "LLAMA_UBATCH": "0", "LLAMA_MTP": "0",
                                      "LLAMA_LOAD_MODE": "auto", "LLAMA_FIT_TARGET": "3000"}, "/x"), "/x/s"))
check("LLAMA_CPU_MOE=auto → старый автоподбор --fit; нули и auto выключают кэш, -ub, MTP и --load-mode",
      "--fit on --fit-target 3000" in s and all(x not in s for x in ("--n-cpu-moe", "--moe-cache-mib", "-ub ", "--spec-type", "--load-mode", "-ngl")))
s = " ".join(LS.server_cmd(LS.config({"LLAMA_MOE_CACHE": "0", "LLAMA_LOAD_MODE": "mmap", "LLAMA_MTP": "2", "LLAMA_UBATCH": "1024"}, "/x"), "/x/s"))
check("свои LLAMA_MOE_CACHE=0, LLAMA_LOAD_MODE=mmap, LLAMA_MTP=2, LLAMA_UBATCH=1024",
      "--moe-cache-mib" not in s and "--load-mode mmap" in s and "--spec-draft-n-max 2" in s and "-ub 1024 -b 1024" in s)
cmd = LS.server_cmd(LS.config({"LLAMA_CPU_MOE": "30", "LLAMA_CTX": "65536", "LLAMA_PORT": "8090", "LLAMA_MODEL": "/m/a.gguf", "LLAMA_ARGS": "--threads 8"}, "/x"), "/x/s")
s = " ".join(cmd)
check("LLAMA_CPU_MOE → --n-cpu-moe и все слои в видеокарту без автоподбора; свои окно, порт, модель, ключи",
      "--n-cpu-moe 30" in s and "-ngl all" in s and "--fit off" in s and "-c 65536" in s and "--port 8090" in s and "-m /m/a.gguf" in s and s.endswith("--threads 8"))
check("закреплены: сборка llama.cpp, ревизия модели, sha256 и размеры",
      LS.LLAMA_BUILD == "b13002" and len(LS.HF_REV) == 40 and all(re.fullmatch(r"[0-9a-f]{64}", h) and n > 0 for _, n, h in LS.MODEL_FILES)
      and all(re.fullmatch(r"[0-9a-f]{64}", h) for _, a in LS.VARIANTS_WIN + LS.VARIANTS_LINUX for _, _, h in a)
      and [n for n, _ in LS.VARIANTS_WIN] == ["cuda-13.5", "vulkan"] and LS.VARIANTS_WIN[0][1][0][0] == "llama-b13002-bin-win-cuda-13.5-x64.zip"
      and sum(n for _, n, _ in LS.MODEL_FILES) == 32036540704)

# ---------- tools/llm_bench.py: замер наборов ключей ----------
import importlib.util as _ilu  # noqa: E402
_sp = _ilu.spec_from_file_location("llm_bench", os.path.join(ROOT, "tools", "llm_bench.py"))
BENCH = _ilu.module_from_spec(_sp)
_sp.loader.exec_module(BENCH)


def bench_cmd(name, env=None):
    c = LS.config(env or {}, "/x")
    if BENCH.SETS[name] is not None:
        c.update(BENCH.BASE)
        c.update(BENCH.SETS[name])
    return " ".join(LS.server_cmd(c, "/x/s"))


check("замер: «base» — старый запуск (--fit on, без кэша, MTP, -ub), «default» — то, что запускает бот",
      "--fit on --fit-target 2048" in bench_cmd("base") and all(x not in bench_cmd("base") for x in ("--moe-cache-mib", "--spec-type", "-ub ", "--load-mode"))
      and bench_cmd("default") == " ".join(LS.server_cmd(LS.config({}, "/x"), "/x/s")))
check("замер: выбранный набор c5-ub-mtp1-nommap даёт ту же команду, что бот по умолчанию (кроме порядка ключей)",
      sorted(bench_cmd("c5-ub-mtp1-nommap").split()) == sorted(bench_cmd("default").split()))
_rp = BENCH.rag_prompt()
check("замер: длинный запрос с выдержками (~3800 токенов, выдуманные сцены) и таблица без падений на пустых строках",
      len(_rp) == 2 and 9000 < len(_rp[0]["content"]) < 14000 and "Сцена 26." in _rp[0]["content"]
      and "ошибка: x" in BENCH.table([{"name": "a", "error": "x"}]) and "| b | 1 | 5 |" in BENCH.table([{"name": "b", "load_s": 1, "q": {"gen_tps": 5}}]))
import contextlib, io  # noqa: E401,E402
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    _rc = BENCH.main(["нет-такого"])
check("замер: неизвестный набор — понятный отказ, сервер бота не трогает", _rc == 2 and "нет таких наборов" in _buf.getvalue())

# .env: одна строка, копия
d = tempfile.mkdtemp()
env = os.path.join(d, ".env")
base = "TELEGRAM_TOKEN=123:ABC\r\n# LLM_ENGINE=llamacpp\r\nOLLAMA_MODEL=gemma4:12b\r\nSTT_ENGINE=gigaam\r\n".encode("utf-8")
open(env, "wb").write(base)
check("write_env: добавляет только LLM_ENGINE, остальное байт в байт", LS.write_env(env, "llamacpp") and open(env, "rb").read() == base + b"LLM_ENGINE=llamacpp\r\n")
baks = [f for f in os.listdir(d) if f.startswith(".env.bak-")]
check("write_env: копия .env.bak-<время> байт в байт", len(baks) == 1 and open(os.path.join(d, baks[0]), "rb").read() == base)
check("write_env: повтор — без изменений", not LS.write_env(env, "llamacpp"))
for f in os.listdir(d):
    if f.startswith(".env.bak"):
        os.remove(os.path.join(d, f))


# докачка с проверкой sha256 — с местного сервера с Range
BLOB = os.urandom(300_000)
class Files(H):
    def do_GET(self):
        rng = self.headers.get("Range")
        if rng:
            a = int(rng.split("=")[1].split("-")[0])
            data = BLOB[a:]
            self.send_response(206)
        else:
            data = BLOB
            self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
FP = free_port()
serve(Files, FP)
sha = hashlib.sha256(BLOB).hexdigest()
dst = os.path.join(d, "m", "f.bin")
os.makedirs(os.path.dirname(dst))
open(dst + ".part", "wb").write(BLOB[:100_000])  # оборвалось на трети
ok, msg = LS.download(f"http://127.0.0.1:{FP}/f", dst, len(BLOB), sha, urlopen_opener := __import__("urllib.request").request.build_opener(
    __import__("urllib.request").request.ProxyHandler({})))
check("докачка: продолжает .part, проверяет sha256, кладёт метку .ok", ok and open(dst, "rb").read() == BLOB and LS.is_done(dst, len(BLOB), sha), msg)
check("повторный запуск: уже скачан — не качает", LS.download("http://127.0.0.1:1/none", dst, len(BLOB), sha)[1] == "уже скачан")
ok, msg = LS.download(f"http://127.0.0.1:{FP}/f", os.path.join(d, "m", "g.bin"), len(BLOB), "0" * 64, urlopen_opener)
check("битый файл (sha256 не совпал) → ошибка, .part удалён", not ok and "битый" in msg and not os.path.exists(os.path.join(d, "m", "g.bin.part")))
need = LS.need_bytes(cfg, [(dst, len(BLOB), sha), (os.path.join(d, "m", "h.bin"), 1000, "x")])
check("место: готовые файлы не считаются", need == 1000)


# cmd_qwen4: фейковые скачивание, запуск и проверка
class P:
    returncode = None
    def poll(self):
        return None


def run_qwen4(dl_ok=True, ready_ok=(True,), chat_ok=True, free=10 ** 12):
    calls = {"start": [], "stop": 0, "dl": []}
    ready_seq = list(ready_ok)
    def dl(url, path, size, sha):
        calls["dl"].append(url)
        return (True, "скачан") if dl_ok else (False, "обрыв связи")
    def inst(cfg, name, assets, dl_):
        return os.path.join(d, name, "llama-server"), "готов"
    def start(cfg, exe):
        calls["start"].append(exe)
        return P()
    def ready(proc, port, sec):
        return (ready_seq.pop(0), "llama-server закрылся с кодом 1") if ready_seq else (True, "")
    def stop(port, proc=None):
        calls["stop"] += 1
    LS.install_variant = inst
    say_log.clear()
    rc = LS.cmd_qwen4(env, dl=dl, start=start, ready=ready, chat=lambda port: (chat_ok, "голубое" if chat_ok else "пустой ответ", 14.2),
                      stop=stop, free=lambda p: free)
    return rc, calls


LS.variants = lambda: [("cuda-13.5", LS.VARIANTS_WIN[0][1]), ("vulkan", LS.VARIANTS_WIN[1][1])]
_real_health = LS.health
LS.health = lambda port: False
open(env, "wb").write(base)
rc, c = run_qwen4(free=5 * LS.GB)
check("мало места → код 1, «НЕ ВЫШЛО», .env не тронут, ничего не качалось",
      rc == 1 and open(env, "rb").read() == base and any("НЕ ВЫШЛО" in l and "мало места" in l for l in say_log) and not c["dl"], say_log)
rc, c = run_qwen4(dl_ok=False)
check("обрыв скачивания модели → код 1, .env не тронут", rc == 1 and open(env, "rb").read() == base and any("НЕ ВЫШЛО" in l for l in say_log))
check("модель качается с закреплённой ревизии Hugging Face", c["dl"] and c["dl"][0] == f"https://huggingface.co/{LS.HF_REPO}/resolve/{LS.HF_REV}/{LS.MODEL_FILES[0][0]}", c["dl"])
rc, c = run_qwen4(ready_ok=(False, False))
check("сервер не поднялся ни на CUDA, ни на Vulkan → код 1, .env не тронут, оба пробовались",
      rc == 1 and open(env, "rb").read() == base and len(c["start"]) == 2 and c["stop"] >= 2)
rc, c = run_qwen4(chat_ok=False)
check("сервер поднялся, но не ответил на пробный вопрос → код 1, .env не тронут", rc == 1 and open(env, "rb").read() == base)
rc, c = run_qwen4(ready_ok=(False, True))
check("CUDA не завелась, Vulkan — да → код 0, запомнен вариант vulkan",
      rc == 0 and open(os.path.join(d, "llm", "engine.txt")).read() == "vulkan" and "vulkan" in c["start"][-1])
check("успех: в .env только LLM_ENGINE=llamacpp добавлен, копия рядом, сервер после проверки закрыт",
      open(env, "rb").read() == base + b"LLM_ENGINE=llamacpp\r\n" and any(f.startswith(".env.bak-") for f in os.listdir(d)) and c["stop"] >= 1)
check("успех: показана скорость пробного ответа", any("ток/с" in l for l in say_log))
rc, c = run_qwen4()
check("повтор: код 10 (уже включён), .env не меняется", rc == 10 and open(env, "rb").read() == base + b"LLM_ENGINE=llamacpp\r\n")
open(env, "ab").write(b"LLAMA_MODEL=" + os.path.join(d, "nofile.gguf").encode() + b"\r\n")
rc, c = run_qwen4()
check("свой LLAMA_MODEL без файла → код 1", rc == 1)
open(env, "wb").write(base + b"LLM_ENGINE=llamacpp\r\n")

stops = []
check("откат на Gemma: код 0, одна строка, llama-server закрыт",
      LS.cmd_gemma(env, stop=lambda port, proc=None: stops.append(port)) == 0 and open(env, "rb").read() == base + b"LLM_ENGINE=ollama\r\n" and stops == [8081])
check("откат повторно: код 10", LS.cmd_gemma(env, stop=lambda port, proc=None: None) == 10)
open(env, "wb").write(base)
check("строки LLM_ENGINE нет — это и так Gemma: код 10, .env не создаёт строку", LS.cmd_gemma(env, stop=lambda port, proc=None: None) == 10 and open(env, "rb").read() == base)
check("нет .env — код 1", LS.cmd_qwen4(os.path.join(d, "нет.env")) == 1 and LS.cmd_gemma(os.path.join(d, "нет.env")) == 1)
import subprocess  # noqa: E402
r = subprocess.run([sys.executable, os.path.join(ROOT, "llm_switch.py")], capture_output=True)
check("без команды — подсказка и код 1", r.returncode == 1 and "qwen4" in r.stdout.decode("utf-8"))
r = subprocess.run([sys.executable, os.path.join(ROOT, "llm_switch.py"), "gemma", "--env", env], capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
check("командная строка: gemma при Gemma → код 10", r.returncode == 10, r.stdout[-300:])
shutil.rmtree(d, ignore_errors=True)


# ---------- .bat и доставка на ноут ----------
def bat(n):
    return open(os.path.join(ROOT, n), "rb").read()


names = ["llm-qwen4.bat", "llm-gemma.bat", "llm-shortcuts.bat"]
for n in names:
    b_ = bat(n)
    t = b_.decode("utf-8")
    check(f"{n}: UTF-8 без BOM, CRLF, chcp 65001", not b_.startswith(b"\xef\xbb\xbf") and b_.count(b"\n") == b_.count(b"\r\n") and "chcp 65001" in t.splitlines()[1])
q, g = bat("llm-qwen4.bat").decode(), bat("llm-gemma.bat").decode()
check("llm-qwen4.bat зовёт llm_switch.py qwen4 и перезапускает только при коде 0",
      "llm_switch.py qwen4" in q and 'if "%RC%"=="0" goto ok' in q and "restart-stop-all-start-all.bat" in q.split(":ok")[1] and "restart-stop-all-start-all" not in q.split(":ok")[0])
check("llm-gemma.bat зовёт llm_switch.py gemma и перезапускает только при коде 0",
      "llm_switch.py gemma" in g and 'if "%RC%"=="0" goto ok' in g and "restart-stop-all-start-all.bat" in g.split(":ok")[1] and "restart-stop-all-start-all" not in g.split(":ok")[0])
check("UTF-8 в консоли: PYTHONUTF8 и PYTHONIOENCODING", all("PYTHONUTF8=1" in x and "PYTHONIOENCODING=utf-8" in x for x in (q, g)))
sc = bat("llm-shortcuts.bat").decode()
check("ярлыки: «Тиберий - мозг Qwen4» и «Тиберий - мозг Gemma»", all(x in sc for x in ("Тиберий - мозг Qwen4.lnk", "Тиберий - мозг Gemma.lnk", "llm-qwen4.bat", "llm-gemma.bat")))
stop_all = bat("stop-all.bat").decode()
check("stop-all.bat закрывает llama-server (он лежит в папке бота: *duck-bot* в командной строке)", "*duck-bot*" in stop_all)
m = re.search(r"^CODE_FILES = \((.*?)\)", src, re.S | re.M)
listed = re.findall(r'"([^"]+)"', m.group(1)) if m else []
files = ["llm_switch.py", "stt_switch.py"] + names + ["restart-stop-all-start-all.bat"]
check("CODE_FILES: переключатель мозга и .bat доезжают кнопкой обновления", all(n in listed for n in files), listed)
check("все эти файлы в репозитории и меньше 5 МБ", all(os.path.exists(os.path.join(ROOT, n)) and os.path.getsize(os.path.join(ROOT, n)) < 5 * 1024 * 1024 for n in files))
gi = open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read()
check(".gitignore: папка llm и *.gguf не попадут в гит", "llm/" in gi and "*.gguf" in gi)

# регрессия CRLF: в llm_switch нет разбора версии PyTorch (это было в stt_switch),
# но разбор netstat и ответ /health тоже не должны ломаться из-за \r\n на Windows.
net = "  Proto  Local Address          Foreign Address        State           PID\r\n  TCP    127.0.0.1:8081         0.0.0.0:0              LISTENING       4242\r\n  TCP    127.0.0.1:11434        0.0.0.0:0              LISTENING       7\r\n"
check("netstat с CRLF: PID процесса на порту 8081", LS.listening_pids(net, 8081) == ["4242"])
check("netstat с CRLF: чужой порт не берём", LS.listening_pids(net, 9999) == [])
check("netstat с LF (Linux) тоже работает", LS.listening_pids(net.replace("\r\n", "\n"), 8081) == ["4242"])
LS.health = _real_health
_old_get = LS._get
LS._get = lambda url, timeout=5: (200, b'{"status":"ok"}\r\n')
check("health: тело с CRLF — «ok» находится", LS.health(1) is True)
LS._get = lambda url, timeout=5: (200, b'{"status":"loading"}\r\n')
check("health: без «ok» в теле с CRLF — не готов", LS.health(1) is False)
LS._get = _old_get
check("clean_out из stt_switch доступен переключателю мозга", LS.clean_out(b"ok\r\n") == "ok\n")

# 10. «Подумать глубже» и переписка ИИ на Qwen4 (DEEP_MODEL — 27B из Ollama — больше не нужна)
import subprocess  # noqa: E402
DEEP27 = "hf.co/ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF:IQ3_XXS"
B.LLM_ENGINE = "llamacpp"; B.DEEP_ON_QWEN4 = True; B.STATE["game"] = False
LL["health"] = 200; LL["mode"] = "ok"; LL["script"] = []
B._tags.update(t=time.time() + 3600, names=["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"])
check("глубокий режим: llamacpp, сервер отвечает, 27B нет в Ollama → Qwen4", B.deep_qwen4() is True and B.deep_ollama() is None and B.deep_name() == "Qwen4 35B")
B._tags["names"] = B._tags["names"] + [DEEP27]
check("глубокий режим: 27B ещё стоит, но движок llamacpp → всё равно Qwen4, а 27B видна для «переснять»", B.deep_qwen4() is True and B.deep_ollama() == DEEP27)
B.LLM_ENGINE = "ollama"
check("LLM_ENGINE=ollama → глубокий режим как раньше, на 27B", B.deep_qwen4() is False and B.deep_ollama() == DEEP27 and B.deep_name() == "Qwen3.8 27B")
B.LLM_ENGINE = "llamacpp"; B.DEEP_ON_QWEN4 = False
check("DEEP_ON_QWEN4=0 → глубокий режим на 27B, как раньше", B.deep_qwen4() is False)
B.DEEP_ON_QWEN4 = True; B.STATE["game"] = True
check("игра запущена → Qwen4 для глубокого режима не обещаем", B.deep_qwen4() is False)
B.STATE["game"] = False
B._tags["names"] = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"]
LL["health"] = 503
_real_find = LS.find_server
LS.find_server = lambda cfg: None
check("llama.cpp не установлен и не отвечает → Qwen4 для глубокого режима нет", B.deep_qwen4() is False)
LS.find_server = _real_find
LL["health"] = 200

def _env_deep(val):
    d = tempfile.mkdtemp()
    shutil.copy(os.path.join(ROOT, "bot.py"), d)
    open(os.path.join(d, ".env"), "w").write("TELEGRAM_TOKEN=123:TEST\n" + (f"DEEP_MODEL={val}\n" if val is not None else ""))
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import os; os.chdir(sys.argv[1]); import bot; print(repr(bot.DEEP_MODEL))", d],
                       capture_output=True, text=True, timeout=120)
    return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-300:]


check("DEEP_MODEL= в .env (пусто) → Ollama-модели для глубокого режима нет", _env_deep("") == "''", _env_deep(""))
check("DEEP_MODEL=none / - → то же", _env_deep("none") == "''" and _env_deep("-") == "''")
check("DEEP_MODEL не задана → прежняя 27B по умолчанию (у других всё как было)", _env_deep(None) == repr(DEEP27), _env_deep(None))

# кнопка и ответ глубокого режима
SENT = EDITS = []  # один список по порядку: последнее сообщение — итог
B.tg = lambda m, **k: SENT.append(k.get("text")) or {"result": {"message_id": 7}}
B.edit = lambda chat, mid, t, kb=None: SENT.append(t)
B.send = lambda chat, t, *a, **k: SENT.append(t)
B.conv_add = lambda *a, **k: None
B.perms_of = lambda uid: {"chat": True}
B.kb_scope = lambda uid, p: []
B.is_admin = lambda uid: True
CH = B.chat_of(555)
CH["history"] = [{"role": "user", "content": "вопрос"}]
CH["deep"] = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "вопрос"}], "search": False}
STOP2 = []
B.llama_stop = lambda why="": STOP2.append(why)
OFREE = []
B.free_llm = lambda: OFREE.append(1)
LL["bodies"].clear(); OL["bodies"].clear(); LL["script"] = [{"role": "assistant", "content": "глубокий ответ", "reasoning_content": "подумаю"}]
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
fin = SENT[-1] if SENT else ""
check("«Подумать глубже» на Qwen4: ответил llama-server, Ollama и 27B не тронуты", len(LL["bodies"]) == 1 and not OL["bodies"], (LL["bodies"], OL["bodies"]))
check("глубокий режим: размышление включено, предел ответа 6000", LL["bodies"][0].get("chat_template_kwargs") == {"enable_thinking": True} and LL["bodies"][0].get("max_tokens") == 6000, LL["bodies"][:1])
check("глубокий режим: llama-server не выключается (free_llm/llama_stop не вызывались)", not OFREE and not STOP2, (OFREE, STOP2))
check("подпись под ответом — Qwen4 35B, а не 27B", "глубокий ответ" in fin and "— Qwen4 35B · ⏱" in fin and "27B" not in fin, fin)
check("в истории разговора — ответ глубокого режима", CH["history"][-1]["content"] == "(подумал глубже) глубокий ответ")
DEEP_THINK0 = B.DEEP_THINK
B.DEEP_THINK = False
LL["bodies"].clear(); EDITS.clear(); SENT.clear()
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
check("DEEP_THINK=0 → без размышления", LL["bodies"] and LL["bodies"][0].get("chat_template_kwargs") == {"enable_thinking": False}, LL["bodies"][:1])
B.DEEP_THINK = DEEP_THINK0
# Qwen4 упал посреди ответа — Gemma ответила, подпись не врёт
LL["mode"] = "error"; EDITS.clear(); SENT.clear(); OL["bodies"].clear()
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
fin = SENT[-1]
check("Qwen4 не ответил → отвечает Gemma, подпись честная", OL["bodies"] and "Qwen4 не ответил" in fin and "— Qwen4 35B" not in fin, fin)
LL["mode"] = "ok"
# кнопка под ответом: на Qwen4 есть и без 27B
check("кнопка «Подумать глубже» показывается при Qwen4 даже без 27B", B.deep_qwen4() and B.deep_ollama() is None)
# 09.12: на Qwen4 «Обдумать ответ» — тот же Qwen4 с размышлением. Ответ уже был с размышлением — кнопка лишняя
check("«Обдумать ответ»: ответ с размышлением на Qwen4 — кнопки нет", B.deep_button(True, False) is False)
check("«Обдумать ответ»: ответ без размышления (документы, голос) — кнопка есть", B.deep_button(False, False) is True)
check("«Обдумать ответ»: Qwen4 не ответил, ответила Gemma — кнопка есть", B.deep_button(True, True) is True)
check("кнопка называется «🤔 Обдумать ответ»", B.DEEP_BTN == "🤔 Обдумать ответ")
# нет ни Qwen4, ни 27B → кнопки нет, нажатие не падает
B.LLM_ENGINE = "ollama"; SENT.clear(); EDITS.clear(); LL["bodies"].clear()
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
check("ни Qwen4, ни 27B → «нет подходящей модели», ничего не запускается", SENT and "нет подходящей модели" in SENT[-1] and not LL["bodies"], SENT)
B.LLM_ENGINE = "llamacpp"

# движок Ollama и 27B установлена → всё как раньше: ответ 27B, подпись 27B
B.LLM_ENGINE = "ollama"; B._tags["names"] = B._tags["names"] + [DEEP27]
OL["bodies"].clear(); LL["bodies"].clear(); SENT.clear()
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
check("LLM_ENGINE=ollama + 27B: глубокий режим как раньше — ответ 27B, подпись «Qwen3.8 27B»",
      OL["bodies"] and OL["bodies"][0]["model"] == DEEP27 and not LL["bodies"] and "— Qwen3.8 27B · ⏱" in SENT[-1] and OFREE, (OL["bodies"][:1], SENT[-1:]))
B.LLM_ENGINE = "llamacpp"; B._tags["names"] = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"]

# ответ глубокого режима при 27B в Ollama и llamacpp тоже идёт на Qwen4, а модель 27B не просыпается
B._tags["names"] = B._tags["names"] + [DEEP27]
OL["bodies"].clear(); LL["bodies"].clear(); EDITS.clear(); SENT.clear(); LL["script"] = [{"role": "assistant", "content": "ещё ответ"}]
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
check("27B ещё установлена, но движок llamacpp: глубокий режим всё равно на Qwen4", len(LL["bodies"]) == 1 and not OL["bodies"])
B._tags["names"] = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"]

# самопочинка и прогрев не тянут 27B: список нужных моделей — только основная и поиск по базе
src_bot = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
check("самопроверка требует только MODELS[:1] и EMBED_MODEL (не DEEP_MODEL)", "need = [m for m in MODELS[:1] + [EMBED_MODEL]" in src_bot
      and "model_restore(need)" in src_bot and "DEEP_MODEL" not in src_bot[src_bot.index("need = [m for m in MODELS[:1]"):src_bot.index("model_restore(need)")])
check("27B никогда не качается из кода (нет pull/импорта по DEEP_MODEL)", not re.search(r"(pull|restore|import)[^\n]*DEEP_MODEL", src_bot))

# переписка ИИ: при llamacpp один Qwen4, без «сдвоенного мозга» с 27B
B._tags["names"] = B._tags["names"] + [DEEP27]
check("переписка ИИ: llamacpp → сдвоенный мозг выключен (отвечает Qwen4), подпись «Qwen4 35B»", B.issue_dual() is False and B.brain_label() == "Qwen4 35B")
B.LLM_ENGINE = "ollama"
check("переписка ИИ: движок Ollama и 27B стоит → сдвоенный мозг как раньше", B.issue_dual() is True and B.brain_label() == "Gemma 4 12B", B.brain_label())
B._tags["names"] = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"]
check("переписка ИИ: 27B нет → без сдвоенного мозга", B.issue_dual() is False)
B.LLM_ENGINE = "llamacpp"

# 11. кто я: подсказка называет модель, которая отвечает на самом деле (раньше всегда «gemma4:12b … через Ollama»)
B.LLM_ENGINE = "llamacpp"; B.STATE["game"] = False; LL["health"] = 200; LL["mode"] = "ok"
check("self_model: llamacpp и сервер жив → Qwen4 через llama.cpp", B.self_model() == ("Qwen4-35B-A3B", "llama.cpp"), B.self_model())
check("self_model: с картинкой отвечает Gemma (Qwen4 без зрения)", B.self_model(images=True) == ("gemma4:12b", "Ollama"))
check("self_model: голосовая модель → она сама, через Ollama", B.self_model(B.talk_model()) == ("qwen3.5:9b", "Ollama"), B.self_model(B.talk_model()))
LL["health"] = 503
check("self_model: llama-server не отвечает → Gemma, как и ответит", B.self_model() == ("gemma4:12b", "Ollama"))
LL["health"] = 200
B.LLM_ENGINE = "ollama"
check("self_model: движок Ollama → всё как раньше", B.self_model() == ("gemma4:12b", "Ollama"))
B.LLM_ENGINE = "llamacpp"
ru0 = "небольшая языковая модель gemma4:12b, запущенная локально через Ollama на его ноутбуке." + B.ident_note("gemma4:12b")
check("swap_identity: имя, движок и строка «Сейчас ты» меняются, остальное цело",
      B.swap_identity(ru0, ("gemma4:12b", "Ollama"), ("Qwen4-35B-A3B", "llama.cpp")) == "небольшая языковая модель Qwen4-35B-A3B, запущенная локально через llama.cpp на его ноутбуке.", B.swap_identity(ru0, ("gemma4:12b", "Ollama"), ("Qwen4-35B-A3B", "llama.cpp")))
en0 = "a small language model, gemma4:12b, running locally through Ollama on his laptop." + B.ident_note("gemma4:12b", True)
check("swap_identity: английская подсказка тоже", B.swap_identity(en0, ("gemma4:12b", "Ollama"), ("Q", "llama.cpp"))
      == "a small language model, Q, running locally through llama.cpp on his laptop.", B.swap_identity(en0, ("gemma4:12b", "Ollama"), ("Q", "llama.cpp")))

B.perms_of = lambda uid: {"chat": True, "search": False, "kb": False, "draw": False}
B.is_admin = lambda uid: True
B.STATE["search"] = False
def ask(text="Ты квен?", chat_id=556):
    LL["bodies"].clear(); OL["bodies"].clear(); SENT.clear(); LL["script"] = [{"role": "assistant", "content": "да"}]
    B.handle({"message_id": 9, "chat": {"id": chat_id}, "from": {"id": 1, "first_name": "Т"}, "text": text})
    b = (LL["bodies"] or OL["bodies"] or [{}])[0]
    return b, (b.get("messages") or [{}])[0].get("content", "")
b, sysm = ask()
check("обычный чат на Qwen4: в подсказке Qwen4-35B-A3B через llama.cpp, а не Gemma через Ollama",
      LL["bodies"] and "Qwen4-35B-A3B, запущенная локально через llama.cpp" in sysm and "gemma4:12b" not in sysm and "через Ollama" not in sysm and "Сейчас ты — Qwen4-35B-A3B." in sysm, sysm[:400])
CH2 = B.chat_of(556)
check("в запомненном вопросе для «глубже» хранится, кто отвечал", CH2.get("deep", {}).get("ident") == ("Qwen4-35B-A3B", "llama.cpp"), CH2.get("deep", {}).get("ident"))
# глубокий режим на Qwen4 после обычного ответа Gemma (llama-server лежал): подсказка пересобирается
LL["health"] = 503
b, sysm = ask("Привет", 557)
check("llama-server лежит → Gemma отвечает и называет себя Gemma через Ollama", OL["bodies"] and "gemma4:12b, запущенная локально через Ollama" in OL["bodies"][0]["messages"][0]["content"] and "Сейчас ты —" not in OL["bodies"][0]["messages"][0]["content"])
LL["health"] = 200
LL["bodies"].clear(); SENT.clear(); LL["script"] = [{"role": "assistant", "content": "ответ"}]
B.handle_button({"id": "1", "data": "deep", "from": {"id": 1}, "message": {"chat": {"id": 557}, "message_id": 3}})
dsys = LL["bodies"][0]["messages"][0]["content"] if LL["bodies"] else ""
check("«Подумать глубже» называет Qwen4, хотя первый ответ был от Gemma", "Qwen4-35B-A3B, запущенная локально через llama.cpp" in dsys and "gemma4:12b" not in dsys and "Сейчас ты — Qwen4-35B-A3B." in dsys, dsys[:300])
# Ollama-движок: подсказка байт в байт как раньше
B.LLM_ENGINE = "ollama"
b, sysm = ask("Привет", 558)
check("LLM_ENGINE=ollama: подсказка как раньше (gemma4:12b … через Ollama), без «Сейчас ты —»",
      OL["bodies"] and "gemma4:12b, запущенная локально через Ollama" in sysm and "Сейчас ты —" not in sysm, sysm[:300])
B.LLM_ENGINE = "llamacpp"

# 12. голос и картинки — в Qwen4 (LLAMA_MMPROJ), запасной путь — Ollama
d_ = tempfile.mkdtemp(); mm_ = os.path.join(d_, "mmproj-BF16.gguf"); open(mm_, "wb").write(b"x")
c_ = LS.config({"LLAMA_MMPROJ": mm_}, "/x")
s_ = " ".join(LS.server_cmd(c_, "/x/s"))
check("llm_switch: LLAMA_MMPROJ и файл на месте → --mmproj <путь>, без --no-mmproj", "--mmproj" in s_.split() and s_.split()[s_.split().index("--mmproj") + 1] == mm_ and "--no-mmproj" not in s_.split() and LS.mmproj_path(c_) == mm_, s_)
c_ = LS.config({"LLAMA_MMPROJ": os.path.join(d_, "нет.gguf")}, "/x")
check("llm_switch: зрение по умолчанию считает процессор (--no-mmproj-offload), LLAMA_MMPROJ_OFFLOAD=1 — на видеокарте",
      "--no-mmproj-offload" in s_ and "--no-mmproj-offload" not in " ".join(LS.server_cmd(LS.config({"LLAMA_MMPROJ": mm_, "LLAMA_MMPROJ_OFFLOAD": "1"}, "/x"), "/x/s"))
      and "--no-mmproj-offload" not in " ".join(LS.server_cmd(LS.config({}, "/x"), "/x/s")), s_)
check("llm_switch: файла нет → --no-mmproj (сервер поднимется без зрения)", "--no-mmproj" in " ".join(LS.server_cmd(c_, "/x/s")) and LS.mmproj_path(c_) is None)
check("llm_switch: LLAMA_MMPROJ не задан → --no-mmproj, как было", "--no-mmproj" in " ".join(LS.server_cmd(LS.config({}, "/x"), "/x/s")) and LS.config({}, "/x")["mmproj"] == "")
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
om = B.llama_messages([{"role": "system", "content": "s"}, {"role": "user", "content": "что тут?", "images": [PNG, "/9j/4AAQ"]}])
parts = om[1]["content"]
check("картинки Ollama (images, base64) → OpenAI image_url с типом по началу данных",
      isinstance(parts, list) and parts[0] == {"type": "text", "text": "что тут?"} and parts[1]["image_url"]["url"].startswith("data:image/png;base64,iVBOR")
      and parts[2]["image_url"]["url"].startswith("data:image/jpeg;base64,/9j/"), parts)
check("сообщение без картинок — содержимое строкой, как раньше", B.llama_messages([{"role": "user", "content": "x"}])[0]["content"] == "x")

B.LLM_ENGINE = "llamacpp"; B.STATE["game"] = False; LL["health"] = 200; LL["mode"] = "ok"; LL["vision"] = True
B.ENV.pop("LLAMA_MMPROJ", None); B.VISION["at"] = 0
check("vision_on: LLAMA_MMPROJ не задан → False (картинки смотрит Gemma)", B.vision_on() is False)
B.ENV["LLAMA_MMPROJ"] = mm_; B.VISION["at"] = 0
check("vision_on: сервер сам говорит, что зрение есть (/props) → True", B.vision_on() is True)
LL["vision"] = False; B.VISION["at"] = 0
check("vision_on: сервер запущен без mmproj → False, даже если LLAMA_MMPROJ в .env", B.vision_on() is False)
LL["vision"] = True; B.VISION["at"] = 0
IMG_MSG = [{"role": "user", "content": "что на фото?", "images": [PNG]}]
LL["bodies"].clear(); OL["bodies"].clear()
r = B.ollama_chat(IMG_MSG)
check("картинка при включённом зрении → llama-server (image_url), Ollama не трогается",
      bool(r.get("content")) and not OL["bodies"] and isinstance(LL["bodies"][0]["messages"][-1]["content"], list), (LL["bodies"][:1], OL["bodies"][:1]))
check("self_model: с картинкой и зрением → Qwen4 через llama.cpp", B.self_model(images=True) == ("Qwen4-35B-A3B", "llama.cpp"))
B.ENV.pop("LLAMA_MMPROJ"); B.VISION["at"] = 0
LL["bodies"].clear(); OL["bodies"].clear()
r = B.ollama_chat(IMG_MSG)
check("без LLAMA_MMPROJ картинка → Gemma, как раньше", r.get("content") == "ответ gemma" and not LL["bodies"] and B.self_model(images=True) == ("gemma4:12b", "Ollama"))
B.ENV["LLAMA_MMPROJ"] = mm_; B.VISION["at"] = 0
LL["health"] = 503
LL["bodies"].clear(); OL["bodies"].clear()
r = B.ollama_chat(IMG_MSG)
check("зрение включено, но llama-server лёг → картинку смотрит Gemma (запасной путь)", r.get("content") == "ответ gemma" and not LL["bodies"] and B.vision_on() is False)
LL["health"] = 200; B.VISION["at"] = 0

# живое сообщение через handle(): голос, картинка, текст
B.perms_of = lambda uid: {"chat": True, "search": False, "kb": False, "draw": False}
B.is_admin = lambda uid: True
B.STATE["search"] = False
B.tg_file = lambda fid: b"\x89PNG\r\n\x1a\n"
def say(msg_extra, chat_id, text="Привет, как дела?"):
    LL["bodies"].clear(); OL["bodies"].clear(); SENT.clear(); LL["script"] = [{"role": "assistant", "content": "ответ qwen4"}]
    m = {"message_id": 9, "chat": {"id": chat_id}, "from": {"id": 1, "first_name": "Т"}}
    m.update(msg_extra if "text" in msg_extra or "photo" in msg_extra else {"text": text, **msg_extra})
    t = time.time(); B.handle(m)
    b = (LL["bodies"] or OL["bodies"] or [{}])[0]
    sysm = ""
    msgs_ = b.get("messages") or []
    if msgs_ and msgs_[0].get("role") == "system":
        sysm = msgs_[0].get("content") or ""
    return b, sysm, time.time() - t
b, sysm, dt = say({"_talk": True}, 601)
check("голос (живой разговор): отвечает Qwen4 в llama-server, без размышления, ответ короткий (до 400 токенов), Ollama не трогается",
      LL["bodies"] and not OL["bodies"] and b.get("max_tokens") == 400 and b.get("chat_template_kwargs") == {"enable_thinking": False}, (LL["bodies"][:1], OL["bodies"][:1]))
check("голос: подсказка называет Qwen4-35B-A3B через llama.cpp, а не qwen3.5:9b", "Qwen4-35B-A3B, запущенная локально через llama.cpp" in sysm and "qwen3.5:9b" not in sysm, sysm[:300])
LL["health"] = 503
b, sysm, dt = say({"_talk": True}, 602)
check("голос, llama-server лёг → отвечает TALK_MODEL (qwen3.5:9b) через Ollama, подсказка называет её",
      OL["bodies"] and not LL["bodies"] and OL["bodies"][0]["model"] == "qwen3.5:9b" and "qwen3.5:9b, запущенная локально через Ollama" in sysm, (OL["bodies"][:1], sysm[:200]))
LL["health"] = 200
B.ENV["TALK_ON_QWEN4"] = "0"
b, sysm, dt = say({"_talk": True}, 603)
check("TALK_ON_QWEN4=0 → голос всегда на TALK_MODEL, как раньше", OL["bodies"] and not LL["bodies"] and OL["bodies"][0]["model"] == "qwen3.5:9b")
B.ENV.pop("TALK_ON_QWEN4")
b, sysm, dt = say({}, 604, "Объясни в двух словах, что такое синопсис")
check("обычный текстовый вопрос → Qwen4, как и был", LL["bodies"] and not OL["bodies"] and "Qwen4-35B-A3B" in sysm)
B.VISION["at"] = 0; LL["vision"] = True
b, sysm, dt = say({"photo": [{"file_id": "f1"}], "caption": "Что написано на этом скриншоте?"}, 605)
last = (b.get("messages") or [{}])[-1].get("content")
check("фото с вопросом при включённом зрении → Qwen4 (image_url в запросе), подсказка называет Qwen4",
      LL["bodies"] and not OL["bodies"] and isinstance(last, list) and any(x.get("type") == "image_url" for x in last) and "Qwen4-35B-A3B" in sysm, (LL["bodies"][:1], OL["bodies"][:1]))
B.ENV.pop("LLAMA_MMPROJ"); B.VISION["at"] = 0
b, sysm, dt = say({"photo": [{"file_id": "f1"}], "caption": "Что написано на этом скриншоте?"}, 606)
check("то же фото без LLAMA_MMPROJ → Gemma через Ollama, подсказка называет Gemma", OL["bodies"] and not LL["bodies"] and OL["bodies"][0]["model"] == "gemma4:12b" and "gemma4:12b, запущенная локально через Ollama" in sysm, (OL["bodies"][:1], sysm[:200]))
B.ENV["LLAMA_MMPROJ"] = mm_
# голос не гасит llama-server и не грузит 9B рядом
src_t = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
check("talk_warm не грузит модель разговора, пока голос идёт через Qwen4", "if not voice_qwen4():  # голос на Qwen4" in src_t)

# 13. Gemma/9B после запасного ответа не остаются в видеокарте рядом с Qwen4 (зрение: свободно ~0,4 ГБ — llama-server падал с CUDA out of memory)
OL["loaded"] = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"]; OL["unloaded"] = []
gone = B.ollama_free_llms()
check("ollama_free_llms: выгружает Gemma и 9B, эмбеддинги не трогает", sorted(gone) == ["gemma4:12b", "qwen3.5:9b"] and sorted(OL["unloaded"]) == ["gemma4:12b", "qwen3.5:9b"], (gone, OL["unloaded"]))
OL["loaded"] = []; OL["unloaded"] = []
check("ollama_free_llms: в Ollama пусто → ничего не выгружает", B.ollama_free_llms() == [] and not OL["unloaded"])
ls_src = src_t[src_t.index("def llama_start"):src_t.index("def llama_kick")]
check("llama_start выгружает модели Ollama и до запуска сервера, и после готовности",
      ls_src.index("ollama_free_llms()") < ls_src.index("LS.start_server") < ls_src.rindex("ollama_free_llms()"))

# 14. разметка сценариев и комната ИИ на Qwen4 (GB-35): первое чтение — Qwen4, второе — Gemma, сверка программная, откат на Ollama
B.LLM_ENGINE = "llamacpp"; B.STATE["game"] = False; B.STATE["model"] = None; B.BD_ON_QWEN4 = True
B.LLAMA["fail"] = 0.0; B.ENV.pop("BD_MODEL", None); B.ENV.pop("BD_MODEL2", None)
B._tags.update(t=time.time() + 3600, names=["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"])
LL["health"] = 200; LL["mode"] = "ok"; LL["script"] = []
check("разметка: сервер жив → первое чтение Qwen4, второе — Gemma 4 12B",
      B.bd_model() == B.QWEN4_ID and B.bd_model2() == "gemma4:12b", (B.bd_model(), B.bd_model2()))
B.ENV["BD_MODEL2"] = "qwen3.5:9b"
check("разметка: BD_MODEL2 из .env главнее Gemma", B.bd_model2() == "qwen3.5:9b")
B.ENV.pop("BD_MODEL2")
B.BD_ON_QWEN4 = False
check("разметка: BD_ON_QWEN4=0 → как раньше на Ollama (одна модель — второго чтения нет)", B.bd_model() == "gemma4:12b" and B.bd_model2() is None)
B.BD_ON_QWEN4 = True; B.STATE["game"] = True
check("разметка: игра запущена → Ollama", B.bd_model() == "gemma4:12b")
B.STATE["game"] = False; B.LLM_ENGINE = "ollama"
check("разметка: движок Ollama → как раньше", B.bd_model() == "gemma4:12b")
B.LLM_ENGINE = "llamacpp"
B._tags["names"] = B._tags["names"] + [DEEP27]; B.ENV["BD_MODEL"] = DEEP27
LL["health"] = 503
LS.find_server = lambda cfg: None
check("разметка: llama-server не отвечает и не установлен → откат на прежний выбор Ollama (BD_MODEL), второе чтение — Gemma",
      B.bd_model() == DEEP27 and B.bd_model2() == "gemma4:12b", (B.bd_model(), B.bd_model2()))
LS.find_server = _real_find
_dq = B.deep_qwen4; B.deep_qwen4 = lambda: True  # сервер не отвечает, но поднимается по требованию
check("разметка: llama-server лёг, но ставится и не падал только что → всё равно Qwen4 (поднимется сам)", B.bd_model() == B.QWEN4_ID)
B.LLAMA["fail"] = time.time()
check("разметка: llama-server не поднялся 2 минуты назад → откат на Ollama", B.bd_model() == DEEP27)
B.LLAMA["fail"] = 0.0
B.deep_qwen4 = _dq
B.ENV.pop("BD_MODEL", None); LL["health"] = 200
B._tags["names"] = ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"]

GOOD = json.dumps({"person": [{"item": "Аня", "quote": "Аня вошла"}]}, ensure_ascii=False)
def _bd(model=B.QWEN4_ID):
    LL["bodies"].clear(); OL["bodies"].clear()
    return B.bd_tag_scene("Аня вошла в кухню.", model)
# 14.1 нормальный ответ: без размышления, по JSON-схеме, Ollama не трогаем
LL["script"] = [{"role": "assistant", "content": GOOD}]
r = _bd()
b0 = LL["bodies"][0] if LL["bodies"] else {}
check("разметка Qwen4: ответ разобран, Ollama не задействована", not OL["bodies"] and len(LL["bodies"]) == 1)
check("разметка Qwen4: размышление выключено (enable_thinking=false, reasoning_effort=none) и ответ по JSON-схеме",
      b0.get("chat_template_kwargs") == {"enable_thinking": False} and b0.get("reasoning_effort") == "none"
      and (b0.get("response_format") or {}).get("type") == "json_schema" and b0.get("temperature") == 0.1, b0.keys())
# 14.2 пустой content, JSON лежит в reasoning_content → берём оттуда
LL["bodies"].clear()
LL["script"] = [{"role": "assistant", "content": "", "reasoning_content": "Сначала думаю… итог: " + GOOD + " вот так"}]
raw = B.bd_ask([{"role": "user", "content": "x"}], B.QWEN4_ID)
check("разметка Qwen4: пустой content, ответ в reasoning_content → JSON достаётся оттуда, второй попытки нет",
      json.loads(raw)["person"][0]["item"] == "Аня" and len(LL["bodies"]) == 1, raw)
# 14.3 пустой content и пустое размышление (съеден max_tokens) → вторая попытка с окном вдвое больше
LL["bodies"].clear(); OL["bodies"].clear()
LL["script"] = [{"role": "assistant", "content": ""}, {"role": "assistant", "content": GOOD}]
raw = B.bd_ask([{"role": "user", "content": "x"}], B.QWEN4_ID)
check("разметка Qwen4: пустой ответ → вторая попытка с max_tokens 1800, результат получен",
      len(LL["bodies"]) == 2 and LL["bodies"][0]["max_tokens"] == 900 and LL["bodies"][1]["max_tokens"] == 1800 and "Аня" in raw, [x.get("max_tokens") for x in LL["bodies"]])
# 14.4 пусто и после второй → «{}» (чтение пустое, а не падение)
LL["bodies"].clear()
LL["script"] = [{"role": "assistant", "content": ""}, {"role": "assistant", "content": "   "}]
check("разметка Qwen4: пусто и со второй попытки → «{}», сцена не падает", B.bd_ask([{"role": "user", "content": "x"}], B.QWEN4_ID) == "{}" and B.bd_tag_scene("Т", B.QWEN4_ID) == [])
# 14.5 llama-server отвечает ошибкой → читает Ollama-модель (откат)
LL["mode"] = "error"; LL["script"] = []
LOG.clear()
r = _bd()
check("разметка Qwen4: llama-server упал посреди сцены → сцену читает модель Ollama, в журнале причина",
      OL["bodies"] and OL["bodies"][0]["model"] == "gemma4:12b" and any("Qwen4 не ответил" in x for x in LOG), (OL["bodies"][:1], LOG[-2:]))
LL["mode"] = "ok"
# 14.6 сервер не поднимается (health 503, запуск не вышел) → Ollama
LL["health"] = 503; OL["bodies"].clear(); LOG.clear()
_ls = B.llama_start; B.llama_start = lambda wait=600: False
B.bd_ask([{"role": "user", "content": "x"}], B.QWEN4_ID)
check("разметка Qwen4: llama-server не поднялся → читает Ollama", OL["bodies"] and "не поднялся" in " ".join(LOG), LOG[-2:])
B.llama_start = _ls; LL["health"] = 200
# 14.7 Ollama-модель читает по-старому: Ollama и JSON-формат, llama не трогаем
LL["bodies"].clear(); OL["bodies"].clear()
B.bd_tag_scene("Аня вошла.", "gemma4:12b")
check("разметка: Gemma (вторая) читает через Ollama, llama-server не трогает", len(OL["bodies"]) == 1 and not LL["bodies"] and OL["bodies"][0]["model"] == "gemma4:12b")
# 14.8 выгрузка «модели» Qwen4 — не запрос в Ollama
OL["unloaded"] = []
B.bd_unload(B.QWEN4_ID); B.bd_unload("gemma4:12b")
check("bd_unload: Qwen4 из Ollama не выгружаем, Gemma — выгружаем", OL.get("unloaded") == ["gemma4:12b"], OL.get("unloaded"))
# 14.9 цикл разметки: смена модели не закрывает llama-server (это основной мозг), а Ollama-модель — закрывает
src_bd = src_t[src_t.index("def bd_loop"):]
run_src = src_bd[src_bd.index("def run("):src_bd.index("BD_EVENT.wait(600)")]
check("bd_loop.run: для Qwen4 только ollama_free_llms (llama-server жив), для Ollama-моделей — free_llm",
      "if model == QWEN4_ID:\n                    ollama_free_llms()" in run_src and "else:\n                    free_llm()" in run_src, run_src[:400])

# 14.10 комната ИИ: Qwen4 — пустой content → один повтор с окном вдвое больше; пусто и после → молчит
LL["bodies"].clear(); OL["bodies"].clear()
LL["script"] = [{"role": "assistant", "content": ""}, {"role": "assistant", "content": "<think>х</think>Привет, Клод"}]
a = B.issue_ask([{"role": "user", "content": "x"}], keep_alive="10m", temperature=0.6, num_predict=500)
check("комната ИИ: пустой ответ Qwen4 → повтор с num_predict 1000, ответ без <think>, на Ollama не ушло",
      a == "Привет, Клод" and [x["max_tokens"] for x in LL["bodies"]] == [500, 1000] and not OL["bodies"], (a, [x.get("max_tokens") for x in LL["bodies"]]))
check("комната ИИ: размышление выключено (think=False по умолчанию)", LL["bodies"][0].get("chat_template_kwargs") == {"enable_thinking": False})
LL["script"] = [{"role": "assistant", "content": "", "reasoning_content": "думаю, думаю"}, {"role": "assistant", "content": ""}]
check("комната ИИ: пусто дважды (даже с размышлением) → '' (комната промолчит, размышление не публикуем)",
      B.issue_ask([{"role": "user", "content": "x"}], keep_alive="10m", temperature=0.6, num_predict=500) == "")
B.LLM_ENGINE = "ollama"; LL["bodies"].clear(); OL["bodies"].clear()
check("комната ИИ: движок Ollama → один вызов Gemma, как раньше",
      B.issue_ask([{"role": "user", "content": "x"}], keep_alive="10m", temperature=0.6, num_predict=500) == "ответ gemma" and len(OL["bodies"]) == 1 and not LL["bodies"])
B.LLM_ENGINE = "llamacpp"
check("комната ИИ: issue_chat_once отвечает через issue_ask, а прямой ollama_chat с DEEP_MODEL остаётся только в сдвоенном мозге",
      "ans = issue_ask(msgs" in src_t and src_t.count("ollama_chat(msgs, keep_alive=0, think=False, temperature=0.7, num_predict=700, model=DEEP_MODEL") == 1)

# 14.11 настройки: кто отвечает и на каком движке. Второй модели ещё нет — без «обычная / без цензуры»
def _btxt(kb):
    return [b["text"] for row in kb["inline_keyboard"] for b in row]


def _cbs(kb):
    return [b.get("callback_data") for row in kb["inline_keyboard"] for b in row]


B.STATE["model"] = None; LL["health"] = 200
txt, kb = B.settings_view()
kbs = json.dumps(kb, ensure_ascii=False)
check("настройки: Qwen4 жив, второй модели нет → «Модель: Qwen4 35B — llama.cpp»",
      "Модель: Qwen4 35B — llama.cpp" in txt and "🧠 Модель: Qwen4 35B — llama.cpp" in kbs and "gemma4:12b" not in kbs
      and "обычная" not in txt and "без цензуры" not in txt, txt[:120])
mv, mk = B.models_view()
check("список: первая строка «● Qwen4 35B — llama.cpp» — это текст, не кнопка",
      mv.startswith("Какая модель отвечает:\n● Qwen4 35B — llama.cpp\n\nЗапасные модели (Ollama)")
      and not any(t.startswith("●") for t in _btxt(mk)), mv)
check("список: bge-m3 нет (это поиск по базе), Gemma и Qwen 9B на месте, авто подписана запасной без точки",
      "bge" not in json.dumps(mk, ensure_ascii=False) and _cbs(mk)[:3] == ["model:gemma4:12b", "model:qwen3.5:9b", "model:auto"]
      and "🔄 Авто (лучшая из списка) — запасная" in _btxt(mk) and "●" not in " ".join(_btxt(mk)), _btxt(mk))
check("поиск по базе не тронут: эмбеддинг по-прежнему bge-m3", B.EMBED_MODEL == "bge-m3")
# выбор запасной кнопкой как раньше
B.handle_button({"id": "m1", "data": "model:qwen3.5:9b", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
mv, mk = B.models_view()
check("кнопка запасной ставит qwen3.5:9b и подписывает её «запасная», точка остаётся у Qwen4",
      B.STATE["model"] == "qwen3.5:9b" and "qwen3.5:9b — запасная" in _btxt(mk)
      and "● Qwen4 35B — llama.cpp" in mv and not any("●" in t for t in _btxt(mk)), _btxt(mk))
B.handle_button({"id": "m2", "data": "model:bge-m3:latest", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
check("кнопка bge-m3 разговорную модель не меняет", B.STATE["model"] == "qwen3.5:9b" and B.cur_model() == "qwen3.5:9b")
B.handle_button({"id": "m3", "data": "model:auto", "from": {"id": 1}, "message": {"chat": {"id": 555}, "message_id": 3}})
check("кнопка «Авто» снова снимает ручной выбор запасной", B.STATE["model"] is None and B.cur_model() == "gemma4:12b")
LL["health"] = 503
txt, kb = B.settings_view()
mv, mk = B.models_view()
check("Qwen4 не отвечает → «отвечает запасная из Ollama — Gemma 4 12B», не как будто отвечает Qwen4",
      "Модель: отвечает запасная из Ollama — Gemma 4 12B (авто)" in txt
      and "🧠 Модель: отвечает запасная из Ollama — Gemma 4 12B" in json.dumps(kb, ensure_ascii=False)
      and mv.startswith("Какая модель отвечает:\n● отвечает запасная из Ollama — Gemma 4 12B")
      and "llama.cpp" not in mv and "Qwen4" not in mv, (txt[:140], mv))
LL["health"] = 200
# английские подписи трёх случаев (словарь из репозитория; в тесте бот живёт во временной папке)
os.makedirs(os.path.join(T, "web"), exist_ok=True)
shutil.copy(os.path.join(ROOT, "web", "i18n-en.json"), os.path.join(T, "web", "i18n-en.json"))
B._I18N.clear()


def _en_ok(s):
    t = B._tr_en(s)
    return not re.search(r"[А-Яа-яЁё]", t), t

# 15. вторая модель (без цензуры): кнопки нет и команда запуска прежняя, пока файла нет;
# с файлом — кнопка у хозяина, при старте его модель, семье обычная, без прыжков и не посреди ответа
check("без файла: второй модели нет, в настройках нет кнопки, команда запуска не подменяет -m",
      B.uncensored_on() is False and "set:brain" not in json.dumps(B.settings_view()[1], ensure_ascii=False)
      and B.llama_server_cfg(None)[1] is None and B.llama_server_cfg(None)[0]["model"] == ""
      and B.llama_server_cfg("uncensored")[0]["model"] == "")
open(os.path.join(T, "owner.txt"), "w").write("1001\n")
cfg0, _ = B.llama_server_cfg(None)
default_gguf = LS.model_path(cfg0)
os.makedirs(os.path.dirname(default_gguf), exist_ok=True)
open(default_gguf, "wb").close()
unc = B.uncensored_path()
os.makedirs(os.path.dirname(unc), exist_ok=True)
open(unc, "wb").close()
check("файл на месте, не STUDIO, llamacpp → вторая модель включена, хозяину по умолчанию без цензуры",
      B.uncensored_on() is True and B.brain_pref() == "uncensored")
B.BRAIN["loaded"] = None
LL["health"] = 503
LL["model_path"] = unc.replace("\\", "/")
check("уже запущенный сервер: /props model_path узнаёт модель без цензуры", B.llama_loaded() == "uncensored")
B.BRAIN["loaded"] = None
LL["model_path"] = default_gguf
check("уже запущенный сервер: другой model_path — обычная модель", B.llama_loaded() == "normal")
LL["model_path"] = ""
B.BRAIN["loaded"] = None
# запуск: сервер лежит, оба файла есть, llama.cpp подменён
started = []
_find, _start = LS.find_server, LS.start_server
LS.find_server = lambda cfg: "/x/llama-server"

def _fake_start(cfg, exe, log_path=None):
    started.append(cfg.get("model") or "")
    LL["health"] = 200

    class P:
        def poll(self):
            return None
    return P()


LS.start_server = _fake_start
B.LLAMA["fail"] = 0
B.BRAIN["loaded"] = None
B.BRAIN["pref"] = "uncensored"
ok = B.llama_start(wait=5)
check("старт без явной модели: файл есть и выбор хозяина без цензуры → в команду её путь",
      ok is True and started == [unc] and B.BRAIN["loaded"] == "uncensored", started)
LL["health"] = 503
B.BRAIN["loaded"] = None
B.LLAMA["fail"] = 0
ok = B.llama_start(wait=5, mode="normal")
check("старт mode=normal → обычный файл (LLAMA_MODEL пуст, не путь без цензуры)",
      ok is True and started[-1] == "" and B.BRAIN["loaded"] == "normal", started)
LS.find_server, LS.start_server = _find, _start
LL["health"] = 200
# подписи трёх случаев: обычная Qwen4, без цензуры, Qwen4 не отвечает
B.STATE["model"] = None
B.BRAIN["pref"] = "normal"
B.BRAIN["loaded"] = "normal"


def _screen():
    t, k = B.settings_view()
    v, m = B.models_view()
    blob = "\n".join([v, t] + _btxt(k) + _btxt(m))
    ok, en = _en_ok(blob)
    return t, k, v, m, ok, en


txt, kb, mv, mk, ok_en, en = _screen()
check("обычная Qwen4: «● Qwen4 35B, обычная — llama.cpp», строка не кнопка, кнопка переключения на месте",
      "Модель: Qwen4 35B, обычная — llama.cpp" in txt
      and mv.startswith("Какая модель отвечает:\n● Qwen4 35B, обычная — llama.cpp\n\nЗапасные модели (Ollama)")
      and not any(t.startswith("●") for t in _btxt(mk))
      and "Модель: обычная" in json.dumps(kb, ensure_ascii=False) and "set:brain" in json.dumps(kb, ensure_ascii=False)
      and ok_en, (mv, en))
B.BRAIN["loaded"] = "uncensored"
txt, kb, mv, mk, ok_en, en = _screen()
check("без цензуры: «● Qwen4 35B, без цензуры — llama.cpp», кнопка переключения прежняя",
      "Модель: Qwen4 35B, без цензуры — llama.cpp" in txt
      and "● Qwen4 35B, без цензуры — llama.cpp" in mv
      and "Модель: без цензуры" in json.dumps(kb, ensure_ascii=False)
      and not any(t.startswith("●") for t in _btxt(mk)) and ok_en, (mv, en))
LL["health"] = 503
B.BRAIN["loaded"] = None
B.BRAIN["pref"] = "uncensored"
txt, kb, mv, mk, ok_en, en = _screen()
check("Qwen4 не отвечает: «отвечает запасная из Ollama», в списке нет «без цензуры» как отвечающей",
      "Модель: отвечает запасная из Ollama — Gemma 4 12B (авто)" in txt
      and mv.startswith("Какая модель отвечает:\n● отвечает запасная из Ollama — Gemma 4 12B")
      and "без цензуры" not in mv and "llama.cpp" not in mv and "● Qwen4" not in mv and ok_en, (mv, en))
LL["health"] = 200
# кнопка
B.BRAIN["loaded"] = "uncensored"
kb15 = json.dumps(B.settings_view()[1], ensure_ascii=False)
check("настройки: кнопка «Модель: без цензуры», пока загружена она",
      "Модель: без цензуры" in kb15 and "set:brain" in kb15)
B.STUDIO = True
st15, kb15v = B.settings_view()
check("STUDIO=1 даже с файлом: кнопки нет, «без цензуры» в строке модели не появляется",
      B.uncensored_on() is False and "set:brain" not in json.dumps(kb15v, ensure_ascii=False) and "без цензуры" not in st15, st15[:120])
B.STUDIO = False
B.LLM_ENGINE = "ollama"
mv_ol, _mk_ol = B.models_view()
check("движок ollama даже с файлом: кнопки нет", B.uncensored_on() is False and "set:brain" not in json.dumps(B.settings_view()[1], ensure_ascii=False))
check("движок ollama: модели списка отвечают сами, это не запасные и не «без цензуры»",
      "Запасные" not in mv_ol and "без цензуры" not in mv_ol and mv_ol.startswith("Какая модель отвечает:\n● ") and "Ollama" in mv_ol, mv_ol)
B.LLM_ENGINE = "llamacpp"
# кому какая модель. brain_switch подменён — сервер не перезапускаем
switched = []

def _sw(mode, wait=False, chat=None):
    switched.append((mode, wait))
    B.BRAIN["loaded"] = mode
    return True


B.brain_switch = _sw
B.is_admin = lambda uid: uid in B.owners()  # раньше в этом файле is_admin подменён на «все хозяева»
B.ENV["LLAMA_SWITCH_QUIET"] = "900"
B.BRAIN.update(owner_at=0.0, other_at=0.0, hold_until=0.0, busy=0, switching=False, note=None, pref="uncensored", loaded="normal")
B.brain_prepare(1001)
check("хозяин, давно никто другой не писал, загружена обычная → переключение на без цензуры", switched == [("uncensored", False)], switched)
switched.clear()
B.BRAIN["loaded"] = "uncensored"
B.BRAIN["other_at"] = time.time()
B.brain_prepare(2002)
check("не хозяин, пока хозяин писал только что → модель не прыгает (остаётся без цензуры)", switched == [], switched)
switched.clear()
B.BRAIN["owner_at"] = 0.0
B.BRAIN["other_at"] = 0.0
B.BRAIN["loaded"] = "uncensored"
B.brain_prepare(2002)
check("не хозяин и хозяин давно молчит → обычная модель", switched == [("normal", False)], switched)
switched.clear()
B.BRAIN["loaded"] = "normal"
B.BRAIN["other_at"] = time.time()
B.BRAIN["owner_at"] = 0.0
B.brain_prepare(1001)
check("хозяин, пока недавно писал не хозяин → не переключаем на без цензуры", switched == [], switched)
switched.clear()
B.BRAIN["other_at"] = 0.0
B.BRAIN["busy"] = 1
B.brain_prepare(1001)
check("посреди ответа (busy) модель не перезапускаем", switched == [], switched)
B.BRAIN["busy"] = 0
switched.clear()
B.brain_prepare(None)
check("фон без человека сервер не переключает", switched == [], switched)
# кнопка: ждёт конца ответа и меняет выбор
sent15 = []
B.send = lambda *a, **k: sent15.append(a)
B.BRAIN["loaded"] = "uncensored"
B.brain_pref()  # кэш
switched.clear()

def _sw_fail(mode, wait=False, chat=None):
    switched.append((mode, wait, chat))
    return False


B.brain_switch = _sw_fail
B.brain_toggle(1001)
time.sleep(0.4)
check("кнопка с без цензуры просит обычную и ждёт конец ответа; не вышло — выбор возвращается",
      switched and switched[0][0] == "normal" and switched[0][1] is True and B.brain_pref() == "uncensored"
      and any("Не переключил" in str(a) for a in sent15), (switched, B.brain_pref(), sent15))
sent15.clear()
switched.clear()
B.brain_switch = _sw
B.BRAIN["loaded"] = "uncensored"
B.brain_toggle(1001)
time.sleep(0.4)
kb15 = json.dumps(B.settings_view()[1], ensure_ascii=False)
check("кнопка переключила на обычную: выбор сохранён, на кнопке «Модель: обычная»",
      B.brain_pref() == "normal" and switched and switched[0][:2] == ("normal", True) and "Модель: обычная" in kb15 and "set:brain" in kb15,
      (B.brain_pref(), switched, kb15))
# тишина 0 — следующий чужой ход снова просит свою модель (выбор хозяина при этом остаётся «обычная», обоим нужна обычная)
B.ENV["LLAMA_SWITCH_QUIET"] = "0"
B.BRAIN["hold_until"] = 0
switched.clear()
B.BRAIN["loaded"] = "uncensored"
B.brain_prepare(2002)
check("тишина 0 и загружена чужая модель → не хозяин сразу просит обычную", switched == [("normal", False)], switched)
# файл убрали — снова как раньше
os.remove(unc)
B.BRAIN["pref"] = None
B.BRAIN["loaded"] = None
check("файл убран: кнопки нет, поведение прежнее (модель в команде не подменяется)",
      B.uncensored_on() is False and "set:brain" not in json.dumps(B.settings_view()[1], ensure_ascii=False)
      and B.llama_server_cfg(None)[0]["model"] == "")
# ответ не уходит, пока идёт переключение
B.BRAIN["switching"] = True
B.BRAIN["busy"] = 0

def _clear_switch():
    time.sleep(0.3)
    with B.BRAIN_CV:
        B.BRAIN["switching"] = False
        B.BRAIN_CV.notify_all()


threading.Thread(target=_clear_switch, daemon=True).start()
LL["bodies"].clear()
t_sw = time.time()
B.llama_chat([{"role": "user", "content": "x"}])
check("llama_chat ждёт конца переключения и не оставляет busy",
      time.time() - t_sw >= 0.2 and B.BRAIN["busy"] == 0 and B.BRAIN["switching"] is False and len(LL["bodies"]) == 1)
B.ENV.pop("LLAMA_SWITCH_QUIET", None)

print("МОЗГ QWEN4 (llama.cpp): провалов", len(PROB), PROB)
os._exit(1 if PROB else 0)
