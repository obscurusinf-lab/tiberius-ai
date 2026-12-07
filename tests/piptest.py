"""Установщик: pip при обрыве связи повторяет команду, а не падает с первого раза (жалоба 07.12.2026: ReadTimeout на files.pythonhosted.org)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "studio"))
import install as I

PROB = []
def check(name, cond, extra=""):
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        PROB.append(name)

TIMEOUT = "pip._vendor.urllib3.exceptions.ReadTimeoutError: HTTPSConnectionPool(host='files.pythonhosted.org', port=443): Read timed out."
said = []
I.say = lambda t: said.append(t)
I.time.sleep = lambda s: None

def fake(answers):
    calls = []
    def run(cmd, timeout=30, on_line=None, **kw):
        calls.append(cmd)
        return answers[min(len(calls), len(answers)) - 1]
    I.run_stream = run
    return calls

calls = fake([(1, TIMEOUT), (0, "ok")])
c, o = I.pip("py", ["-r", "req.txt"])
check("обрыв, потом успех → успех", c == 0 and len(calls) == 2, (c, len(calls)))
check("pip с длинным таймаутом, своими повторами и показом хода", all(x in calls[0] for x in ("--timeout", "--retries", "raw")) and calls[0][-2:] == ["-r", "req.txt"], calls[0])
check("пользователь видит «повтор»", any("повтор 1/2" in x for x in said), said)

calls = fake([(1, TIMEOUT)])
c, o = I.pip("py", ["torch"])
check("три обрыва подряд → ошибка после 3 попыток", c == 1 and len(calls) == 3, (c, len(calls)))
check("ошибка по-человечески: про интернет и «запусти ещё раз»", "запусти установку ещё раз" in o and "Read timed out" in o, o[:200])

calls = fake([(1, "ERROR: No matching distribution found for foo")])
c, o = I.pip("py", ["foo"])
check("не сетевая ошибка → без повторов", c == 1 and len(calls) == 1 and "интернет" not in o, (len(calls), o))

print("PIP: провалов", len(PROB), PROB)
sys.exit(1 if PROB else 0)
