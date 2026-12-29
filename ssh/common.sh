# Shared by install.sh, uninstall.sh, people.sh and check.sh.
# Written for bash 3.2, which is the version that comes with macOS.

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
: "${DIR:?The project folder was not found.}"
SSH_DIR="$DIR/data/ssh"
KEYS="$SSH_DIR/authorized_keys"
SERVER_LABEL="local-chat.server"
SSH_LABEL="local-chat.ssh"
UPKEEP_LABEL="local-chat.upkeep"

say()  { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
fail() { printf '\nProblem: %s\n' "$*" >&2; exit 1; }

# Read one setting: .env first, then the default in .env.example.
setting() {
    local file value
    for file in "$DIR/.env" "$DIR/.env.example"; do
        [ -f "$file" ] || continue
        if value="$(grep -E "^$1=" "$file" | tail -n 1)" && [ -n "$value" ]; then
            printf '%s' "${value#*=}"
            return
        fi
    done
}

# Change one setting in .env.
save_setting() {
    (umask 077; { grep -v "^$1=" "$DIR/.env"; printf '%s=%s\n' "$1" "$2"; } > "$DIR/.env.new") &&
        mv "$DIR/.env.new" "$DIR/.env"
}

home_address() {
    printf '%s.local' "$(scutil --get LocalHostName 2>/dev/null || hostname -s)"
}

mac_address() {
    local address
    address="$(setting SSH_ADDRESS)"
    printf '%s' "${address:-$(home_address)}"
}

# Tell DuckDNS where this Mac is now: $1 is the name, $2 the token. DuckDNS
# answers with OK or KO, the address, and UPDATED or NOCHANGE.
# The token goes through standard input so that it never shows in "ps".
update_duckdns() {
    printf 'url = "https://www.duckdns.org/update?domains=%s&token=%s&ip=&verbose=true"\n' "${1%.duckdns.org}" "$2" |
        curl -4 -fsS -m 30 --config - 2>&1
}

# Close every open tunnel. The SSH server itself keeps running.
# Tunnels are found by their connection, because they outlive the server that
# accepted them if it is restarted.
close_tunnels() {
    local port process
    [ -f "$SSH_DIR/sshd_config" ] || return 0
    port="$(awk '$1 == "Port" { print $2 }' "$SSH_DIR/sshd_config")"
    for process in $(lsof -nP -t -a -u "$(id -u)" -c sshd -iTCP:"${port:?}" -sTCP:ESTABLISHED 2>/dev/null); do
        kill "$process" 2>/dev/null
    done
    return 0
}

# Add one line to the list of keys. A list edited by hand may not end its last
# line, and the new key would then be glued to the old one.
append_key() {
    if [ -s "$KEYS" ] && [ -n "$(tail -c 1 "$KEYS")" ]; then printf '\n' >> "$KEYS" || return 1; fi
    printf '%s\n' "$1" >> "$KEYS"
}

# Remove the keys that check.sh makes for its test. It does this itself when it
# ends, but not if it is killed or the Mac loses power.
forget_test_keys() {
    if [ -f "$KEYS" ] && grep -Eq ' installer-check-[0-9]+$' "$KEYS"; then
        (umask 077; awk '!/ installer-check-[0-9]+$/' "$KEYS" > "$KEYS.new") && mv "$KEYS.new" "$KEYS" || return 1
    fi
    rm -rf "${SSH_DIR:?}"/check.??????
}

# The SSH server ignores the list of keys if another account could change a
# folder above it. Unpacking the project can leave its folder that way.
protect_folders() {
    local folder="$DIR" home
    home="$(cd "${HOME:?}" && pwd -P)"
    chmod -R go-w "$DIR" || return 1
    while [ "$folder" != "$home" ] && [ "$folder" != "/" ]; do
        folder="$(dirname "$folder")"
        if [ -n "$(find "$folder" -prune \( -perm -020 -o -perm -002 \))" ]; then
            say "  Other accounts can change the folder $folder, so the SSH server will refuse every key."
            say "  To fix it, run: chmod go-w \"$folder\" && ./install.sh --keep-model"
            return 1
        fi
    done
}
