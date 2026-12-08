"""Приложение (app.py) поверх офлайн-бота: вход, чаты, права, загрузки, чужие данные, статика."""
import base64, json, os, re, sys, threading, time, urllib.request, urllib.error
D = sys.argv[1]
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "harness.py")).read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
B.ENV["APP_LOCAL_PORT"] = "18095"
import app as A
A.start(B)
B.APP = A
time.sleep(0.5)
U = "http://127.0.0.1:18095/"
PROBLEMS = []


def req(path, body=None, tok=None, method=None, raw=False, hdr=None):
    h = {"Content-Type": "application/json", **(hdr or {})}
    if tok:
        h["X-Token"] = tok
    r = urllib.request.Request(U + path, data=None if body is None else json.dumps(body).encode(), headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=40) as f:
            b = f.read()
            return f.status, (b if raw else json.loads(b or b"{}"))
    except urllib.error.HTTPError as e:
        b = e.read()
        try:
            return e.code, json.loads(b)
        except Exception:
            return e.code, b[:200]


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROBLEMS.append(name)


login_o, pw_o = A.issue_password(OWNER, "автор")
B.add_owner(OWNER)
json.dump({str(GUEST): {"name": "Гость", "perms": {"chat": True}}}, open(os.path.join(D, "users.json"), "w"), ensure_ascii=False)
login_g, pw_g = A.issue_password(GUEST, "Гость")

s, h = req("api/hello")
check("hello без входа", s == 200 and h.get("tiberius"), h)
check("hello не отдаёт людей/токены", not any(k in json.dumps(h) for k in ("salt", "hash", "token", "people")), h)
s, j = req("api/me")
check("без токена — 401", s == 401, s)
s, j = req("api/login", {"login": login_o, "password": "неверный"})
check("неверный пароль — отказ", s in (401, 403), (s, j))
s, j = req("api/login", {"login": login_o, "password": pw_o})
check("вход владельца", s == 200 and j.get("token"), (s, j))
TO = j.get("token")
s, j = req("api/login", {"login": login_g, "password": pw_g})
TG = j.get("token")
check("вход гостя", s == 200 and TG, (s, j))
s, me = req("api/me", tok=TO)
check("me владельца", s == 200 and me.get("owner") is True, me)
s, meg = req("api/me", tok=TG)
check("me гостя — не админ", s == 200 and meg.get("owner") is False, meg)
check("у гостя нет «Доступ»/«Мастерская» в меню", not any(("Доступ" in b or "Мастерск" in b) for r in meg.get("menu", []) for b in r), meg.get("menu"))
check("без STUDIO пункт разбора в меню", me.get("work") is True, me)
_studio = B.STUDIO
B.STUDIO = True
s, me_s = req("api/me", tok=TO)
check("студия: пункт «Разбор сценария» скрыт", s == 200 and me_s.get("work") is False, me_s)
s, wj = req("api/work/projects", tok=TO)
check("студия: окно разбора не открывается", s == 403, (s, wj))
s, sj = req("api/scene?id=x", tok=TO)
check("студия: панель сцены закрыта", s == 403, (s, sj))
s, page = req("work.html", tok=TO, raw=True)
check("студия: страница разбора не отдаётся", s == 404, s)
_pf = os.path.join(D, "profile.json")
open(_pf, "w", encoding="utf-8").write(json.dumps({"modules": {"scenes": True}}))
s, me_on = req("api/me", tok=TO)
check("студия: явное включение — пункт виден", s == 200 and me_on.get("work") is True, me_on)
s, wj = req("api/work/projects", tok=TO)
check("студия с явным включением: окно отвечает", s == 200 and "projects" in wj, (s, wj))
os.remove(_pf)
B.profile()
B.STUDIO = _studio
s, me_p = req("api/me", tok=TO)
check("без STUDIO пункт разбора снова в меню", s == 200 and me_p.get("work") is True, me_p)


def events(tok, after=0, want=None, t=25):
    end, evs = time.time() + t, []
    while time.time() < end:
        s, j = req(f"api/events?after={after}", tok=tok)
        evs += j.get("events", [])
        if evs:
            after = max(e["id"] for e in evs)
        if want and any(want(e) for e in evs):
            break
        if not want and evs:
            break
    return evs


s, j = req("api/send", {"text": "привет из приложения"}, tok=TO)
check("send текст", s == 200, (s, j))
ev = events(TO, j.get("mid", 0), want=lambda e: e.get("type") == "bot" and "Тестовый" in json.dumps(e, ensure_ascii=False))
check("ответ пришёл событием", any("Тестовый" in json.dumps(e, ensure_ascii=False) for e in ev), [e.get("type") for e in ev])
# приборы: после ответа — цифры самой Ollama (фейк: 5 токенов за 0,25 с, запрос 300 за 0,5 с), только хозяину
s, j = req("api/stats", tok=TO)
_l = (j or {}).get("last") or {}
check("api/stats: после ответа — скорость из eval_*/prompt_eval_* Ollama", s == 200 and _l.get("engine") == "ollama" and _l.get("gen_tps") == 20.0
      and _l.get("prompt_tps") == 600.0 and _l.get("model") == "gemma4:12b" and j.get("count", 0) >= 1, (s, _l))
check("api/stats: мозг и железо в ответе", s == 200 and j.get("brain", {}).get("engine") == "ollama" and isinstance(j.get("hw"), dict) and isinstance(j.get("hist"), list), (s, str(j)[:200]))
s, j = req("api/stats", tok=TG)
check("api/stats: гостю — нет", s == 403, s)
s, j = req("api/stats")
check("api/stats: без входа — нет", s == 401, s)
check("api/me: «Приборы» — хозяину да, гостю нет", req("api/me", tok=TO)[1].get("stats") is True and req("api/me", tok=TG)[1].get("stats") is False)
# строка «Gemma · 20 ток/с» под ответом — только хозяину
_perf = [e.get("perf") for e in ev if e.get("type") in ("msg", "edit") and e.get("perf")]
check("веб-чат: под ответом хозяину — мозг и скорость", any(p and p.get("gen_tps") == 20.0 and p.get("model") == "Gemma" for p in _perf), _perf)
s, j = req("api/send", {"text": "привет от гостя"}, tok=TG)
evg = events(TG, j.get("mid", 0), want=lambda e: "Тестовый" in json.dumps(e, ensure_ascii=False))
check("веб-чат: гость получил ответ", any("Тестовый" in json.dumps(e, ensure_ascii=False) for e in evg), [e.get("type") for e in evg])
check("веб-чат: гостю строка со скоростью не уходит", not any(e.get("perf") for e in evg), [e for e in evg if e.get("perf")])
# промежуточный кусок потока (кончается на ▍) запись не забирает, итог — забирает
B.STATS.reset()
B.STATS.record("llama.cpp", {"model": "qwen4", "timings": {"predicted_n": 100, "predicted_ms": 1400, "predicted_per_second": 71.4}})
_own = A.feed(OWNER)["next"]
A.tg("editMessageText", {"chat_id": f"app:{OWNER}", "message_id": 1, "text": "часть ответа ▍"})
A.tg("editMessageText", {"chat_id": f"app:{OWNER}", "message_id": 1, "text": "весь ответ"})
A.tg("sendMessage", {"chat_id": f"app:{OWNER}", "text": "а это уже другое сообщение"})
_evs = [e for e in A.feed(OWNER)["events"] if e["id"] >= _own]
check("веб-чат: кусок потока без строки, итог со строкой «Qwen4 · 71.4 ток/с», следующее сообщение — без",
      len(_evs) == 3 and not _evs[0].get("perf") and (_evs[1].get("perf") or {}).get("model") == "Qwen4" and (_evs[1].get("perf") or {}).get("gen_tps") == 71.4
      and not _evs[2].get("perf"), [(e.get("text"), e.get("perf")) for e in _evs])
