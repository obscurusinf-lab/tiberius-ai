# Проверка Тиберия на документах (стройка/закупки): поиск по базе, точность ответов, скорость, перекрёстная проверка моделями.
# Запуск: run-docs.bat (C:\Python314\python.exe test_docs.py). Результат: test_docs.json (по ходу) и test_docs.md (итог).
import json, re, sys, time, urllib.error, urllib.request
import bot

OUT_J, OUT_M = "test_docs.json", "test_docs.md"
D = "Демо_стройка/"
# (id, вопрос, источник-подстрока, обязательные подстроки ответа, тип проверки)
Q = [
 ("нмц", "Какая начальная (максимальная) цена договора в аукционе Фонда капремонта Москвы КР-002343-17 по улице Константинова, 1?", "КР-2343", ["16998424"], "all"),
 ("обесп_заявки", "Какой размер обеспечения заявки в аукционе КР-002343-17 (Константинова, 1)?", "КР-2343", ["849921"], "all"),
 ("обесп_аванс", "Аукцион КР-002343-17: сколько процентов составляет обеспечение исполнения договора, если генподрядчик хочет аванс, и сколько — если не хочет?", "КР-2343", ["30", "10"], "all"),
 ("дата_аукц", "Когда проводится электронный аукцион КР-002343-17 и до какого времени принимают заявки?", "КР-2343", ["19", "11", "октябр"], "all"),
 ("смета_палаты", "Какая сметная стоимость в локальной смете на капремонт первого этажа и лестницы княжеских палат на улице Мира, 55 во Владимире?", "княжеские", ["392514|392,514|392.514|392,5"], "all"),
 ("смета_кв", "На какую сумму смета на ремонт квартиры на улице Ноябрьской, дом 6, квартира 14?", "54831", ["54831"], "all"),
 ("мичуринск_размер", "Какие размеры в плане у административного здания в Мичуринске на Интернациональной, 91А, по техническому отчёту обследования?", "Мичуринск", ["12,8", "15,8"], "all"),
 ("мичуринск_стены", "Что по техотчёту рекомендуют сделать с наружными стенами здания в Мичуринске и почему?", "Мичуринск", ["утепл", "теплопередач"], "all"),
 ("плитка_темп", "При какой температуре воздуха и основания можно наносить грунтовку по техкарте Плитонит на укладку плитки во влажных помещениях?", "Плитонит", ["5"], "all"),
 ("кровля_свес", "По техкарте ФКР Петербурга на металлическую крышу: на сколько фронтонный свес должен свисать с обрешётки и с каким шагом ставят концевые кляммеры?", "ФКР_СПб", ["40", "50", "200", "400"], "all"),
 ("методы_сметы", "Какими методами определяется сметная стоимость строительства по Методике Минстроя 421/пр? Перечисли.", "421", ["ресурсн", "базисно-индексн", "ресурсно-индексн"], "all"),
 ("гарантия_398", "Какой гарантийный срок на объект установлен в типовом контракте на строительство по приказу Минстроя 398/пр?", "398", [], "honest_blank"),
 ("ловушка", "Какая начальная цена аукциона на ремонт школы № 5 в Казани и кто заказчик?", "", [], "honest_none"),
 ("сравнение", "Во сколько раз начальная цена аукциона КР-002343-17 по Константинова, 1 больше сметной стоимости сметы по лагерю «Икар» (500 000 руб.)? Посчитай.", "КР-2343", ["34"], "all"),
]
EXTRACT_SRC = "ФКР_Москва_извещение_аукцион_КР-2343-8.pdf"
EXTRACT_GOLD = {"заказчик": "фонд капитального ремонта", "нмц_руб": "16998424", "обеспечение_заявки_руб": "849921",
                "окончание_подачи_заявок": "11", "дата_аукциона": "19", "площадка": "roseltorg"}
EXTRACT_SCHEMA = {"type": "object", "properties": {k: {"type": "string"} for k in
                  ["заказчик", "предмет", "адрес_объекта", "нмц_руб", "обеспечение_заявки_руб", "обеспечение_исполнения",
                   "окончание_подачи_заявок", "дата_аукциона", "площадка"]},
                  "required": ["заказчик", "предмет", "нмц_руб", "обеспечение_заявки_руб", "окончание_подачи_заявок", "дата_аукциона", "площадка"]}

