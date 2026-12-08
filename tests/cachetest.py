"""Префикс запроса к модели не зависит от выдержки. Два хода подряд с разными выдержками из базы
(и отдельно — с разным поиском заранее) делят системную подсказку и историю; меняется только хвост.
Так кэш llama.cpp и Strata не читает историю заново. Голосовая приписка и строка про поиск остаются
в подсказке: внутри одного режима они одинаковые."""
import os, sys, traceback

os.chdir(os.path.dirname(os.path.abspath(__file__)))
exec(open("harness.py", encoding="utf-8").read().split('if __name__ == "__main__":')[0])

FAIL = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (("  [" + extra + "]") if extra and not cond else ""), flush=True)
    if not cond:
        FAIL.append(name)


SEEN = []


def fake_oc(messages, **kw):
    SEEN.append(messages)
    return {"content": "Ответ без выдержки."}


B.ollama_chat = fake_oc
B.ENV["SECOND_OPINION"] = "0"
B.say = lambda *a, **k: None
B.KB["chunks"] = [{"src": "заметки.md", "head": "", "text": "заглушка для условия «база не пуста»"}]
PLAN, FOUND = [], []


def fake_kb(q):
    return PLAN.pop(0) if PLAN else (None, [])


_WS = []


def fake_ws(q, pages=2):
    FOUND.append(q)
    return _WS.pop(0) if _WS else "пустой поиск"


B.kb_context = fake_kb
B.web_search = fake_ws

EX1 = "БАЗА ЗНАНИЙ — проверенные записи.\n\nВЫДЕРЖКА-ОДИН: выдуманный фонарь, 100 рублей за смену."
EX2 = "БАЗА ЗНАНИЙ — проверенные записи.\n\nВЫДЕРЖКА-ДВА: выдуманный штатив, 200 рублей за смену."
Q1 = "Посмотри в заметках про выдуманный фонарь для площадки и ответь по ним."
Q2 = "Теперь посмотри в заметках про выдуманный штатив и ответь по ним."
PQ1 = "Кто такой выдуманный изобретатель Зорин?"
PQ2 = "Кто такой выдуманный изобретатель Кирин?"
VQ1 = "Сколько стоит выдуманный фонарь по заметкам?"
VQ2 = "Сколько стоит выдуманный штатив по заметкам?"


def view(messages):
    out = []
    for m in messages:
        c = m.get("content")
        if not isinstance(c, str):
            c = "" if c is None else str(c)
        out.append((m.get("role"), c))
    return out


def split(pairs, mark):
    for i, (_, text) in enumerate(pairs):
        if mark in text:
            return pairs[:i], pairs[i:]
    return pairs, []


def turn(label, message):
    n, e0 = len(SEEN), len(ERR)
    run(label, B.handle, message)
    got = SEEN[n:]
    if len(ERR) > e0:
        check(label + ": бот не упал", False, ERR[-1][:400])
    check(label + ": один запрос к модели", len(got) == 1, str(len(got)))
    return got[0] if got else None


def prefix_ok(label, m1, m2, mark1, mark2, q1, tail1, tail2):
    """система + история первого хода — начало второго; выдержки только в хвосте, текст тот же."""
    if not m1 or not m2:
        check(label + ": оба запроса дошли", False)
        return None
    sys1 = None
    for eng, fold in (("ollama", B.one_system), ("llama", B.llama_messages)):
        pre1, end1 = split(view(fold(m1)), mark1)
        pre2, end2 = split(view(fold(m2)), mark2)
        blob1 = "\n".join(t for _, t in pre1)
        blob2 = "\n".join(t for _, t in pre2)
        check(f"{label}/{eng}: подсказка одна и без выдержки",
              bool(pre1) and pre1[0] == pre2[0] and pre1[0][0] == "system"
              and mark1 not in blob1 and mark2 not in blob2)
        check(f"{label}/{eng}: вопрос входит в префикс", q1 in blob1 and mark1 not in blob1)
        check(f"{label}/{eng}: префикс второго хода продолжает первый",
              pre2[:len(pre1)] == pre1 and len(pre1) >= 2 and blob2.startswith(blob1) and len(blob1) > 800)
        check(f"{label}/{eng}: выдержка только в хвосте и без пометки программы",
              end1 == [("user", tail1)] and end2 == [("user", tail2)]
              and "[Указание программы]" not in end1[0][1] and "[Указание программы]" not in end2[0][1])
        if eng == "ollama":
            sys1 = pre1[0][1]
    return sys1