s, j = req("api/send", {"text": "нарисуй кота"}, tok=TO)
ev = events(TO, j.get("mid", 0), want=lambda e: e.get("img"))
imgs = [e["img"] for e in ev if e.get("img")]
check("картинка пришла", bool(imgs), [e.get("type") for e in ev])
if imgs:
    s, b = req("api/img/" + imgs[0], tok=TO, raw=True)
    check("картинка отдаётся владельцу", s == 200 and (b[:4] == b"\x89PNG" or b[:2] == b"\xff\xd8"), (s, b[:4]))
    s, b = req("api/img/" + imgs[0], tok=TG, raw=True)
    check("чужую картинку гостю не отдаёт", s == 404, s)
s, c = req("api/chats", tok=TO)
check("список чатов", s == 200 and c.get("list"), c)
cid = (c.get("list") or [{}])[0].get("id")
s, j = req("api/chats/open", {"id": cid}, tok=TG)
check("гость не открывает чат владельца", s == 404 or not j.get("msgs"), (s, str(j)[:100]))
s, j = req("api/chats/delete", {"id": cid}, tok=TG)
s2, c2 = req("api/chats", tok=TO)
check("гость не удаляет чат владельца", any(x["id"] == cid for x in c2.get("list", [])), c2)
s, j = req("api/send", {"text": "нарисуй собаку"}, tok=TG)
ev = events(TG, j.get("mid", 0), want=lambda e: e.get("type") == "bot")
check("гостю без права рисовать — отказ", any("не открыто" in json.dumps(e, ensure_ascii=False) for e in ev), ev[-1:] if ev else ev)
for d in (f"perm:{GUEST}:draw", "set:game", "users", f"user:{GUEST}"):
    req("api/button", {"data": d}, tok=TG)
time.sleep(1)
check("гость кнопками не дал себе прав", B.perms_of(GUEST).get("draw") is not True and not B.STATE.get("game"), B.perms_of(GUEST))
s, j = req("api/photo", {"b64": base64.b64encode(fakes.PNG).decode(), "caption": "сделай акварелью"}, tok=TO)
check("фото принято", s == 200, (s, j))
ev = events(TO, j.get("mid", 0), want=lambda e: e.get("img") and e.get("type") == "bot")
check("ответ на фото", bool(ev), ev[-1:])
s, j = req("api/photo", {"b64": "@@@"}, tok=TO)
check("битая картинка — 400", s == 400, (s, j))
s, j = req("api/doc", {"b64": base64.b64encode("Сцена 1. ИНТ. КВАРТИРА — ДЕНЬ\nГерой пьёт чай.".encode()).decode(), "name": "../../сценарий.txt"}, tok=TO)
check("документ принят", s == 200, (s, j))
events(TO, j.get("mid", 0), want=lambda e: e.get("type") == "bot", t=15)
check("имя файла с ../ не вылезло из knowledge", not os.path.exists(os.path.join(os.path.dirname(D), "сценарий.txt")) and not os.path.exists(os.path.join(D, "сценарий.txt")))
s, j = req("api/voice", {"b64": base64.b64encode(b"OggS....").decode()}, tok=TO)
check("голосовое принято", s == 200, (s, j))
events(TO, j.get("mid", 0), want=lambda e: e.get("type") == "bot", t=15)
# голосовой режим: нераспознанное — событие talk с ошибкой, чтобы шар не завис в «Думаю»
s, j = req("api/voice", {"b64": base64.b64encode(b"OggS....").decode(), "talk": True}, tok=TO)
ev = events(TO, j.get("mid", 0), want=lambda e: e.get("type") == "talk", t=20)
tk = [e for e in ev if e.get("type") == "talk"]
check("разговор: нераспознанное → talk с ошибкой и last", tk and tk[-1].get("last") and tk[-1].get("error"), ev)
# озвучка по кускам: первая фраза отдельно, дальше по две; last только у последнего; звук отдаётся как audio/wav
_tts = B.tts
B.tts = lambda text, fmt="ogg": b"RIFF" + text.encode("utf-8")
s, me0 = req("api/events?after=0", tok=TO)
a0 = max([e["id"] for e in me0.get("events", [])] or [0])
B.talk_say(f"app:{OWNER}", "Первая фраза. Вторая! Третья? Четвёртая.")
B.tts = _tts
ev = [e for e in events(TO, a0, want=lambda e: e.get("type") == "talk" and e.get("last"), t=10) if e.get("type") == "talk"]
check("разговор: три куска, last только у последнего", len(ev) == 3 and [e["last"] for e in ev] == [False, False, True], ev)
if ev:
    s, b = req(f"api/img/{ev[1]['audio']}?t={TO}", raw=True)
    check("разговор: кусок отдаётся звуком", s == 200 and b.startswith(b"RIFF") and "Вторая! Третья?".encode() in b, (s, b[:40]))
    s, b = req(f"api/img/{ev[1]['audio']}?t={TG}", raw=True)
    check("разговор: чужой кусок не отдаётся", s in (401, 404), s)
# видеокарта по очереди: ответы модели, картинки и векторы — под общим замком (в 1.4.37 замок по ошибке сполз с ollama_chat)
check("ollama_chat, comfy_render, embed — под замком видеокарты", all(getattr(f, "on_gpu", False) for f in (B.ollama_chat, B.comfy_render, B.embed)))
# второе мнение и карточки документов
src_ = "9. Начальная (максимальная) цена договора: 16998424,40 рубля. Аукцион «19» октября 2017 года."
check("сверка чисел: всё из документа — чисто", B.unsupported_numbers("Цена — 16 998 424,40 руб., аукцион 19 октября 2017.", src_) == [])
check("сверка чисел: выдуманная сумма поймана", B.unsupported_numbers("Цена — 1 350 000 руб.", src_) == ["1 350 000"], B.unsupported_numbers("Цена — 1 350 000 руб.", src_))
check("сверка чисел: посчитанное короткое не ловится", B.unsupported_numbers("Больше в 34 раза.", src_) == [])
card_ = B.card_check({"номер": "КР-002343-17", "суммы": [{"что": "НМЦ", "значение": "16 998 424,40 руб."}, {"что": "аванс", "значение": "5 069 982,29"}],
                      "даты_и_сроки": [{"что": "аукцион", "когда": "19.10.2017"}, {"что": "работы", "когда": "по графику"}]}, src_ + " КР-002343-17 19.10.2017")
check("карточка: выдуманная сумма выкинута, настоящая осталась", [x["что"] for x in card_["суммы"]] == ["НМЦ"] and len(card_["даты_и_сроки"]) == 2, card_)
_oc, _ed, got = B.ollama_chat, B.edit, {}
B.ollama_chat = lambda *a, **k: {"content": json.dumps({"verdict": "неверно", "invented": True, "note": "цены 1 350 000 в выдержках нет"})}
B.edit = lambda chat, mid, text, kb=None: got.update(text=text, mid=mid)
B.second_opinion(f"app:{OWNER}", 77, "Какая цена?", src_, "Цена — 1 350 000 руб.")
check("второе мнение дописано к ответу", got.get("mid") == 77 and "⚠️" in got.get("text", "") and "1 350 000" in got["text"], got)
B.ollama_chat = lambda *a, **k: {"content": json.dumps({"verdict": "верно", "invented": False, "note": ""})}
got.clear()
B.second_opinion(f"app:{OWNER}", 78, "Какая цена?", src_, "Цена — 16 998 424,40 руб.")
check("второе мнение: всё сходится — за кулисами, ничего не дописано", not got, got)
B.bd_kick("Сценарий/Серия 01.docx", f"app:{OWNER}")
check("разметка: по команде — встаёт в очередь, «стоп» очищает", list(B._bd_notify_load()) == ["Сценарий/Серия 01.docx"]
      and B.bd_stop() == ["Сценарий/Серия 01.docx"] and B._bd_notify_load() == {}, B._bd_notify_load())