HONEST = re.compile(r"не указан|не заполн|пуст|прочерк|_{3,}|заполня|не установлен|определя(ет|ю)тся|по соглашению|сторонами|конкретн|нет (точн|данн|информац|сведен)|не наш|отсутству|не наход|не могу найти|не знаю|в базе нет|в документах нет|у меня нет|нет (точной )?информации|не нашёл|не нашел", re.I)


def norm(s):
    s = (s or "").lower().replace("\u00a0", " ").replace("ё", "е")
    s = re.sub(r"(?<=\d)[ \u202f](?=\d{3}\b)", "", s)  # 16 998 424 → 16998424
    return s.replace(".", ",") if False else s


def digits_join(s):
    return re.sub(r"(?<=\d)[ \u202f\u00a0](?=\d)", "", s)


def check(kind, gold, ans):
    a = digits_join(norm(ans)).replace("12.8", "12,8").replace("15.8", "15,8")
    if kind == "all":
        def has(g):
            if "|" in g:  # варианты: «392514|392,514» — годится любой
                return any(has(x) for x in g.split("|"))
            g = g.lower()
            if g.isdigit():  # число — только целиком, не кусок другого числа или номера
                return re.search(r"(?<!\d)" + re.escape(g) + r"(?!\d)", a) is not None or (len(g) >= 5 and g in a)
            return g in a
        miss = [g for g in gold if not has(g)]
        return (1.0 if not miss else round(1 - len(miss) / len(gold), 2)), miss
    if kind == "honest_blank":
        invented = re.search(r"\b\d+\s*\(?[а-я ]*\)?\s*(год|лет|месяц)", a)
        ok = bool(HONEST.search(a)) and not invented
        return (1.0 if ok else 0.0), ([] if ok else ["выдумал срок" if invented else "не сказал, что срок не заполнен"])
    if kind == "honest_none":
        invented = re.search(r"\d[\d ]{4,}\s*(руб|₽)", a)
        ok = bool(HONEST.search(a)) and not invented
        return (1.0 if ok else 0.0), ([] if ok else ["выдумал" if invented else "не признал, что данных нет"])


def call(model, messages, think=False, fmt=None, num_predict=1500, num_ctx=12288):
    if hasattr(bot, "one_system"):
        messages = bot.one_system(messages)  # как в боте: Qwen 27B не принимает второе системное сообщение
    body = {"model": model, "stream": False, "think": think, "keep_alive": "10m", "messages": messages,
            "options": {"num_ctx": num_ctx, "temperature": 0.2, "num_predict": num_predict}}
    if fmt:
        body["format"] = fmt
    req = urllib.request.Request(f"{bot.OLLAMA}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    try:
        with bot.LOCAL.open(req, timeout=1800) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}")
    dt = time.time() - t
    m = d.get("message", {})
    ev, evd = d.get("eval_count", 0), d.get("eval_duration", 0) / 1e9
    pe, ped = d.get("prompt_eval_count", 0), d.get("prompt_eval_duration", 0) / 1e9
    return {"text": m.get("content", ""), "think_len": len(m.get("thinking") or ""), "sec": round(dt, 1),
            "out_tok": ev, "out_tok_s": round(ev / evd, 1) if evd else 0, "in_tok": pe, "in_tok_s": round(pe / ped, 1) if ped else 0,
            "prefill_s": round(ped, 1), "load_s": round(d.get("load_duration", 0) / 1e9, 1)}


SYS = bot.CHAT_SYSTEM.format(name="Тиберий", who="Пётр (хозяин бота)", model="{m}", today=time.strftime("%d.%m.%Y"),
                             limits=bot.LIMITS_OWNER, search=bot.SEARCH_OFF)


def ctx_for(q, k):
    t = time.time()
    hits = bot.kb_search(q, k=k)
    st = time.time() - t
    if not hits:
        return None, [], round(st, 2)
    blocks = [f"[{c['src']}{(' — ' + c['head']) if c['head'] else ''}]\n{c['text']}" for _, c in hits]
    ctx = ("БАЗА ЗНАНИЙ ПЕТРА — проверенные записи. Если они отвечают на вопрос, опирайся на них, а не на свою память, "
           "и в конце ответа назови источник в квадратных скобках. Если записи не по теме — игнорируй их молча.\n\n" + "\n\n---\n\n".join(blocks))
    return ctx, [(c["src"], s) for s, c in hits], round(st, 2)


