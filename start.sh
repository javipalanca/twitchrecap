#!/bin/bash
# Arranca los bots y la web. Si un bot se cae por error, se reinicia solo.
# Si se detiene a propósito (SIGTERM desde el panel web, código 143) no se reinicia.

supervise() {
    local name=$1; shift
    local delay=10
    while true; do
        local started=$(date +%s)
        "$@"
        local rc=$?
        if [ $rc -eq 0 ] || [ $rc -eq 143 ] || [ $rc -eq 130 ]; then
            echo "[supervisor] $name terminó (código $rc), no se reinicia"
            break
        fi
        # si llevaba un rato funcionando, vuelve a empezar con espera corta
        [ $(( $(date +%s) - started )) -gt 300 ] && delay=10
        echo "[supervisor] $name se cayó (código $rc), reinicio en ${delay}s"
        sleep $delay
        delay=$(( delay * 2 > 300 ? 300 : delay * 2 ))
    done
}

supervise twitch python bot.py &
supervise discord python discordbot.py &
python webcontrol.py &
wait
