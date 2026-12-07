#!/data/data/com.termux/files/usr/bin/sh
# Supervisor bot PENELSSMSTORE untuk Termux / Linux tanpa systemd.
#
# Android (terutama 12+) bisa mengirim SIGKILL ke proses Python saat Termux
# di-background. Skrip ini menjalankan `main.py`, mencatat kode keluarnya, lalu
# menjalankan ulang otomatis dengan jeda yang membesar bila bot langsung mati
# berulang kali (maksimal 60 detik). Hentikan dengan Ctrl+C.

set -u

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR" || exit 1

LOG_DIR="${LOG_DIR:-$PROJECT_DIR/logs}"
mkdir -p "$LOG_DIR"
SUPERVISOR_LOG="$LOG_DIR/supervisor.log"
CONSOLE_LOG="$LOG_DIR/console.log"
PID_FILE="$PROJECT_DIR/data/supervisor.pid"
mkdir -p "$(dirname "$PID_FILE")"

log() {
    printf '%s | %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$SUPERVISOR_LOG"
}

# Satu supervisor saja: dua instance dengan token sama akan ditolak Telegram.
if [ -f "$PID_FILE" ]; then
    old_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
        echo "Supervisor sudah berjalan (PID $old_pid)."
        echo "Hentikan dulu: kill $old_pid"
        exit 1
    fi
fi
printf '%s\n' "$$" > "$PID_FILE"

if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock 2>/dev/null && log "termux-wake-lock aktif."
fi

if [ -n "${PYTHON:-}" ]; then
    :
elif [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON="$PROJECT_DIR/.venv/bin/python"
elif [ -x "$PROJECT_DIR/venv/bin/python" ]; then
    PYTHON="$PROJECT_DIR/venv/bin/python"
else
    PYTHON="python"
fi

child=""
stop() {
    trap - INT TERM
    if [ -n "$child" ] && kill -0 "$child" 2>/dev/null; then
        kill -TERM "$child" 2>/dev/null
        wait "$child" 2>/dev/null
    fi
    rm -f "$PID_FILE"
    log "Supervisor berhenti."
    exit 0
}
trap stop INT TERM

# console.log menampung stdout bot; putar bila sudah besar agar disk aman.
if [ -f "$CONSOLE_LOG" ] && [ "$(wc -c < "$CONSOLE_LOG")" -gt 5242880 ]; then
    mv "$CONSOLE_LOG" "$CONSOLE_LOG.1"
fi

delay=5
while :; do
    started=$(date +%s)
    log "Menjalankan: $PYTHON main.py"
    "$PYTHON" main.py >> "$CONSOLE_LOG" 2>&1 &
    child=$!
    wait "$child"
    code=$?
    child=""

    if [ "$code" -eq 0 ]; then
        log "Bot berhenti normal; supervisor ikut berhenti."
        rm -f "$PID_FILE"
        exit 0
    fi

    ran=$(( $(date +%s) - started ))
    if [ "$ran" -ge 120 ]; then
        delay=5
    fi
    log "Bot berhenti (kode $code) setelah ${ran} detik. Mulai ulang dalam ${delay} detik."
    sleep "$delay"
    delay=$(( delay * 2 ))
    [ "$delay" -gt 60 ] && delay=60
done
