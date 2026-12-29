#!/bin/bash
# Installs local-chat. Safe to run again: use it to update, to change model or
# to apply changes made in .env. It never asks for an administrator password.
set -u
. "$(dirname "$0")/ssh/common.sh"
cd "$DIR" || exit 1

KEEP=""
case "${1:-}" in
    "") ;;
    --keep-model) KEEP="--keep" ;;
    *) say "Usage: ./install.sh [--keep-model]"; exit 1 ;;
esac

AGENTS="${HOME:?}/Library/LaunchAgents"
DOMAIN="gui/$(id -u)"

stop_service() {
    launchctl bootout "$DOMAIN/$1" 2>/dev/null
    local tries=0
    while launchctl print "$DOMAIN/$1" >/dev/null 2>&1 && [ $tries -lt 10 ]; do
        sleep 1
        tries=$((tries + 1))
    done
}

start_service() {
    # macOS can refuse for a moment after the old copy was stopped.
    local tries=0
    until launchctl bootstrap "$DOMAIN" "$AGENTS/$1.plist" 2>/dev/null; do
        tries=$((tries + 1))
        [ $tries -lt 5 ] || return 1
        sleep 1
    done
}

forget_service() {
    stop_service "$1"
    close_tunnels
    rm -f "${AGENTS:?}/${1:?}.plist"
}

# If the installer stops half way, bring back what was running before.
restart_old() {
    local label
    for label in "$SERVER_LABEL" "$SSH_LABEL" "$UPKEEP_LABEL"; do
        if [ -f "$AGENTS/$label.plist" ]; then start_service "$label"; fi
    done
}

write_agent() {
    # $1 label, $2 log file, $3 folder to run in, then the command.
    # With EVERY set, it runs once every so many seconds instead of all the time.
    local label="$1" log="$2" folder="$3" word
    shift 3
    {
        cat <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$label</string>
    <key>ProgramArguments</key>
    <array>
XML
        for word in "$@"; do printf '        <string>%s</string>\n' "$word"; done
        cat <<XML
    </array>
    <key>WorkingDirectory</key><string>$folder</string>
    <key>RunAtLoad</key><true/>
XML
        if [ -n "${EVERY:-}" ]; then
            printf '    <key>StartInterval</key><integer>%s</integer>\n' "$EVERY"
        else
            printf '    <key>KeepAlive</key><true/>\n'
        fi
        cat <<XML
    <key>StandardOutPath</key><string>$log</string>
    <key>StandardErrorPath</key><string>$log</string>
</dict>
</plist>
XML
    } > "$AGENTS/$label.plist"
}

