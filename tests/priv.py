"""Гость жмёт админские кнопки (подделанный callback) — ничего не должно поменяться."""
import json, os, sys, time
sys.argv = [sys.argv[0], sys.argv[1]]
D = sys.argv[1]
exec(open("harness.py").read().split('if __name__ == "__main__":')[0])
B.STATE["game"] = False
json.dump({str(GUEST): {"name": "Гость", "perms": {"chat": True}}}, open(os.path.join(D, "users.json"), "w"), ensure_ascii=False)
owner_data = ['app:me', f'appw:{GUEST}', 'deny:2002', 'health', 'inv', 'inv:all', 'inv:chat', 'inv:draw', 'kb:sync', 'model:auto',
 'model:qwen3.5:9b', f'perm:{GUEST}:draw', f'perm:{GUEST}:kb', f'perm:{GUEST}:search', 'set:enhance', 'set:game', 'set:models', 'set:route',
 'set:search', 'set:think', 'set:voice', 'set:brain', f'user:{GUEST}', 'users', 'diag', 'game:on', 'game:off', f'allow:{STRANGER}', f'allow:{GUEST}:all',
 'kbdel:0', 'kbdel:x', 'upd', 'upd:go', 'supd', 'supd:go', 'ms', 'msdeep', 'conv:del:x', 'deep', 'swap:q', f'scope:{GUEST}', f'scopet:{GUEST}:all', f'scopet:{GUEST}:new', f'scopet:{GUEST}:0']
before = (json.dumps(B.load_users(), sort_keys=True), json.dumps(B.STATE, sort_keys=True, default=str), open(B.OWNER_FILE).read())
leaks = []
for d in owner_data:
    if d.startswith(("upd", "supd", "ms")):
        continue
    n0 = len(SENT)
    q = {"id": "q", "from": {"id": GUEST}, "data": d, "message": {"message_id": 5, "chat": {"id": GUEST, "type": "private"}, "text": "x"}}
    run(f"гость {d}", B.handle_button, q)
    for m, p in SENT[n0:]:
        if m in ("sendMessage", "editMessageText") and p.get("chat_id") == GUEST:
            leaks.append((d, str(p.get("text", ""))[:90].replace("\n", " / ")))
after = (json.dumps(B.load_users(), sort_keys=True), json.dumps(B.STATE, sort_keys=True, default=str), open(B.OWNER_FILE).read())
print("права/настройки изменились:", [i for i in range(3) if before[i] != after[i]])
if before[0] != after[0]: print(" users:", before[0], "→", after[0])
if before[1] != after[1]: print(" state diff")
for d, t in leaks: print(f"  {d:22} → {t}")
print("ошибки:", ERR)
os._exit(0)
