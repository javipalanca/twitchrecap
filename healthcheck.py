"""Healthcheck de Docker: falla si un bot que debería estar vivo no lo está.

webcontrol.py borra el fichero .pid al parar un bot a propósito, así que
un .pid con un proceso muerto significa que el bot se ha caído.
"""
import os
import sys
import urllib.request

failed = []
for pid_file in ("twitch_bot.pid", "discord_bot.pid"):
    if not os.path.exists(pid_file):
        continue
    try:
        with open(pid_file) as f:
            os.kill(int(f.read().strip()), 0)
    except (OSError, ValueError):
        failed.append(pid_file.replace(".pid", ""))

try:
    urllib.request.urlopen("http://127.0.0.1:5555/login", timeout=5)
except Exception:
    failed.append("webcontrol")

if failed:
    print("Caídos:", ", ".join(failed))
    sys.exit(1)
print("OK")