try:
    for cid in (OWNER, 9101, 9102):  # чужой lang.json в папке теста не должен переводить подсказку
        B.lang_set(cid, "ru")
    PLAN[:] = [(EX1, ["заметки.md"]), (EX2, ["заметки.md"])]
    m1 = turn("ход 1, выдержка", msg(OWNER, Q1))
    m2 = turn("ход 2, другая выдержка", msg(OWNER, Q2))
    sys_text = prefix_ok("база", m1, m2, "ВЫДЕРЖКА-ОДИН", "ВЫДЕРЖКА-ДВА", Q1, EX1, EX2)
    raw_text = m1[0]["content"] if m1 else ""
    saved = " ".join(h["content"] for h in B.conv_history(B.conv_cur(OWNER)))
    check("история разговора без выдержек", "ВЫДЕРЖКА" not in saved and Q1 in saved and Q2 in saved, saved[:180])
    deep = (B.chat_of(OWNER).get("deep") or {}).get("messages") or []
    check("глубже помнит выдержку в хвосте, не в подсказке",
          bool(deep) and deep[0].get("role") == "system" and "ВЫДЕРЖКА" not in deep[0].get("content", "")
          and deep[-1].get("role") == "user" and deep[-1].get("content") == EX2)
    check("поиск заранее не подменял выдержку", not FOUND)
    check("строка про поиск осталась в подсказке", bool(sys_text) and "web_search" in sys_text)

    _WS[:] = ["НАХОДКА-ОДИН про Зорина", "НАХОДКА-ДВА про Кирина"]
    p1 = turn("ход 1, поиск", msg(OWNER, PQ1, chat=9101))
    p2 = turn("ход 2, другой поиск", msg(OWNER, PQ2, chat=9101))
    t1 = p1[-1]["content"] if p1 else ""
    t2 = p2[-1]["content"] if p2 else ""
    sys_search = prefix_ok("поиск", p1, p2, "НАХОДКА-ОДИН", "НАХОДКА-ДВА", PQ1, t1, t2)
    check("поиск заранее начинается как раньше и не попал в подсказку",
          t1.startswith("ПОИСК В ИНТЕРНЕТЕ") and "НАХОДКА-ОДИН" in t1 and "НАХОДКА-ДВА" in t2 and t1 != t2)
    check("подсказка хода с поиском та же, что у хода с базой", sys_search == sys_text)

    PLAN[:] = [(EX1, ["заметки.md"]), (EX2, ["заметки.md"])]
    v1 = turn("голос 1", msg(OWNER, VQ1, chat=9102, _talk=True))
    v2 = turn("голос 2", msg(OWNER, VQ2, chat=9102, _talk=True))
    sys_voice = prefix_ok("голос", v1, v2, "ВЫДЕРЖКА-ОДИН", "ВЫДЕРЖКА-ДВА", VQ1, EX1, EX2)
    # Сравнение сырой подсказки, до one_system: заметка про сцены (если она есть) клеится к подсказке
    # уже после голосовой приписки, и слитая строка голоса не начинается со слитой текстовой.
    raw_voice = v1[0]["content"] if v1 else ""
    raw_voice2 = v2[0]["content"] if v2 else ""
    check("голосовая приписка в подсказке и одинакова, выдержка — нет",
          bool(raw_voice) and raw_text and raw_voice == raw_voice2 and raw_voice.startswith(raw_text)
          and "точные данные" in raw_voice[len(raw_text):] and "ВЫДЕРЖКА" not in raw_voice)
except Exception:
    FAIL.append("исключение")
    traceback.print_exc()

print("КЭШ ПРЕФИКСА: провалов", len(FAIL), flush=True)
sys.stdout.flush()
sys.stderr.flush()
os._exit(1 if FAIL else 0)
