# Запасной путь моделей: GGUF с Hugging Face (или зеркала) → импорт в Ollama → модель отвечает, умеет инструменты и JSON.
# Ставится под тестовым именем и удаляется в конце. Аргументы: tag=gemma4:e4b (какую модель из каталога). Итог — test_gguf.md.
import hashlib, json, os, sys, time, urllib.request
import bot
a = dict(x.split("=", 1) for x in sys.argv[1:] if "=" in x)
TAG = a.get("tag", "gemma4:e4b")
TEST = "tgguf-" + TAG.replace(":", "-") + ":test"
L = []


def say(s):
    L.append(s)
    print(s, flush=True)
    open(os.path.join(bot.HERE, "test_gguf.md"), "w", encoding="utf-8").write(f"# Импорт GGUF: {TAG}\n\n" + "\n".join("- " + x for x in L) + "\n")


def chat(model, messages, **kw):
    body = {"model": model, "stream": False, "think": False, "messages": messages, "options": {"num_ctx": 8192, "temperature": 0}}
    body.update(kw)
    t = time.time()
    r = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/chat", body, timeout=900)
    return r, time.time() - t


g = bot.catalog_gguf(TAG)
if not g:
    say(f"в каталоге нет GGUF для {TAG}")
    sys.exit(0)
os.makedirs(bot.MODELS_IMPORT, exist_ok=True)
dst = os.path.join(bot.MODELS_IMPORT, g["url"].rsplit("/", 1)[-1])
try:
    if not os.path.exists(dst):
        for host in ("https://huggingface.co", "https://hf-mirror.com"):
            url = g["url"].replace("https://huggingface.co", host, 1)
            t = time.time()
            try:
                bot.fetch_big(url, dst, g.get("sha256"))
                say(f"скачал с {host} (с докачкой): {os.path.getsize(dst) / 1e9:.2f} ГБ за {(time.time() - t) / 60:.0f} мин")
                break
            except Exception as e:
                say(f"{host} не отдал: {e!r}"[:300])
    if not os.path.exists(dst):
        say("файл не скачался ни с одного адреса")
        sys.exit(0)
    h = hashlib.sha256()
    with open(dst, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    say(f"sha256 {'совпадает с каталогом' if h.hexdigest() == g.get('sha256') else 'НЕ СОВПАДАЕТ: ' + h.hexdigest()}")
    t = time.time()
    say(f"импорт как {TEST}: {bot.ollama_import(TEST, dst)} за {time.time() - t:.0f} с")
    bot.GPU["img"] = True
    bot.free_comfy()
    bot.free_llm()
    show = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/show", {"model": TEST}, timeout=60)
    tmpl = show.get("template") or ""
    say(f"умеет: {show.get('capabilities')}; шаблон чата: {len(tmpl)} символов" + (" — ПУСТОЙ" if not tmpl.strip() else ""))
    have = [m["name"] for m in bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/tags", timeout=20).get("models", [])]
    ref = TAG if TAG in have else None
    for model in [TEST] + ([ref] if ref else []):
        who = "импорт" if model == TEST else "реестр"
        r, dt = chat(model, [{"role": "user", "content": "Ответь одним предложением по-русски: сколько будет 17 умножить на 23?"}])
        txt = r.get("message", {}).get("content", "")
        ok = "391" in txt
        say(f"[{who}] простой ответ за {dt:.0f} с {'✅' if ok else '❌'}: {txt[:160]!r}")
        tools = [{"type": "function", "function": {"name": "script_scenes", "description": "Список сцен сценария по персонажу",
                  "parameters": {"type": "object", "properties": {"character": {"type": "string"}}, "required": ["character"]}}}]
        r, dt = chat(model, [{"role": "user", "content": "В каких сценах есть Маша? Используй инструмент."}], tools=tools)
        calls = r.get("message", {}).get("tool_calls") or []
        say(f"[{who}] вызов инструмента за {dt:.0f} с {'✅ ' + json.dumps(calls[0]['function'], ensure_ascii=False)[:120] if calls else '❌ не вызвал: ' + repr(r.get('message', {}).get('content', ''))[:160]}")
        sch = {"type": "object", "properties": {"город": {"type": "string"}, "год": {"type": "integer"}}, "required": ["город", "год"]}
        r, dt = chat(model, [{"role": "user", "content": "Город и год основания Санкт-Петербурга."}], format=sch)
        txt = r.get("message", {}).get("content", "")
        try:
            j = json.loads(txt)
            say(f"[{who}] JSON по схеме за {dt:.0f} с {'✅' if j.get('год') == 1703 else '⚠️'}: {txt[:120]}")
        except Exception:
            say(f"[{who}] JSON по схеме ❌: {txt[:160]!r}")
    if not ref:
        say(f"{TAG} из реестра на этом компьютере нет — сравнить не с чем")
except Exception as e:
    body = ""
    try:
        body = e.read().decode("utf-8", "replace")[:400]
    except Exception:
        pass
    say(f"ошибка: {e!r} {body}")
finally:
    try:
        bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/delete", {"model": TEST}, timeout=60, method="DELETE")
        say(f"тестовую модель {TEST} удалил")
    except TypeError:
        try:
            req = urllib.request.Request(f"{bot.OLLAMA}/api/delete", data=json.dumps({"model": TEST}).encode(), method="DELETE",
                                         headers={"Content-Type": "application/json"})
            bot.LOCAL.open(req, timeout=60).read()
            say(f"тестовую модель {TEST} удалил")
        except Exception as e:
            say(f"тестовую модель не удалил: {e!r}")
    except Exception as e:
        say(f"тестовую модель не удалил: {e!r}")
    if os.path.exists(dst) and a.get("keep") != "1":
        os.remove(dst)
        say("файл GGUF удалил")