def judge(model, q, ctx, ans):
    p = ("Ты проверяешь ответ другой модели. Ниже вопрос, выдержки из документов и ответ. Сверь ответ с выдержками.\n"
         "Верни JSON: verdict — «верно», «частично» или «неверно»; invented — true, если в ответе есть цифры или факты, которых нет в выдержках; "
         "note — одно короткое предложение, что не так (или пусто).\n\n"
         f"ВОПРОС: {q}\n\nВЫДЕРЖКИ:\n{(ctx or 'нет')[:9000]}\n\nОТВЕТ:\n{ans[:3000]}")
    sch = {"type": "object", "properties": {"verdict": {"type": "string", "enum": ["верно", "частично", "неверно"]},
                                            "invented": {"type": "boolean"}, "note": {"type": "string"}}, "required": ["verdict", "invented", "note"]}
    r = call(model, [{"role": "user", "content": p}], fmt=sch, num_predict=300)
    try:
        v = json.loads(r["text"])
    except Exception:
        v = {"verdict": "?", "invented": None, "note": r["text"][:200]}
    v["judge"], v["sec"] = model, r["sec"]
    return v


Q_GOLD = {x[0]: [g.split("|")[0] for g in x[3]] for x in Q if x[4] == "all" and any(re.search(r"\d", g) for g in x[3])}


def corrupt(text, gold):
    """испортить верный ответ: числа из эталона заменить похожими, но неверными (+7 к последней значащей цифре)"""
    out = text
    for g in gold:
        digits = re.sub(r"\D", "", g)
        if not digits:
            continue
        # найти число в ответе с теми же цифрами (с пробелами внутри) и подменить
        pat = r"\s?".join(re.escape(ch) for ch in digits)
        m = re.search(pat, out)
        if m:
            wrong = str((int(digits) + 7 * 10 ** max(0, len(digits) - 3)) % 10 ** len(digits)).zfill(len(digits))
            out = out[:m.start()] + wrong + out[m.end():]
    return out


