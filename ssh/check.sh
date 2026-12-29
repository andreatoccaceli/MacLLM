#!/bin/bash
# Try the SSH server with a temporary key: the chat must open, and nothing else.
# Exit code: 0 is good, 1 means it does not work, 2 means it is not safe.
set -u
. "$(dirname "$0")/common.sh"

forget_test_keys || exit 1
WORK="$(mktemp -d "$SSH_DIR/check.XXXXXX")" || exit 1
NAME="installer-check-$$"
SSH_PORT="$(setting SSH_PORT)"
PORT="$(setting PORT)"
LOCAL_PORT=$((20000 + $$ % 20000))
WHERE="$(id -un)@127.0.0.1"
TUNNEL=""

cleanup() {
    [ -z "$TUNNEL" ] || kill "$TUNNEL" 2>/dev/null
    forget_test_keys
}
trap cleanup EXIT
trap 'exit 1' INT TERM

OPTIONS=(-F /dev/null -p "$SSH_PORT" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null)

ssh-keygen -q -t ed25519 -N '' -C "$NAME" -f "$WORK/approved"
ssh-keygen -q -t ed25519 -N '' -C stranger -f "$WORK/stranger"
# "from" makes the key useless from any other computer, even if it is left behind.
append_key "from=\"127.0.0.1\" $(cat "$WORK/approved.pub")" || exit 1

ssh "${OPTIONS[@]}" -i "$WORK/approved" -N -o ExitOnForwardFailure=yes \
    -L "$LOCAL_PORT:127.0.0.1:$PORT" "$WHERE" 2> "$WORK/error" &
TUNNEL=$!
opened=""
for _ in 1 2 3 4 5 6 7 8 9 10; do
    if curl -fs -m 5 -o /dev/null "http://localhost:$LOCAL_PORT/"; then opened=yes; break; fi
    kill -0 "$TUNNEL" 2>/dev/null || break
    sleep 1
done
if [ -z "$opened" ]; then
    say "  The chat did not open through SSH:"
    sed 's/^/  /' "$WORK/error"
    say "  The SSH server's own log ends with:"
    tail -n 5 "$DIR/data/logs/ssh.log" 2>/dev/null | sed 's/^/  /'
    exit 1
fi
say "  An approved key opens the chat."

if [ "$(ssh "${OPTIONS[@]}" -i "$WORK/approved" "$WHERE" echo reached 2>/dev/null)" = "reached" ]; then
    say "  DANGER: the key could also run commands on this Mac."
    exit 2
fi
say "  The same key cannot run commands on this Mac."

ssh "${OPTIONS[@]}" -i "$WORK/stranger" -N "$WHERE" > "$WORK/refusal" 2>&1 &
STRANGER=$!
sleep 3
if kill "$STRANGER" 2>/dev/null || ! grep -q "Permission denied" "$WORK/refusal"; then
    say "  DANGER: an unknown key was not refused."
    exit 2
fi
say "  An unknown key is refused."
