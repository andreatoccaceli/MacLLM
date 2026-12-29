#!/bin/bash
# Stops local-chat and removes what install.sh added.
set -u
. "$(dirname "$0")/ssh/common.sh"

for label in "$SERVER_LABEL" "$SSH_LABEL" "$UPKEEP_LABEL"; do
    launchctl bootout "gui/$(id -u)/$label" 2>/dev/null
    rm -f "${HOME:?}/Library/LaunchAgents/${label:?}.plist"
done
close_tunnels
rm -rf "${DIR:?}/.tools" "${DIR:?}/backend/.venv"
say "local-chat is stopped and will not start again."
if [ -n "$(setting SSH_ADDRESS)" ]; then
    say "Remember to remove the rule for port $(setting SSH_PORT) from your router."
fi

if [ -d "$DIR/data" ]; then
    printf 'Also delete every chat, the list of keys and the settings? This cannot be undone. Type delete to confirm: '
    read -r answer
    if [ "$answer" = "delete" ]; then
        rm -rf "${DIR:?}/data"
        rm -f "${DIR:?}/.env"
        say "Deleted."
    else
        say "Kept in $DIR/data"
    fi
fi
say "Ollama and its models were not touched. You can now delete this folder."
