#!/bin/bash
# macOS runs this every five minutes. It keeps the logs small and tells DuckDNS
# when your home's internet address has changed.
set -u
. "$(dirname "$0")/common.sh"

LARGEST=5000000
KEPT=1000000
for log in "$DIR"/data/logs/*.log; do
    [ -f "$log" ] || continue
    if [ "$(wc -c < "$log")" -gt $LARGEST ]; then
        # The servers keep their log open, so it is emptied and not replaced.
        tail -c $KEPT "$log" > "$log.new" && cat "$log.new" > "$log"
        rm -f "$log.new"
    fi
done

token="$(setting DUCKDNS_TOKEN)"
[ -n "$token" ] || exit 0
answer="$(update_duckdns "$(setting SSH_ADDRESS)" "$token")"
# Only news goes in the log.
case "$answer" in
    OK*NOCHANGE*) ;;
    OK*) say "$(date '+%Y-%m-%d %H:%M')  The internet address is now $(printf '%s\n' "$answer" | sed -n 2p)" ;;
    KO*) say "$(date '+%Y-%m-%d %H:%M')  DuckDNS refused the name or the token. Run ./internet.sh again." ;;
    *)   say "$(date '+%Y-%m-%d %H:%M')  DuckDNS could not be reached: $answer" ;;
esac