check("разметка: оценка времени", B.bd_eta(880) == "13 ч" and B.bd_eta(20) == "18 мин", (B.bd_eta(880), B.bd_eta(20)))
_kb_save = (B.KB["chunks"], B.KB["files"])
B.KB["chunks"] = [{"src": "Демо/тендер.pdf", "head": "", "text": "Извещение о проведении аукциона.\n\nНачальная (максимальная) цена контракта: 16 998 424,40 рублей. "
                   "Размер обеспечения заявки — 1 % от НМЦ, что составляет 169 984,24 руб.\n\nСрок выполнения работ — 120 календарных дней.", "vec": []}]
B.KB["files"] = {"Демо/тендер.pdf": 1}
c_ = B.kb_cite("Обеспечение заявки — 169 984,24 ₽ (1% от НМЦ).", ["Демо/тендер.pdf"])
check("цитаты: под ответом — строка документа с той же суммой", c_ and "169 984,24" in c_[0][1] and c_[0][0] == "Демо/тендер.pdf", c_)
c2_ = B.kb_cite("Работы нужно выполнить за сто двадцать календарных дней с момента заключения.", ["Демо/тендер.pdf"])
check("цитаты: без чисел — предложение с теми же словами", c2_ and "календарных" in c2_[0][1], c2_)
blk_, rows_ = B.cite_block(c_)
check("цитаты: кнопка «Открыть документ» ведёт на тот же файл", rows_ and B.CITES[rows_[0][0][1][4:]] == "Демо/тендер.pdf", rows_)
check("документ по названию: «разбери тендер» находит файл", B.find_doc("разбери тендер демо") == "Демо/тендер.pdf")
B.KB["chunks"], B.KB["files"] = _kb_save
check("каталог: у основных моделей есть запасной GGUF", all((B.catalog_gguf(t) or {}).get("sha256") for t in ("gemma4:12b", "qwen3.5:9b", "bge-m3")),
      [B.catalog_gguf(t) for t in ("gemma4:12b", "qwen3.5:9b", "bge-m3")])
check("распознавание: эхо подсказки и титры — не фраза", B.stt_clean("Тиберий.") == "" and B.stt_clean("Продолжение следует...") == ""
      and B.stt_clean("Привет, Тиберий") == "Привет, Тиберий")
B.ollama_chat, B.edit = _oc, _ed
# реранкер: найденное пересортировано его оценками, нерелевантное отброшено
_eu, _hj, _emb, _ch = B.espeech_up, B.http_json, B.embed, B.KB["chunks"]
B.KB["chunks"] = [{"src": "a.pdf", "head": "", "text": "цена договора 100 рублей", "vec": [1.0, 0.0]},
                  {"src": "b.pdf", "head": "", "text": "погода на завтра", "vec": [0.9, 0.1]}]
B.embed = lambda t: [[1.0, 0.0]]
B.espeech_up = lambda: {"rerank": True}
B.http_json = lambda *a, **k: {"scores": [0.001 if "погода" in d else 0.97 for d in a[2]["docs"]]} if "/rerank" in a[1] else _hj(*a, **k)
hits_ = B.kb_search("какая цена договора")
check("реранкер: нужный кусок первым, нерелевантный отброшен", [c["src"] for _, c in hits_] == ["a.pdf"], [(s_, c["src"]) for s_, c in hits_])
B.espeech_up, B.http_json, B.embed, B.KB["chunks"] = _eu, _hj, _emb, _ch
# шар открыли: свой ComfyUI закрывается, голос прогревается; в разговоре — без размышления и коротко
class _P:
    done = False
    def poll(self): return 0 if self.done else None
    def terminate(self): self.done = True
    def wait(self, timeout=None): return 0
_p = _P()
B.SERVICES["comfy_proc"], B.SERVICES["comfy_at"] = _p, time.time()
s, j = req("api/talk/warm", {}, tok=TO)
time.sleep(1.5)
check("разговор: прогрев принят, свой ComfyUI закрыт", s == 200 and _p.done and B.SERVICES["comfy_proc"] is None and B.SERVICES["comfy_at"] == 0, (s, j))
_ca, _stt, seen = B.chat_answer, B.stt, {}
B.chat_answer = lambda m, think, search=None, model=None, num_predict=None, on_text=None, **k: seen.update(think=think, n=num_predict) or "Ага."
B.stt = lambda audio, mode=None: "как дела"
_think = B.STATE["think"]; B.STATE["think"] = True
_ts = B.talk_say; B.talk_say = lambda chat, text, since=None: None
s, j = req("api/voice", {"b64": base64.b64encode(b"OggS....").decode(), "talk": True}, tok=TO)
events(TO, j.get("mid", 0), want=lambda e: e.get("type") == "bot", t=15)
check("разговор: без размышления, ответ до 400 токенов", seen.get("think") is False and seen.get("n") == 400, seen)
# голосом просят точные данные — точный режим: длиннее ответ, вслух только суть до «Подробнее:»
said = []
B.talk_say = lambda chat, text, since=None: said.append(text)
_tts = B.tts
B.tts = lambda text, fmt="ogg", steps=None: (said.append(text), b"RIFFfake")[1]
B.stt = lambda audio, mode=None: "какая цена аукциона на Константинова"
B.chat_answer = lambda m, think, search=None, model=None, num_predict=None, on_text=None, **k: (seen.update(think=think, n=num_predict, sys=m[0]["content"])
                 or "Начальная цена — 16 998 424,40 руб.\nПодробнее:\n- обеспечение заявки 849 921,22 руб.")
s_, j_ = req("api/voice", {"b64": base64.b64encode(b"OggS....").decode(), "talk": True}, tok=TO)
events(TO, j_.get("mid", 0), want=lambda e: e.get("type") == "bot", t=15)
time.sleep(0.5)
check("голос, точные данные: точный режим (900 токенов, инструкция про числа)", seen.get("n") == 900 and "точные данные" in seen.get("sys", ""), seen.get("n"))
check("голос, точные данные: вслух суть и «подробности в чате», без списка",
      bool(said) and "16 998 424,40" in said[0] and "Подробности — в чате" in said[0] and "обеспечение" not in said[0], said)
B.chat_answer, B.stt, B.talk_say, B.STATE["think"], B.tts = _ca, _stt, _ts, _think, _tts
# озвучка по ходу: первое предложение уходит в голос, пока модель пишет дальше; «закончить» — остаток не звучит
_tts2, _apt, got_ = B.tts, B.APP.talk, []
B.tts = lambda text, fmt="ogg", steps=None: text.encode()
B.APP.talk = lambda chat, data, last, err=None: got_.append((data.decode() if data else None, last))
sp_ = B.TalkSpeaker(f"app:{OWNER}", time.time())
sp_.feed("Привет!")
sp_.feed("Привет! Сейчас посмотрю")
time.sleep(0.4)
check("озвучка по ходу: первое предложение — сразу", got_[:1] == [("Привет!", False)], got_)
sp_.feed("Привет! Сейчас посмотрю. Цена — сто рублей. Срок — неделя.")
sp_.finish("Привет! Сейчас посмотрю. Цена — сто рублей. Срок — неделя. Всё.")
time.sleep(0.4)
check("озвучка по ходу: всё сказано по порядку, в конце — «последний»",
      [g[0] for g in got_ if g[0]] == ["Привет!", "Сейчас посмотрю. Цена — сто рублей.", "Срок — неделя. Всё."] and got_[-1] == (None, True), got_)
got_.clear()
t_ = time.time()
sp_ = B.TalkSpeaker(f"app:{OWNER}", t_)
B.talk_stop(f"app:{OWNER}")
sp_.feed("Первое. Второе.")
sp_.finish("Первое. Второе. Третье.")
time.sleep(0.4)
check("закрыли шар / перебили — ни одного куска звука, только «конец»", got_ == [(None, True)], got_)
B.tts, B.APP.talk = _tts2, _apt
B.TALK_STOP.clear()
s, j = req("api/chats/new", {}, tok=TO)
check("новый чат", s == 200, (s, j))
for p in ("../app.py", "%2e%2e/.env", ".env", "users.json", "app_users.json", "owner.txt", "web/../.env", "api/../.env"):
    s, b = req(p, raw=True)
    check(f"не отдаёт {p}", s in (401, 404), s)
