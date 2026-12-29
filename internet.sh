#!/bin/bash
# Gives this Mac a fixed name on the internet, so that people on other networks
# can connect. The router must also send the SSH port to this Mac.
set -u
. "$(dirname "$0")/ssh/common.sh"

[ -f "$DIR/.env" ] && [ -f "${HOME:?}/Library/LaunchAgents/$UPKEEP_LABEL.plist" ] ||
    fail "Run ./install.sh first. If local-chat is already installed, run ./install.sh --keep-model"

SSH_PORT="$(setting SSH_PORT)"
case "${1:-}" in
    "") ;;
    off)
        save_setting SSH_ADDRESS "" && save_setting DUCKDNS_TOKEN "" || fail "The settings could not be saved."
        say "The name is no longer updated. To close access, remove the rule for port $SSH_PORT from your router."
        exit 0 ;;
    *) say "Usage: ./internet.sh        set the name"; say "       ./internet.sh off    stop using it"; exit 1 ;;
esac

say "Sign in at https://www.duckdns.org, add a name, and copy the token shown at the top of the page."
say ""
printf 'Name, such as mychat.duckdns.org: '
read -r name
name="$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
name="${name#http*://}"
name="${name%/}"
name="${name%.duckdns.org}"
case "$name" in ""|*[!a-z0-9-]*) fail "Use only the name you chose on DuckDNS, such as mychat." ;; esac
printf 'Token: '
read -r token
token="$(printf '%s' "$token" | tr -d '[:space:]')"
case "$token" in ""|*[!A-Za-z0-9-]*) fail "That does not look like a DuckDNS token." ;; esac

answer="$(update_duckdns "$name" "$token")"
case "$answer" in
    OK*) ;;
    KO*) fail "DuckDNS refused. Check that the name is in your DuckDNS account and that the token was copied whole." ;;
    *)   fail "DuckDNS could not be reached: $answer" ;;
esac
save_setting SSH_ADDRESS "$name.duckdns.org" && save_setting DUCKDNS_TOKEN "$token" || fail "The settings could not be saved."

network="$(route -n get default 2>/dev/null | awk '$1 == "interface:" { print $2 }')"
local_address="$(ipconfig getifaddr "$network" 2>/dev/null)"
cat <<TEXT

$name.duckdns.org now leads to your home, and this Mac keeps it up to date.

  Your home's address on the internet:  $(printf '%s\n' "$answer" | sed -n 2p)
  This Mac's address at home:           ${local_address:-see System Settings > Network}

Now open your router's settings:

1. Look for the router's own internet address, often called WAN address. It must
   be the first address above. If it is different, your provider shares one
   address among customers and this route cannot work.
2. Reserve this Mac's address at home, so that it never changes.
3. Forward TCP port $SSH_PORT to port $SSH_PORT of this Mac. Forward nothing else.

Then print the message for each person again: ./people.sh invite <name>
Test it from another network, such as a phone's hotspot.
TEXT