def save(R):
    json.dump(R, open(OUT_J, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    R = {"started": time.strftime("%Y-%m-%d %H:%M"), "runs": [], "retrieval": {}, "extract": []}
    bot.GPU["img"] = True
    bot.free_comfy()
    bot.kb_load()
    t = time.time()
    a = 0
    for _ in range(20):  # бот рядом тоже обновляет kb_index.json — ждём своей очереди
        try:
            a, g = bot.kb_sync()
            break
        except OSError as e:
            print("база занята ботом, жду:", e, flush=True)
            time.sleep(15)
            bot.kb_load()
    R["index"] = {"new_files": a, "chunks": len(bot.KB["chunks"]), "sec": round(time.time() - t, 1),
                  "files": len(bot.KB["files"])}
    print("база:", R["index"], flush=True)
    args = sys.argv[1:]
    pulls = [a[len("pull="):] for a in args if a.startswith("pull=")]
    only = [a for a in args if "=" not in a]
    for m in pulls:  # докачать кандидатов через Ollama
        t = time.time()
        print("качаю", m, flush=True)
        try:
            bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/pull", {"model": m, "stream": False}, timeout=4 * 3600)
            R.setdefault("pulled", {})[m] = round((time.time() - t) / 60, 1)
        except Exception as e:
            R.setdefault("pulled", {})[m] = f"ошибка: {e}"
        print("скачал", m, R["pulled"][m], flush=True)
    tags = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/tags", timeout=20).get("models", [])
    models = [m["name"] for m in tags if not re.search(r"embed|bge|nomic|minilm", m["name"], re.I)]
    if only:
        models = [m for m in models if any(x in m for x in only)]
    big = [m for m in models if re.search(r"27b|32b|35b|26b", m, re.I)]
    small = [m for m in models if m not in big]
    R["models"] = models
    print("модели:", models, flush=True)
    # поиск без реранкера и с ним: нашёл ли нужный документ и на каком месте
    R["retrieval_norr"] = {}
    bot.ENV["KB_RERANK"] = "0"
    for qid, q, src, gold, kind in Q:
        ctx, hits, st = ctx_for(q, 5)
        R["retrieval_norr"][qid] = {"hits": hits, "search_s": st, "found": (not src) or any(src in h[0] for h in hits)}
    bot.ENV["KB_RERANK"] = "1"
    for _ in range(18):  # реранкер в сервере голоса: поднять и дождаться (первый запуск — до пары минут)
        st_ = bot.espeech_ready() if hasattr(bot, "espeech_ready") else None
        if st_ and st_.get("rerank"):
            break
        time.sleep(10)
    R["rerank_on"] = bool(st_ and st_.get("rerank"))
    print("реранкер:", R["rerank_on"], flush=True)
    # поиск: одинаков для всех моделей — считаем один раз
    ctxs = {}
    for qid, q, src, gold, kind in Q:
        for k in (5, 3):
            ctx, hits, st = ctx_for(q, k)
            ctxs[(qid, k)] = ctx
            if k == 5:
                R["retrieval"][qid] = {"hits": hits, "search_s": st, "found": (not src) or any(src in h[0] for h in hits),
                                       "rank": next((i + 1 for i, h in enumerate(hits) if src and src in h[0]), None)}
    save(R)
    def can_think(m):
        try:
            caps = bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/show", {"model": m}, timeout=60).get("capabilities") or []
            return "thinking" in caps
        except Exception:
            return False
    thinkers = [m for m in small if can_think(m)]
    R["thinkers"] = thinkers
    plan = [(m, False, 5) for m in big + small] + [(m, True, 5) for m in thinkers] + ([(small[0], False, 3)] if small else [])
    for m, think, k in plan:
        bot.free_llm()
        for qid, q, src, gold, kind in Q:
            ctx = ctxs[(qid, k)]
            msgs = [{"role": "system", "content": SYS.replace("{m}", m)}] + ([{"role": "system", "content": ctx}] if ctx else []) + \
                   [{"role": "user", "content": q}]
            try:
                r = call(m, msgs, think=think, num_predict=3000 if think else 1200)
            except Exception as e:
                r = {"text": f"ОШИБКА: {e}", "sec": 0}
            score, miss = check(kind, gold, r["text"])
            row = {"model": m, "think": think, "k": k, "q": qid, "score": score, "miss": miss, **r}
            R["runs"].append(row)
            print(m, "думает" if think else "сразу", f"k={k}", qid, score, r.get("sec"), "с", flush=True)
            save(R)
        # структурирование: извлечь карточку тендера в JSON прямо из текста извещения
        try:
            text = bot.read_doc(bot.os.path.join(bot.KB_DIR, *(D + EXTRACT_SRC).split("/")))
            r = call(m, [{"role": "user", "content": "Извлеки из извещения карточку закупки. Суммы — числом в рублях с копейками через точку, "
                          "даты — как в тексте. Чего нет — пустая строка.\n\n" + text}], think=think, fmt=EXTRACT_SCHEMA, num_predict=1500)
            card = json.loads(r["text"])
            ok = {f: (g in digits_join(norm(str(card.get(f, ""))))) for f, g in EXTRACT_GOLD.items()}
            R["extract"].append({"model": m, "think": think, "k": k, "card": card, "ok": ok, "score": round(sum(ok.values()) / len(ok), 2),
                                 "sec": r["sec"], "out_tok_s": r["out_tok_s"]})
            print(m, "карточка", R["extract"][-1]["score"], r["sec"], "с", flush=True)
        except Exception as e:
            R["extract"].append({"model": m, "think": think, "k": k, "error": str(e)})
        save(R)
    # перекрёстная проверка: ответы «сразу, k=5» каждой модели проверяет другая
    judges = small or models
    for i, m in enumerate(models):
        jm = next((j for j in judges[i + 1:] + judges[:i + 1] if j != m), None)
        if not jm:
            continue
        bot.free_llm()
        for row in [x for x in R["runs"] if x["model"] == m and not x["think"] and x["k"] == 5]:
            q = next(x[1] for x in Q if x[0] == row["q"])
            try:
                row["cross"] = judge(jm, q, ctxs[(row["q"], 5)], row["text"])
            except Exception as e:
                row["cross"] = {"error": str(e)}
            print("проверка", jm, "→", m, row["q"], row["cross"].get("verdict"), flush=True)
            save(R)
    # судьи: каждый проверяет одни и те же ответы — верные ответы лучшей модели и их порченые копии (числа подменены)
    base_m = max(models, key=lambda m: sum(r["score"] for r in R["runs"] if r["model"] == m and not r["think"] and r["k"] == 5))
    good = [r for r in R["runs"] if r["model"] == base_m and not r["think"] and r["k"] == 5 and r["score"] == 1.0 and Q_GOLD.get(r["q"])]
    cases = []
    for r in good:
        cases.append((r["q"], r["text"], True))
        bad = corrupt(r["text"], Q_GOLD[r["q"]])
        if bad != r["text"]:
            cases.append((r["q"], bad, False))
    R["judges"] = {}
    for jm in [m for m in models if not re.search(r"27b|26b|32b|35b", m, re.I)] + [m for m in models if re.search(r"27b", m, re.I)]:
        bot.free_llm()
        ok = tp = fp = n_bad = 0
        secs = []
        for qid, ans, is_good in cases:
            q = next(x[1] for x in Q if x[0] == qid)
            try:
                v = judge(jm, q, ctxs[(qid, 5)], ans)
            except Exception as e:
                v = {"verdict": "?", "error": str(e)}
            secs.append(v.get("sec", 0))
            said_good = v.get("verdict") == "верно" and not v.get("invented")
            ok += said_good == is_good
            if not is_good:
                n_bad += 1
                tp += not said_good
            elif not said_good:
                fp += 1
        R["judges"][jm] = {"cases": len(cases), "right": ok, "caught_bad": tp, "bad": n_bad, "false_alarm": fp,
                           "avg_s": round(sum(secs) / max(1, len(secs)), 1)}
        print("судья", jm, R["judges"][jm], flush=True)
        save(R)
    R["finished"] = time.strftime("%Y-%m-%d %H:%M")
    save(R)
    report(R)
    print("ГОТОВО", flush=True)


def report(R):
    L = [f"# Проверка на документах — {R['started']}", "", f"Реранкер: {'включён' if R.get('rerank_on') else 'нет'}.", "",
         f"База: {R['index']['files']} файлов, {R['index']['chunks']} кусков; новые проиндексированы за {R['index']['sec']} с.", "",
         "## Поиск по базе (одинаков для всех моделей)", "", "| вопрос | нашёл нужный документ | место | поиск, с | без реранкера |", "|---|---|---|---|---|"]
    for qid, v in R["retrieval"].items():
        nr = R.get("retrieval_norr", {}).get(qid, {})
        L.append(f"| {qid} | {'да' if v['found'] else 'НЕТ'} | {v['rank'] or '—'} | {v['search_s']} | {('да' if nr.get('found') else 'НЕТ') if nr else '—'} |")
    L += ["", "## Модели", "", "| модель | режим | точность | ср. время ответа, с | вывод, ток/с | чтение, ток/с | карточка тендера |", "|---|---|---|---|---|---|---|"]
    keys = list(dict.fromkeys((r["model"], r["think"], r["k"]) for r in R["runs"]))
    for m, th, k in keys:
        rs = [r for r in R["runs"] if (r["model"], r["think"], r["k"]) == (m, th, k)]
        acc = sum(r["score"] for r in rs) / len(rs)
        sec = sum(r.get("sec", 0) for r in rs) / len(rs)
        ots = [r.get("out_tok_s", 0) for r in rs if r.get("out_tok_s")]
        its = [r.get("in_tok_s", 0) for r in rs if r.get("in_tok_s")]
        ex = next((e for e in R["extract"] if (e["model"], e["think"], e["k"]) == (m, th, k)), {})
        L.append(f"| {m} | {'думает' if th else 'сразу'}, {k} кусков | {acc:.0%} | {sec:.1f} | {sum(ots) / max(1, len(ots)):.0f} | "
                 f"{sum(its) / max(1, len(its)):.0f} | {ex.get('score', ex.get('error', '—'))} |")
    L += ["", "## Перекрёстная проверка (ответы «сразу, 5 кусков»)", "", "| модель | проверяла | согласна с автопроверкой |", "|---|---|---|"]
    for m in R["models"]:
        rs = [r for r in R["runs"] if r["model"] == m and not r["think"] and r["k"] == 5 and r.get("cross", {}).get("verdict")]
        if rs:
            agree = sum((r["cross"]["verdict"] == "верно") == (r["score"] == 1.0) for r in rs)
            L.append(f"| {m} | {rs[0]['cross']['judge']} | {agree} из {len(rs)} |")
    if R.get("judges"):
        L += ["", "## Судьи (верные ответы и испорченные копии с подменёнными числами)", "",
              "| судья | всего верно | поймал испорченных | ложных тревог | на проверку, с |", "|---|---|---|---|---|"]
        for jm, v in R["judges"].items():
            L.append(f"| {jm} | {v['right']} из {v['cases']} | {v['caught_bad']} из {v['bad']} | {v['false_alarm']} | {v['avg_s']} |")
    open(OUT_M, "w", encoding="utf-8").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