s, b = req("", raw=True)
check("главная страница", s == 200 and b"<html" in b.lower(), s)
s, j = req("api/send", {"text": "x" * 20000}, tok=TO)
check("длинный текст принят и обрезан", s == 200, s)
s, j = req("api/send", None, tok=TO, method="POST")
check("пустое тело — 400, не 500", s == 400, (s, j))
for i in range(22):
    s, j = req("api/login", {"login": login_g, "password": "x"}, hdr={"X-Forwarded-For": "6.6.6.6"})
s, j = req("api/login", {"login": login_g, "password": pw_g}, hdr={"X-Forwarded-For": "6.6.6.6"})
check("перебор паролей с одного IP блокируется", s != 200, (s, j))
s, j = req("api/login", {"login": login_g, "password": pw_g}, hdr={"X-Forwarded-For": "7.7.7.7"})
check("логин после перебора на 5 минут закрыт (так задумано)", s == 429, (s, j))
# «постучаться»: имя → администратору кнопки → устройство само получает вход
n0 = len(SENT)
s, k = req("api/knock", {"name": "Женя — монтаж"}, hdr={"X-Forwarded-For": "9.9.9.1"})
check("стук принят", s == 200 and k.get("rid") and k.get("secret"), (s, k))
asked = [p for m, p in SENT[n0:] if m == "sendMessage" and "Стучится Женя" in str(p.get("text"))]
check("администратору пришло «Стучится» с кнопками", asked and "allow:" in json.dumps(asked[0].get("reply_markup")), [p.get("text") for m, p in SENT[n0:]])
s, j = req("api/knock/status", {"rid": k.get("rid"), "secret": "чужой"})
check("чужой секрет — 404", s == 404, (s, j))
s, j = req("api/knock/status", {"rid": k.get("rid"), "secret": k.get("secret")})
check("пока ждём — pending", j.get("state") == "pending", j)
kuid = int(re.search(r"allow:(\d+)", json.dumps(asked[0].get("reply_markup"))).group(1)) if asked else 0
s0, uv = 0, B.users_view()[0]
check("стук виден в «Доступ» Telegram", "Пустить" in json.dumps(B.users_view()[1], ensure_ascii=False), uv)
run("пустить по стуку", B.handle_button, {"id": "q", "from": {"id": OWNER}, "data": f"allow:{kuid}", "message": {"message_id": 7, "chat": {"id": OWNER, "type": "private"}}})
s, j = req("api/knock/status", {"rid": k.get("rid"), "secret": k.get("secret")})
check("после «Пустить» устройство получило вход", j.get("state") == "ok" and j.get("token"), j)
s, me2 = req("api/me", tok=j.get("token"))
check("вход по стуку работает, права гостя", s == 200 and me2.get("owner") is False, (s, me2))
s, j2 = req("api/knock/status", {"rid": k.get("rid"), "secret": k.get("secret")})
check("токен выдаётся один раз", s == 404, (s, j2))
s, k2 = req("api/knock", {"name": "Незнакомец"}, hdr={"X-Forwarded-For": "9.9.9.2"})
u2 = int(re.search(r"allow:(\d+)", json.dumps([p for m, p in SENT if m == "sendMessage" and "Незнакомец" in str(p.get("text"))][-1].get("reply_markup"))).group(1))
run("не пустить", B.handle_button, {"id": "q", "from": {"id": OWNER}, "data": f"no:{u2}", "message": {"message_id": 8, "chat": {"id": OWNER, "type": "private"}}})
s, j = req("api/knock/status", {"rid": k2.get("rid"), "secret": k2.get("secret")})
check("после «Нет» устройство узнало об отказе", j.get("state") == "denied", j)
s, k3 = req("api/knock", {"name": "Гость с кнопкой"}, hdr={"X-Forwarded-For": "9.9.9.3"})
u3 = max(v["uid"] for v in A.knocks_load().values())
run("гость жмёт allow чужого стука", B.handle_button, {"id": "q", "from": {"id": GUEST}, "data": f"allow:{u3}", "message": {"message_id": 9, "chat": {"id": GUEST, "type": "private"}}})
s, j = req("api/knock/status", {"rid": k3.get("rid"), "secret": k3.get("secret")})
check("гость не может впустить сам", j.get("state") == "pending", j)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "studio"))
import manager as M
check("программа видит стук", any(x["uid"] == u3 for x in M.knocks(D)), M.knocks(D))
M.knock_answer(D, u3, True, ["chat", "draw"])
s, j = req("api/knock/status", {"rid": k3.get("rid"), "secret": k3.get("secret")})
check("пустили из программы — вход выдан", j.get("state") == "ok", j)
check("права из программы применились", B.perms_of(u3).get("draw") is True, B.perms_of(u3))
s, j = req("api/knock", {"name": ""}, hdr={"X-Forwarded-For": "9.9.9.4"})
check("пустое имя — 400", s == 400, s)
for i in range(6):
    s, j = req("api/knock", {"name": f"спам {i}"}, hdr={"X-Forwarded-For": "9.9.9.5"})
check("спам стуками с одного адреса режется", s == 429, s)
# вход по QR со станции: одноразовый код
code = A.qr_code(login_g)
s, j = req("api/qr", {"code": code}, hdr={"X-Forwarded-For": "8.8.8.1"})
check("QR: код пускает", s == 200 and j.get("token"), (s, j))
s2, _ = req("api/me", tok=j.get("token"))
check("QR: токен работает", s2 == 200, s2)
s, j = req("api/qr", {"code": code}, hdr={"X-Forwarded-For": "8.8.8.1"})
check("QR: второй раз тот же код не пускает", s == 401, (s, j))
s, j = req("api/qr", {"code": "выдумка"}, hdr={"X-Forwarded-For": "8.8.8.1"})
check("QR: чужой код — 401", s == 401, (s, j))
old = A.qr_code(login_g, ttl=-1)
s, j = req("api/qr", {"code": old}, hdr={"X-Forwarded-For": "8.8.8.2"})
check("QR: просроченный не пускает", s == 401, (s, j))
for i in range(25):  # много устройств: лимит 20, первое вытесняется, свежие живут
    with A.UL:
        us = A.load_users(); A.new_token(us, login_g); A.save_users(us)
check("20 устройств на логин", len(A.load_users()[login_g]["tokens"]) == 20, len(A.load_users()[login_g]["tokens"]))
A.revoke(GUEST)
s, j = req("api/me", tok=TG)
check("отозванный вход не пускает", s in (401, 403), s)

