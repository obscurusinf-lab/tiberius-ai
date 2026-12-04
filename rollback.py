"""Откат Тиберия на прошлую рабочую версию. Запускается ярлыком «Тиберий - откатить» (rollback.bat).

Копии делает сам бот: backup/good — версия, проработавшая 3 минуты без падения,
backup/prev_good — рабочая версия до неё, backup/before_update — что было перед «⬇️ Обновиться с GitHub».
Текущие файлы перед откатом кладутся в backup/rolled_back — откат тоже можно отменить, вернув их оттуда.
"""
import hashlib, os, shutil, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
B = os.path.join(HERE, "backup")


def sha(p):
    try:
        return hashlib.sha1(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


def files(root):
    for d, _, fs in os.walk(root):
        for f in fs:
            yield os.path.relpath(os.path.join(d, f), root)


def main():
    cur = sha(os.path.join(HERE, "bot.py"))
    cands = [n for n in ("good", "prev_good", "before_update") if sha(os.path.join(B, n, "bot.py"))]
    undone = sha(os.path.join(B, "rolled_back", "bot.py"))  # от этой версии уже откатывались — к ней не возвращаюсь
    src = next((n for n in cands if sha(os.path.join(B, n, "bot.py")) not in (cur, undone)), None)
    if not src:
        print("Откатывать не на что: других рабочих копий нет (или уже откатился на самую раннюю).")
        print("Перешли Claude или другому ИИ отчёт самопроверки и конец bot.log.")
        return
    when = time.strftime("%d.%m %H:%M", time.localtime(os.path.getmtime(os.path.join(B, src, "bot.py"))))
    names = {"good": "последняя рабочая", "prev_good": "предыдущая рабочая", "before_update": "до обновления с GitHub"}
    print(f"Откатываю на версию «{names[src]}» (файл от {when}).")
    rb = os.path.join(B, "rolled_back")
    shutil.rmtree(rb, ignore_errors=True)
    rels = list(files(os.path.join(B, src)))
    for rel in rels:
        if os.path.exists(os.path.join(HERE, rel)):
            os.makedirs(os.path.dirname(os.path.join(rb, rel)), exist_ok=True)
            shutil.copy2(os.path.join(HERE, rel), os.path.join(rb, rel))
    for rel in sorted(rels, key=lambda r: r == "bot.py"):  # bot.py последним — его замена перезапускает бота
        os.makedirs(os.path.dirname(os.path.join(HERE, rel)) or HERE, exist_ok=True)
        shutil.copy(os.path.join(B, src, rel), os.path.join(HERE, rel))
    print(f"Готово, вернул {len(rels)} файлов. Текущие сохранил в backup\\rolled_back.")
    print("Бот перезапустится сам через 10-20 секунд. Если чёрного окна «Tiberius bot» нет — ярлык «Тиберий - включить».")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Откат не удался:", e)
        sys.exit(1)
