# Как выглядят ответы по документам с цитатами и карточка тендера — на настоящих документах базы. Итог — test_cite.md.
import os, time
import bot
bot.kb_load()
L = []
out = []
bot.send = lambda chat, text, kb=None: out.append((text, kb))
bot.tg_doc = lambda *a, **k: None
for q in ["Какое обеспечение заявки по аукциону КР-2343-8?", "Сколько стоят работы по смете на княжеские палаты?",
          "Какой гарантийный срок по типовому контракту 398/пр?", "Какие стены у здания в Мичуринске?"]:
    t = time.time()
    msg, srcs = bot.kb_context(q)
    ans = bot.chat_answer([{"role": "system", "content": "Ты Тиберий, отвечай коротко по документам."}, {"role": "system", "content": msg},
                           {"role": "user", "content": q}], False, False) if msg else "—"
    cites = bot.kb_cite(ans, srcs)
    block, rows = bot.cite_block(cites) if cites else ("(цитаты не нашлось)", [])
    L.append(f"### {q}\n{ans.strip()}\n\n{block}\n\nкнопки: {[r[0][0] for r in rows]} · {time.time() - t:.1f} с")
out.clear()
bot.card_show("x", "разбери тендер КР-2343-8")
L.append("### разбери тендер КР-2343-8\n" + "\n\n".join(t for t, _ in out))
open(os.path.join(bot.HERE, "test_cite.md"), "w", encoding="utf-8").write("# Цитаты и карточки\n\n" + "\n\n".join(L) + "\n")
print("\n\n".join(L))