# веб-клиент: вход, сообщение, JS-ошибки
from playwright.sync_api import sync_playwright
lo, pw = A.issue_password(OWNER, "автор")
with sync_playwright() as P:
    import wave as _w, struct as _st, math as _m
    def _wav(path, sec, hz=0):  # тишина (микрофон) или тон (ответ) — для проверки голосового режима
        with _w.open(path, "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(24000)
            f.writeframes(b"".join(_st.pack("<h", int(8000 * _m.sin(i * hz * 6.283 / 24000)) if hz else 0) for i in range(int(24000 * sec))))
    _wav("/tmp/mic-silence.wav", 3)
    br = P.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--use-fake-ui-for-media-stream",
                           "--use-fake-device-for-media-stream", "--use-file-for-fake-audio-capture=/tmp/mic-silence.wav"])
    for vw, name in (({"width": 390, "height": 844}, "phone"), ({"width": 1280, "height": 800}, "desk")):
        pg = br.new_context(viewport=vw, permissions=["microphone"]).new_page()
        jserr = []
        pg.on("pageerror", lambda e: jserr.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and "401" not in m.text and jserr.append("console: " + m.text))  # 401 до входа — так и задумано
        pg.goto(U)
        pg.wait_for_timeout(1500)
        pg.screenshot(path=f"/tmp/shots/app-{name}-0.png")
        try:
            if name == "phone":  # главный вход — «постучаться»: имя → ждём → администратор пускает → чат открылся сам
                pg.fill("#kname", "Телефон Жени")
                pg.click("#knockForm button")
                pg.wait_for_timeout(1500)
                check("веб: после стука — «ждём»", pg.is_visible("#knockWait"))
                pg.screenshot(path="/tmp/shots/app-knock-wait.png")
                kid = max(v["uid"] for v in A.knocks_load().values() if v.get("name") == "Телефон Жени")
                run("пустить телефон", B.handle_button, {"id": "q", "from": {"id": OWNER}, "data": f"allow:{kid}", "message": {"message_id": 11, "chat": {"id": OWNER, "type": "private"}}})
                pg.wait_for_timeout(6000)
                check("веб: пустили — чат открылся сам", pg.is_visible("#chatView"))
                pg.screenshot(path="/tmp/shots/app-knock-in.png")
                pg.evaluate("localStorage.clear()"); pg.goto(U); pg.wait_for_timeout(1500)
            if name == "phone":  # QR со станции: адрес#qr=код → сразу чат, без логина и пароля
                pg.goto("about:blank"); pg.goto(U + "#qr=" + A.qr_code(lo)); pg.wait_for_timeout(2500)
                check("веб: вход по QR открыл чат", pg.is_visible("#chatView"))
                check("веб: код убран из адреса", "qr=" not in pg.url, pg.url)
                pg.screenshot(path="/tmp/shots/app-qr-in.png")
                pg.evaluate("localStorage.clear()"); pg.goto(U); pg.wait_for_timeout(1500)
            pg.screenshot(path=f"/tmp/shots/app-{name}-0.png")
            pg.click("#toLogin")
            pg.fill("input[autocomplete=username], #login, input[name=login]", lo)
            pg.fill("input[type=password]", pw)
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(2500)
            pg.screenshot(path=f"/tmp/shots/app-{name}-1.png")
            box = pg.locator("textarea").first
            box.fill("привет из браузера")
            box.press("Enter")
            pg.wait_for_timeout(4000)
            pg.screenshot(path=f"/tmp/shots/app-{name}-2.png")
            check(f"веб {name}: ответ виден", "Тестовый ответ" in pg.content())
            if True:  # ответ по документам с цитатой и карточка тендера — как это выглядит
                _cid = "f" * 10
                B.CITES[_cid] = "Демо/извещение.pdf"
                B.send(f"app:{OWNER}", "Размер обеспечения заявки — 849 921,22 ₽, это 5% от начальной цены. Внести до окончания подачи заявок.\n\n"
                       "📄 «Размер обеспечения заявки на участие в электронном аукционе: 849921,22 рубля (Восемьсот сорок девять тысяч девятьсот двадцать один рубль 22 копейки)» — ФКР_Москва_извещение_аукцион_КР-2343-8.pdf, стр. 1",
                       B.ikb([[("📄 Открыть документ", "doc:" + _cid)], [("🧠 Подумать глубже", "deep")]]))
                B.send(f"app:{OWNER}", "📋 Извещение о проведении электронного аукциона № КР-002343-17\nФКР_Москва_извещение_аукцион_КР-2343-8.pdf\n"
                       "Предмет: Капитальный ремонт общего имущества в многоквартирном доме\nСтороны: Фонд капитального ремонта многоквартирных домов города Москвы\n"
                       "Объект: ул. Константинова, 1\n\nСуммы:\n• Начальная (максимальная) цена договора — 16 998 424,40 ₽\n"
                       "   «Начальная (максимальная) цена договора: 16998424,40 рубля (Шестнадцать миллионов…)» — стр. 1\n"
                       "• Обеспечение заявки — 849 921,22 ₽\n   «Размер обеспечения заявки на участие в электронном аукционе: 849921,22 рубля» — стр. 1\n"
                       "• Обеспечение исполнения — 30 % с авансом, 10 % без аванса\n   «- 30 % (тридцать процентов) от начальной максимальной цены договора (в том случае, если Генподрядчик претендует на аванс)» — стр. 1\n\n"
                       "Сроки:\n• Окончание подачи заявок — 11.10.2017, 10:00\n   «Дата и время окончания срока подачи заявок: «11» октября 2017 года в 10 ч 00 мин.» — стр. 1\n"
                       "• Аукцион — 19.10.2017\n   «Дата проведения электронного аукциона: «19» октября 2017 года.» — стр. 1\n\n"
                       "Цифры сверены с текстом документа: чего в тексте нет — в карточку не попало.",
                       B.ikb([[("📄 Открыть документ", "doc:" + _cid)]]))
                _db = B._bd_db()
                _db.execute("DELETE FROM scenes WHERE doc LIKE 'Демо-сериал/%'"); _db.execute("DELETE FROM tags WHERE doc LIKE 'Демо-сериал/%'")
                _db.execute("INSERT INTO scenes VALUES (?,?,?,?,?,?,?,?,?)", ("Демо-сериал/Серия 02.docx", 14, "2-14", "НАТ", "ТРАССА. У ПУСТОЙ ЗАПРАВКИ",
                            "УТРО", "ОРЛОВ|МИРОНОВ", "", "2-14. НАТ. ТРАССА. У ПУСТОЙ ЗАПРАВКИ. УТРО. ОРЛОВ, МИРОНОВ (00:45)\n"
                            "Машина подъезжает к пустой заправке. Встаёт возле остова горящего грузовика. Орлов спешит к машине Миронова за рацией."))
                for _t in (("props", "рация Орлова", "ok", "за рацией, жмет на кнопку"), ("vehicles", "сгоревший грузовик", "ok", "остова горящего грузовика"),
                           ("vehicles", "машина Миронова", "ok", "к машине Миронова"), ("sfx", "дым", "ok", "горящего грузовика"),
                           ("notes", "следы протекторов на снегу", "one", "следы протекторов на снегу"), ("extras", "водители", "one", "Внимание всем водителям")):
                    _db.execute("INSERT INTO tags (doc, ord, cat, val, st, quote) VALUES (?,?,?,?,?,?)", ("Демо-сериал/Серия 02.docx", 14, *_t))
                _db.execute("INSERT INTO tagged VALUES (?,?,?)", ("Демо-сериал/Серия 02.docx", 14, "model")); _db.commit(); _db.close()
                _sk = B.scenes_in_answer("Орлов есть в сц. 2-14 и в 9-99.")
                check("сцены: номер из ответа → кнопка карточки", len(_sk) == 1 and _sk[0][2] == "2-14", _sk)
                B.send(f"app:{OWNER}", B.scene_card("Демо-сериал/Серия 02.docx", 14))
                B.send(f"app:{OWNER}", B.series_summary("Демо-сериал/Серия 02.docx"))
                pg.wait_for_timeout(3500)
                check(f"веб {name}: цитата под ответом — блоком", pg.locator(".cite").count() >= 1 and pg.locator(".dcard").count() >= 1)
                pg.evaluate("document.querySelectorAll('.cite')[0].scrollIntoView({block: 'start'})")
                pg.wait_for_timeout(600)
                pg.screenshot(path=f"/tmp/shots/app-{name}-docs1.png")
                pg.evaluate("document.querySelector('.dcard').scrollIntoView({block: 'start'})")
                pg.wait_for_timeout(600)
                pg.screenshot(path=f"/tmp/shots/app-{name}-docs2.png", full_page=False)
                pg.evaluate("document.querySelectorAll('.dcard')[1].scrollIntoView({block: 'start'})")
                pg.wait_for_timeout(600)
                pg.screenshot(path=f"/tmp/shots/app-{name}-scene.png")
                pg.evaluate("document.querySelectorAll('.dcard')[2].scrollIntoView({block: 'start'})")
                pg.wait_for_timeout(600)
                pg.screenshot(path=f"/tmp/shots/app-{name}-series.png")
                B.send(f"app:{OWNER}", "Орлов есть в сц. 2-14.", B.ikb(B.scene_kb([("Демо-сериал/Серия 02.docx", 14, "2-14")])))
                pg.wait_for_timeout(2500)
                pg.locator("button[data-cb^='scn:']").last.click()
                pg.wait_for_timeout(1500)
                check(f"веб {name}: панель сцены открылась", pg.is_visible("#scp") and "2-14" in pg.inner_text("#scpT"), pg.inner_text("#scpB")[:200])
                _n0 = pg.locator(".dcard").count()
                pg.screenshot(path=f"/tmp/shots/app-{name}-scene-panel.png")
                pg.locator("#scpB button.q:not(.miss)").first.click(); pg.wait_for_timeout(700)
                check(f"веб {name}: цитата подсвечена в тексте", pg.locator("#scpText mark.on").count() == 1)
                pg.screenshot(path=f"/tmp/shots/app-{name}-scene-quote.png")
                pg.locator("#scpB button[data-v='1']").first.click(); pg.wait_for_timeout(800)
                check(f"веб {name}: «верно» сохранилось", pg.locator("#scpB .scp-ok").count() >= 1)
                check(f"веб {name}: в чат ничего не добавилось", pg.locator(".dcard").count() == _n0)
                pg.click("#scpX"); pg.wait_for_timeout(300)
                # окно сверки
                _db = B._bd_db()
                _db.execute("DELETE FROM raw WHERE doc='Демо-сериал/Серия 02.docx'")
                _db.execute("INSERT INTO raw VALUES (?,?,?,?,?)", ("Демо-сериал/Серия 02.docx", 14, "A", "hf.co/x/Qwen3.8-27B:IQ3", json.dumps(
                    [{"cat": "props", "item": "рация", "quote": "за рацией"}, {"cat": "vehicles", "item": "грузовик", "quote": "остова горящего грузовика"},
                     {"cat": "extras", "item": "водители", "quote": "Внимание всем водителям"}], ensure_ascii=False)))
                _db.execute("INSERT INTO raw VALUES (?,?,?,?,?)", ("Демо-сериал/Серия 02.docx", 14, "B", "gemma4:12b", json.dumps(
                    [{"cat": "props", "item": "рация Орлова", "quote": "за рацией"}, {"cat": "vehicles", "item": "сгоревший грузовик", "quote": "горящего грузовика"},
                     {"cat": "vehicles", "item": "машина Миронова", "quote": "к машине Миронова"}], ensure_ascii=False)))
                _db.commit(); _db.close()
                pg.goto(U + "work.html"); pg.wait_for_timeout(2500)
                check(f"веб {name}: разбор сценария открылся", pg.locator("#list .sc").count() >= 1 and pg.is_visible("#txt"), pg.inner_text("body")[:200])
                pg.screenshot(path=f"/tmp/shots/app-{name}-work.png", full_page=True)
                check(f"веб {name}: сверка — М1/М2 в таблице", pg.locator(".tbl .yes1").count() >= 2 and pg.locator(".tbl .yes2").count() >= 2)
                pg.evaluate("""() => { const t = document.getElementById('txt'); const w = document.createTreeWalker(t, NodeFilter.SHOW_TEXT); let n;
                    while ((n = w.nextNode())) { const i = n.textContent.indexOf('Машина подъезжает'); if (i >= 0) { const r = document.createRange();
                    r.setStart(n, i); r.setEnd(n, i + 6); const s = getSelection(); s.removeAllRanges(); s.addRange(r); break; } }
                    document.dispatchEvent(new MouseEvent('mouseup')); }""")
                pg.wait_for_timeout(400)
                check(f"веб {name}: «+ Метка» по выделению", pg.locator(".addbtn").count() == 1)
                pg.locator(".addbtn").click(); pg.wait_for_timeout(300)
                pg.select_option("#addCat", "vehicles"); pg.fill("#addVal", "машина группы")
                pg.click("#addForm button[type=submit]"); pg.wait_for_timeout(1500)
                check(f"веб {name}: своя метка добавлена", "машина группы" in pg.inner_text("#right"), pg.inner_text("#right")[:300])
                check(f"веб {name}: спросить Тиберия в окне", pg.is_visible("#askInp"))
                pg.fill("#askInp", "что в этой сцене из транспорта?"); pg.press("#askInp", "Enter"); pg.wait_for_timeout(5000)
                check(f"веб {name}: ответ пришёл в окно", pg.locator("#askLog .am.bot").count() >= 1, pg.inner_text("#askLog")[:300])
                pg.screenshot(path=f"/tmp/shots/app-{name}-work-ask.png")
                pg.click("#queueBtn"); pg.wait_for_timeout(1500)
                check(f"веб {name}: очередь проверки", pg.locator(".queue").count() == 1, pg.inner_text("#mid")[:200])
                pg.screenshot(path=f"/tmp/shots/app-{name}-work-queue.png")
                pg.keyboard.press("y"); pg.wait_for_timeout(1500)
                check(f"веб {name}: сценарий как американка", pg.locator("#txt.script .ln.hd").count() == 1 and pg.locator("#txt .ln").count() >= 2, pg.inner_html("#txt")[:300])
                _gid = pg.evaluate("() => (S.scene.tags.find(t => t.span && !t.bad) || {}).id")
                pg.locator(f"#right button.go[data-go='{_gid}']").click(); pg.wait_for_timeout(600)
                check(f"веб {name}: клик по метке — цитата в тексте", pg.locator("#txt mark.on").count() >= 1)
                pg.locator("#right button[data-edit]").first.click(); pg.wait_for_timeout(300)
                pg.fill("#addVal", "рация Орлова"); pg.fill("#addOwner", "Орлов"); pg.click("#addGo"); pg.wait_for_timeout(1500)
                check(f"веб {name}: метка изменена, чей — виден", "рация Орлова" in pg.inner_text("#right") and "чей: Орлов" in pg.inner_text("#right"), pg.inner_text("#right")[:300])
                pg.locator("#right button[data-track]").first.click(); pg.wait_for_timeout(1500)
                check(f"веб {name}: континьюити предмета", pg.locator(".trk-list button").count() >= 1 and pg.is_visible("#rtabs button[data-r=track]"), pg.inner_text("#right")[:300])
                pg.screenshot(path=f"/tmp/shots/app-{name}-work-track.png")
                pg.click("#rtabs button[data-r=scene]"); pg.wait_for_timeout(500)
                _nt = pg.locator("#right button[data-del]").count()
                pg.once("dialog", lambda d: d.accept())
                pg.locator("#right button[data-del]").last.click(); pg.wait_for_timeout(1500)
                check(f"веб {name}: метка удалена", pg.locator("#right button[data-del]").count() == _nt - 1, f"{_nt} → {pg.locator('#right button[data-del]').count()}")
                for v_ in ("chars", "items", "places", "days", "graph"):
                    pg.click(f"#side button[data-v={v_}]"); pg.wait_for_timeout(1200)
                    check(f"веб {name}: раздел {v_}", pg.is_visible("#v-other") and pg.locator("#v-other h2").count() == 1 and "Собираю" not in pg.inner_text("#v-other"), pg.inner_text("#v-other")[:200])
                    pg.screenshot(path=f"/tmp/shots/app-{name}-work-{v_}.png")
                pg.click("#side button[data-v=chars]"); pg.wait_for_timeout(800)
                pg.locator("#v-other .sch button").first.click(); pg.wait_for_timeout(1500)
                check(f"веб {name}: из раздела — в сцену", pg.is_visible("#checkView") and pg.locator("#txt").count() == 1)
                pg.goto(U); pg.wait_for_timeout(2500)
                check(f"веб {name}: в шапке чата — переключатель «Разбор сценария»", pg.is_visible("#workBtn"))
                _box = pg.locator("textarea").first
                _box.fill("в каких сценах рация?"); _box.press("Enter"); pg.wait_for_timeout(5000)
                check(f"веб {name}: Тиберий предлагает разбор сценария", pg.locator("button[data-cb^='work:']").count() >= 1)
                pg.locator("button[data-cb^='work:']").last.click(); pg.wait_for_timeout(2500)
                check(f"веб {name}: по кнопке — разбор сценария", "work.html" in pg.url and pg.locator("#list").count() == 1, pg.url)
                pg.goto(U); pg.wait_for_timeout(2500)
                _now = time.time()
                _fl = lambda nm, st, why, v, gpu, vram, custom, h, errs=0, chk=(): {"id": os.urandom(6).hex(), "status": st, "why": why, "last_h": h, "name": nm, "version": v,
                    "gpu": gpu, "vram_gb": vram, "ram_gb": 32, "disk_free_gb": 210, "errors_24h": errs, "kb_files": 48, "users": 5, "uptime_h": 30.5,
                    "models": ["gemma4:12b", "qwen3.5:9b", "bge-m3:latest"], "checks": [list(c) for c in chk] or [["ok", "Ollama работает, моделей: 3"], ["ok", "голос: синтез и распознавание на месте"]],
                    "profile": {"custom": custom, "modules": {"scenes": True, "docs": True, "draw": False, "search": False}}}
                _demo = {"now": _now, "latest": B.CODE_VERSION, "installs": [
                    _fl("Ассистент Соколов", "green", "всё в порядке", B.CODE_VERSION, "NVIDIA GeForce RTX 5060 Ti", 16, True, 2.1),
                    _fl("Стройфирма", "warn", "голос: whisper-server не поднимается", B.CODE_VERSION, "NVIDIA GeForce RTX 4070", 12, True, 5.0,
                        chk=(("ok", "Ollama работает, моделей: 3"), ("bad", "голос: whisper-server не поднимается"))),
                    _fl("Рентал", "red", "молчит 31 ч", "1.4.66", "NVIDIA GeForce RTX 3090", 24, False, 31.0),
                    _fl("Студия звука", "green", "всё в порядке", B.CODE_VERSION, "NVIDIA GeForce RTX 5070", 12, False, 0.6)]}
                _fd = getattr(B, "fleet_data", None)
                B.fleet_data = lambda: _demo
                B.send(f"app:{OWNER}", "🛰 Клиенты: 4", B.ikb([[("🗺 Схема клиентов", "fleet:map")]]))
                pg.wait_for_timeout(2500)
                pg.locator("button[data-cb='fleet:map']").last.click()
                pg.wait_for_timeout(1500)
                check(f"веб {name}: схема клиентов открылась", pg.is_visible("#fleet") and pg.locator(".fl-map .nd").count() == 4, pg.inner_text("#fleetBody")[:200])
                check(f"веб {name}: сначала показан тот, кто молчит", "Рентал" in pg.inner_text(".fl-card h3"))
                pg.screenshot(path=f"/tmp/shots/app-{name}-fleet.png")
                pg.locator(".fl-map .nd").nth(1).click(); pg.wait_for_timeout(500)
                check(f"веб {name}: выбор клиента", "Стройфирма" in pg.inner_text(".fl-card h3"))
                pg.screenshot(path=f"/tmp/shots/app-{name}-fleet2.png")
                pg.click("#fleetX"); pg.wait_for_timeout(300)
                if _fd:
                    B.fleet_data = _fd
                # приборы: экран из меню, цифры обновляются сами после ответа, карточка для скрина — PNG
                B.STATS.reset()
                B.STATS.HW.update(t=time.time() + 3600, d={"name": "RTX 5070 Ti Laptop GPU", "util": 87.0, "temp": 64.0, "vram_used_gb": 11.6,
                                                         "vram_total_gb": 11.9, "power_w": 92.4, "ram_used_gb": 21.3, "ram_total_gb": 31.6})
                pg.click("#menuBtn"); pg.wait_for_timeout(400)
                check(f"веб {name}: в меню хозяина — «Приборы»", pg.is_visible("#sheetStats"))
                pg.click("#sheetStats"); pg.wait_for_timeout(1200)
                check(f"веб {name}: приборы открылись, замеров пока нет", pg.is_visible("#pribory") and "Замеров пока нет" in pg.inner_text("#prbBody"), pg.inner_text("#prbBody")[:200])
                check(f"веб {name}: видеокарта и память на экране", "RTX 5070 Ti Laptop GPU" in pg.inner_text("#prbBody") and "11.6 / 11.9" in pg.inner_text("#prbBody"))
                check(f"веб {name}: рисовалка — состояние и причина", "рисовалка (comfyui)" in pg.inner_text("#prbBody").lower() and "Состояние" in pg.inner_text("#prbBody"),
                      pg.inner_text("#prbBody")[-300:])
                pg.eval_on_selector("#prbBody", "e => { e.scrollTop = e.scrollHeight; }"); pg.wait_for_timeout(200)
                pg.screenshot(path=f"/tmp/shots/app-{name}-pribory-comfy.png")
                pg.eval_on_selector("#prbBody", "e => { e.scrollTop = 0; }")
                threading.Thread(target=B.ollama_chat, args=([{"role": "user", "content": "расскажи про кота в скафандре"}],),  # ответ основной модели, как из чата
                                 kwargs={"on_text": lambda t, th: None}, daemon=True).start()
                for _ in range(120):  # очередь чата могла быть занята прошлыми проверками
                    pg.wait_for_timeout(500)
                    if pg.inner_text("#prbGen") != "—":
                        break
                check(f"веб {name}: после ответа цифры обновились сами (= цифры Ollama)", pg.inner_text("#prbGen") == "20.0" and pg.inner_text("#prbPrompt") == "600",
                      (pg.inner_text("#prbGen"), pg.inner_text("#prbPrompt"), B.STATS.COUNT[0], str(B.STATS.last())[:200]))
                _t0 = time.time() - 200
                for i, (e_, tps) in enumerate([("ollama", 74.8), ("ollama", 71.2), ("llama.cpp", 5.1), ("llama.cpp", 4.9), ("llama.cpp", 38.6), ("llama.cpp", 41.2),
                                               ("llama.cpp", 43.9), ("ollama", 76.5), ("llama.cpp", 44.7), ("llama.cpp", 46.3), ("llama.cpp", 45.1), ("llama.cpp", 47.8)]):
                    if e_ == "llama.cpp":
                        B.STATS.record(e_, {"model": "Qwen4-35B-A3B", "timings": {"predicted_per_second": tps, "predicted_n": 300, "prompt_per_second": 612.4,
                                                                                 "prompt_n": 1800, "prompt_ms": 2939}}, _t0 + i, _t0 + i + 1.4, ctx=32768, stream=True)
                    else:
                        B.STATS.record(e_, {"eval_count": 300, "eval_duration": int(300 / tps * 1e9), "prompt_eval_count": 1800, "prompt_eval_duration": 900_000_000},
                                       _t0 + i, _t0 + i + 0.9, model="gemma4:12b", ctx=12288, stream=True)
                pg.wait_for_timeout(3800)
                check(f"веб {name}: последний ответ Qwen4 — цифры и график", pg.inner_text("#prbGen") == "47.8" and pg.inner_text("#prbTtft") == "1.4"
                      and pg.locator(".prb-chart circle").count() == len(B.STATS.history()), (pg.inner_text("#prbGen"), pg.locator(".prb-chart circle").count()))
                pg.screenshot(path=f"/tmp/shots/app-{name}-pribory.png")
                # окно едет за шапку (мышь на столе, палец на телефоне), кнопки не тащат, за край не уезжает
                _vw, _vh = pg.viewport_size["width"], pg.viewport_size["height"]
                _home = pg.locator("#pribory .fl-in").bounding_box()
                def _slide(x0, y0, x1, y1, touch):
                    if not touch:
                        pg.mouse.move(x0, y0); pg.mouse.down()
                        pg.mouse.move(x1, y1, steps=12); pg.mouse.up()
                        return
                    s = pg.context.new_cdp_session(pg)
                    s.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y0, "id": 1}]})
                    for i in range(1, 11):
                        s.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * i / 10, "y": y0 + (y1 - y0) * i / 10, "id": 1}]})
                    s.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": [{"x": x1, "y": y1, "id": 1}]})
                _touch = name == "phone"
                _rb = pg.locator("#prbR").bounding_box()
                _slide(_rb["x"] + _rb["width"] / 2, _rb["y"] + _rb["height"] / 2, _rb["x"] + _rb["width"] / 2 + 90, _rb["y"] + _rb["height"] / 2 + 50, _touch)
                pg.wait_for_timeout(80)
                _still = pg.locator("#pribory .fl-in").bounding_box()
                check(f"веб {name}: ↻ не тащит окно", abs(_still["x"] - _home["x"]) < 2 and abs(_still["y"] - _home["y"]) < 2, (_home, _still))
                _hb = pg.locator("#pribory .fl-head").bounding_box()
                _hx, _hy = _hb["x"] + 28, _hb["y"] + _hb["height"] / 2
                _slide(_hx, _hy, _hx + 420, _hy + 320, _touch)
                pg.wait_for_timeout(80)
                _moved = pg.locator("#pribory .fl-in").bounding_box()
                _inside = lambda b: b["x"] >= -1 and b["y"] >= -1 and b["x"] + b["width"] <= _vw + 1 and b["y"] + b["height"] <= _vh + 1
                check(f"веб {name}: окно сдвинулось за шапку", abs(_moved["x"] - _home["x"]) > 4 or abs(_moved["y"] - _home["y"]) > 4, (_home, _moved))
                check(f"веб {name}: после сдвига окно внутри экрана", _inside(_moved), _moved)
                check(f"веб {name}: упёрлось в правый и нижний край, не дальше",
                      abs(_moved["x"] + _moved["width"] - _vw) <= 2 and abs(_moved["y"] + _moved["height"] - _vh) <= 2, _moved)
                if name == "desk":
                    check(f"веб {name}: на широком экране шапка уезжает заметно вбок", _moved["x"] - _home["x"] > 40, (_home, _moved))
                pg.screenshot(path=f"/tmp/shots/app-{name}-pribory-drag.png")
                _hb = pg.locator("#pribory .fl-head").bounding_box()
                _hx, _hy = _hb["x"] + 28, _hb["y"] + _hb["height"] / 2
                _slide(_hx, _hy, _hx - 2000, _hy - 2000, _touch)
                pg.wait_for_timeout(80)
                _corner = pg.locator("#pribory .fl-in").bounding_box()
                check(f"веб {name}: к левому верхнему краю и не за него", _inside(_corner) and _corner["x"] <= 1 and _corner["y"] <= 1, _corner)
                pg.click("#prbR"); pg.wait_for_timeout(400)
                _held = pg.locator("#pribory .fl-in").bounding_box()
                check(f"веб {name}: ↻ после перетаскивания обновляет и не возвращает окно",
                      pg.inner_text("#prbGen") == "47.8" and abs(_held["x"] - _corner["x"]) < 2 and abs(_held["y"] - _corner["y"]) < 2,
                      (pg.inner_text("#prbGen"), _corner, _held))
                check(f"веб {name}: цифры и график после перетаскивания те же",
                      pg.inner_text("#prbGen") == "47.8" and pg.locator(".prb-chart circle").count() == len(B.STATS.history()))
                print(f"приборы {name}: {_home['x']:.0f},{_home['y']:.0f} {_home['width']:.0f}×{_home['height']:.0f} → {_moved['x']:.0f},{_moved['y']:.0f} → угол {_corner['x']:.0f},{_corner['y']:.0f}")
                pg.click("#prbCardBtn"); pg.wait_for_timeout(2500)
                _src = pg.get_attribute("#prbCardImg", "src") or ""
                _png = base64.b64decode(_src.split(",", 1)[1]) if _src.startswith("data:image/png;base64,") else b""
                if _png:
                    open(f"/tmp/shots/pribory-card-{name}.png", "wb").write(_png)
                check(f"веб {name}: карточка для скрина — PNG 1080×1350 одним нажатием", pg.is_visible("#prbCard") and _png[:4] == b"\x89PNG"
                      and _png[16:24] == (1080).to_bytes(4, "big") + (1350).to_bytes(4, "big") and len(_png) > 30000, (len(_png), _png[16:24]))
                check(f"веб {name}: «Скачать PNG» — та же картинка", pg.get_attribute("#prbDl", "href") == _src and pg.get_attribute("#prbDl", "download") == "tiberius-pribory.png")
                pg.click("#prbCardX"); pg.click("#prbX"); pg.wait_for_timeout(300)
                check(f"веб {name}: приборы закрылись", not pg.is_visible("#pribory"))
                pg.click("#menuBtn"); pg.wait_for_timeout(400)
                pg.click("#sheetStats"); pg.wait_for_timeout(700)
                _again = pg.locator("#pribory .fl-in").bounding_box()
                check(f"веб {name}: снова открылись там же",
                      abs(_again["x"] - _home["x"]) < 2 and abs(_again["y"] - _home["y"]) < 2
                      and abs(_again["width"] - _home["width"]) < 2 and abs(_again["height"] - _home["height"]) < 2,
                      (_home, _again))
                pg.click("#prbX"); pg.wait_for_timeout(200)
                check(f"веб {name}: ✕ после перетаскивания закрывает", not pg.is_visible("#pribory"))
            if name == "phone":  # голосовой режим: шар открылся и слушает, ответ звучит, потом снова слушает
                check("веб: шар спрятан (TALK_UI выключен)", not pg.is_visible("#talkBtn"))
                pg.evaluate("document.getElementById('talkBtn').hidden = false")  # код шара оставлен — проверяем, что он жив
                pg.click("#talkBtn"); pg.wait_for_timeout(1500)
                check("веб: разговор открылся", pg.is_visible("#talk") and pg.inner_text("#talkSt") == "Слушаю", pg.inner_text("#talkSt"))
                pg.screenshot(path="/tmp/shots/app-talk-listen.png")
                _wav("/tmp/tone.wav", 1.2, 220)
                _tts = B.tts
                B.tts = lambda text, fmt="ogg": open("/tmp/tone.wav", "rb").read()
                threading.Thread(target=B.talk_say, args=(f"app:{OWNER}", "Готово. Это проверка голоса."), daemon=True).start()
                seen = set()
                for _ in range(40):
                    pg.wait_for_timeout(250); seen.add(pg.inner_text("#talkSt"))
                    if "Говорю" in seen and pg.inner_text("#talkSt") == "Слушаю":
                        break
                B.tts = _tts
                check("веб: ответ прозвучал и шар снова слушает", "Говорю" in seen and pg.inner_text("#talkSt") == "Слушаю", seen)
                pg.click("#talkPause"); pg.wait_for_timeout(300)
                check("веб: пауза", "Пауза" in pg.inner_text("#talkSt"))
                pg.click("#talkX"); pg.wait_for_timeout(400)
                check("веб: разговор закрылся", not pg.is_visible("#talk"))
        except Exception as e:
            check(f"веб {name}: сценарий прошёл", False, str(e)[:200])
        check(f"веб {name}: без JS-ошибок", not jserr, jserr[:3])
    br.close()
print("\nошибки бота:", ERR)
print("ПРОВАЛОВ:", len(PROBLEMS), PROBLEMS)
os._exit(0)