step "1 of 7  Checking this Mac"
[ "$(uname -s)" = "Darwin" ] || fail "local-chat runs on macOS only."
[ "$(uname -m)" = "arm64" ] || fail "local-chat needs a Mac with Apple silicon."
[ "$(id -u)" -ne 0 ] || fail "Run this without sudo."
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || fail "Ollama needs macOS 14 or newer."
case "$DIR" in
    "$HOME/Desktop"*|"$HOME/Documents"*|"$HOME/Downloads"*|"$HOME/Library"*)
        fail "macOS stops background programs from reading this folder. Move the project to your home folder and run it from there:
  mv \"$DIR\" ~/local-chat && cd ~/local-chat && ./install.sh" ;;
    *[\"\'%\&\<\>\\\|]*)
        fail "The folder's path contains a character that the SSH server cannot read. Rename the folder." ;;
esac
curl -fs -m 5 -o /dev/null "$(setting OLLAMA_URL)/api/version" ||
    fail "Ollama is not running. Open the Ollama app, or install it from https://ollama.com/download"

PORT="$(setting PORT)"
SSH_PORT="$(setting SSH_PORT)"
forget_test_keys || fail "A key left by an earlier test could not be removed from data/ssh/authorized_keys."
trap restart_old EXIT
stop_service "$SERVER_LABEL"
stop_service "$SSH_LABEL"
stop_service "$UPKEEP_LABEL"
close_tunnels
for port in "$PORT" "$SSH_PORT"; do
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
        fail "Another program is using port $port. Close it, or choose another port in .env."
    fi
done
say "  macOS $(sw_vers -productVersion), Ollama is running, ports $PORT and $SSH_PORT are free."

step "2 of 7  Installing Python and the packages"
# Everything stays inside this folder, so uninstalling leaves nothing behind.
export UV_PYTHON_INSTALL_DIR="$DIR/.tools/python" UV_PYTHON_PREFERENCE=only-managed UV_CACHE_DIR="$DIR/.tools/cache"
UV="$DIR/.tools/uv"
if [ ! -x "$UV" ]; then
    mkdir -p "$DIR/.tools"
    curl -LsSf -o "$DIR/.tools/uv-install.sh" https://astral.sh/uv/install.sh &&
        UV_UNMANAGED_INSTALL="$DIR/.tools" sh "$DIR/.tools/uv-install.sh" >/dev/null 2>&1
    [ -x "$UV" ] || fail "uv could not be downloaded. Check the internet connection and run this again."
fi
"$UV" sync --project backend --locked --no-dev --quiet || fail "The Python packages could not be installed."
PYTHON="$DIR/backend/.venv/bin/python"
say "  $("$PYTHON" --version) is ready."

step "3 of 7  Choosing the model"
mkdir -p data/ssh data/logs && chmod 700 data data/ssh data/logs
(cd backend && "$PYTHON" -m app.setup $KEEP) || fail "The model is not ready, so the installation stopped."
chmod 600 .env

step "4 of 7  Preparing the database"
[ -f data/chat.db ] || fail "The database was not created."
say "  Chats are kept in data/chat.db."

step "5 of 7  Preparing the SSH server"
if [ ! -f "$SSH_DIR/host_key" ]; then
    ssh-keygen -q -t ed25519 -N '' -C local-chat -f "$SSH_DIR/host_key" || fail "The SSH server's own key could not be created."
fi
[ -f "$KEYS" ] || : > "$KEYS"
chmod 600 "$KEYS" "$SSH_DIR/host_key"
sed -e "s|@DIR@|$DIR|g" -e "s|@USER@|$(id -un)|g" -e "s|@PORT@|$PORT|g" -e "s|@SSH_PORT@|$SSH_PORT|g" \
    ssh/sshd_config.template > "$SSH_DIR/sshd_config"
SSH_READY=yes
protect_folders || SSH_READY=""
if /usr/sbin/sshd -t -f "$SSH_DIR/sshd_config" 2> data/logs/ssh-check.log; then
    say "  The configuration is valid."
else
    SSH_READY=""
    say "  macOS did not accept the SSH configuration:"
    sed 's/^/  /' data/logs/ssh-check.log
fi

step "6 of 7  Starting"
mkdir -p "$AGENTS"
trap - EXIT
# caffeinate keeps the Mac awake while the server runs. The screen can still sleep.
write_agent "$SERVER_LABEL" "$DIR/data/logs/server.log" "$DIR/backend" /usr/bin/caffeinate -i "$PYTHON" -m app
start_service "$SERVER_LABEL" || fail "macOS did not start the chat server."
if [ -n "$SSH_READY" ]; then
    write_agent "$SSH_LABEL" "$DIR/data/logs/ssh.log" "$DIR" /usr/sbin/sshd -D -E "$DIR/data/logs/ssh.log" -f "$SSH_DIR/sshd_config"
    start_service "$SSH_LABEL" || SSH_READY=""
else
    forget_service "$SSH_LABEL"
fi
EVERY=300 write_agent "$UPKEEP_LABEL" "$DIR/data/logs/upkeep.log" "$DIR" /bin/bash "$DIR/ssh/upkeep.sh"
start_service "$UPKEEP_LABEL" || say "  macOS did not start the regular upkeep, so logs and the internet address will not be kept up to date."
say "  The servers start again by themselves when you log in to this Mac."

step "7 of 7  Testing"
tries=0
until curl -fs -m 5 "http://localhost:$PORT/api/status" 2>/dev/null | grep '"ready":true' >/dev/null; do
    tries=$((tries + 1))
    if [ $tries -ge 20 ]; then
        tail -n 15 data/logs/server.log
        fail "The chat server did not answer. The lines above are from data/logs/server.log"
    fi
    sleep 1
done
say "  The chat page works on this Mac."
if [ -n "$SSH_READY" ]; then
    bash ssh/check.sh
    case $? in
        0) ;;
        2) forget_service "$SSH_LABEL"
           fail "The SSH server was not safe, so it has been switched off. The chat still works on this Mac." ;;
        *) SSH_READY="" ;;
    esac
fi

say ""
say "Done. The chat is at http://localhost:$PORT"
if [ -n "$SSH_READY" ]; then
    say "To let someone in: ./people.sh add <name> \"<their public key>\""
    [ -n "$(setting SSH_ADDRESS)" ] || say "To make it reachable from other networks: ./internet.sh"
else
    say "Access from other computers does NOT work yet. The reason is above, or at the end of data/logs/ssh.log."
fi
open "http://localhost:$PORT" 2>/dev/null
exit 0
