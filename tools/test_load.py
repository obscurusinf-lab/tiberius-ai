# Кто грузит ноут: видеокарта (nvidia-smi), процессы по процессору, модели в Ollama. Итог — test_load.md.
import os, json, subprocess, time
import bot
L = []
def sh(cmd, t=40):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=t, creationflags=0x08000000)
        return (r.stdout or b"").decode("cp866" if os.name == "nt" else "utf-8", "replace")
    except Exception as e:
        return f"ошибка: {e}"
L.append("## Видеокарта\n```\n" + sh(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu,clocks.sm,pstate", "--format=csv"]) + "```")
L.append("## Процессы на видеокарте\n```\n" + sh(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv"]) + "\n" + sh(["nvidia-smi"])[-2500:] + "```")
ps = ("$a=Get-Process | ?{$_.CPU} | select Id,ProcessName,CPU,@{n='MB';e={[int]($_.WorkingSet64/1MB)}}; Start-Sleep 5; "
      "$b=Get-Process | ?{$_.CPU} | select Id,ProcessName,CPU; "
      "$b | %{ $x=$_; $p=$a | ?{$_.Id -eq $x.Id}; if($p){ [pscustomobject]@{Id=$x.Id;Name=$x.ProcessName;CPU5s=[math]::Round($x.CPU-$p.CPU,2);MB=$p.MB} } } | sort CPU5s -desc | select -first 15 | ft -auto | out-string -width 200")
L.append("## Процессор за 5 секунд (секунды процессора)\n```\n" + sh(["powershell", "-NoProfile", "-Command", ps], 60) + "```")
L.append("## Питон-процессы (что запущено)\n```\n" + sh(["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | ?{$_.Name -like 'python*' -or $_.Name -like 'ollama*' -or $_.Name -like 'llama*'} | select ProcessId,Name,@{n='Cmd';e={$_.CommandLine.Substring(0,[math]::Min(160,$_.CommandLine.Length))}} | ft -auto | out-string -width 250"], 60) + "```")
try:
    L.append("## Ollama\n" + json.dumps([(m["name"], round(m.get("size_vram", 0) / 1e9, 1), m.get("expires_at")) for m in bot.http_json(bot.LOCAL, f"{bot.OLLAMA}/api/ps", timeout=10).get("models", [])], ensure_ascii=False))
except Exception as e:
    L.append(f"Ollama: {e}")
open(os.path.join(bot.HERE, "test_load.md"), "w", encoding="utf-8").write("# Нагрузка\n\n" + "\n\n".join(L) + "\n")
print("\n".join(L))
