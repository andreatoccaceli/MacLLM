#!/bin/bash
# Decide who can open the chat. Each line of data/ssh/authorized_keys is one key.
set -u
. "$(dirname "$0")/ssh/common.sh"

usage() {
    say "Usage:"
    say "  ./people.sh add <name> \"<public key>\"   let someone in (a .pub file also works)"
    say "  ./people.sh invite <name>                print the message for them again"
    say "  ./people.sh list                         show who has access"
    say "  ./people.sh remove <name>                take access away (a SHA256 code from the list also works)"
    exit 1
}

check_name() {
    case "$1" in
        ""|*[!A-Za-z0-9._-]*) fail "Use only letters, numbers, dots, dashes and underscores in the name." ;;
    esac
}

# Print "<name> <fingerprint> <line number>" for every key, including lines added
# by hand: with options in front, without a name, or without an end of line.
# ssh-keygen reads each line, because it knows the same format as the server.
list_keys() {
    local line found name number=0
    while IFS= read -r line || [ -n "$line" ]; do
        number=$((number + 1))
        case "$(printf '%s' "$line" | tr -d '[:space:]')" in ""|"#"*) continue ;; esac
        if found="$(printf '%s\n' "$line" | ssh-keygen -lf - 2>/dev/null)"; then
            # It prints: <bits> <fingerprint> <name> (<type>)
            found="${found#* }"
            name="${found#* }"
            name="${name% (*}"
            if [ "$name" = "no comment" ]; then name="unnamed"; fi
            printf '%s %s %s\n' "${name%% *}" "${found%% *}" "$number"
        else
            printf 'unreadable line-%s %s\n' "$number" "$number"
        fi
    done < "$KEYS"
}

has_name() {
    list_keys | cut -d' ' -f1 | grep -ixF -- "$1" >/dev/null
}

invitation() {
    cat <<TEXT

Send this to $1:
------------------------------------------------------------
1. Run this command and leave it running. It prints nothing.

   ssh -N -p $(setting SSH_PORT) -L 8000:127.0.0.1:$(setting PORT) $(id -un)@$(mac_address)

2. The first time, it asks if you trust this Mac. Answer yes only
   if it shows this fingerprint:

   $(ssh-keygen -lf "$SSH_DIR/host_key.pub" | cut -d' ' -f2)

3. Open http://localhost:8000 in your browser.
------------------------------------------------------------
TEXT
    if [ -z "$(setting SSH_ADDRESS)" ]; then
        say "This works on the same network as this Mac. For access from anywhere, run ./internet.sh first."
    else
        say "If it does not connect on the same network as this Mac, use $(home_address) in place of $(mac_address)."
    fi
}

add() {
    local name="$1" text="$2" type key rest found bits owner
    check_name "$name"
    if [ -f "$text" ]; then text="$(cat "$text")"; fi
    case "$text" in
        *"PRIVATE KEY"*) fail "That is a private key, which must never be shared. Ask for the file that ends in .pub." ;;
    esac
    [ "$(printf '%s\n' "$text" | grep -c .)" -eq 1 ] || fail "A public key is a single line. Check that it was copied whole."

    read -r type key rest <<< "$text"
    case "$type" in
        ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp*|sk-ssh-ed25519@openssh.com|sk-ecdsa-sha2-nistp256@openssh.com) ;;
        *) fail "That does not look like a public key. It should start with ssh-ed25519 or ssh-rsa." ;;
    esac
    found="$(printf '%s %s\n' "$type" "$key" | ssh-keygen -lf - 2>/dev/null)" ||
        fail "The key is damaged or incomplete. Ask for it again."
    bits="${found%% *}"
    if [ "$type" = "ssh-rsa" ] && [ "$bits" -lt 3072 ]; then
        fail "This RSA key is too short ($bits bits). Ask for a new one made with: ssh-keygen -t ed25519"
    fi

    if has_name "$name"; then
        fail "$name already has access. For a second device, use another name, such as $name-laptop."
    fi
    owner="$(list_keys | grep -F -- " $(printf '%s' "$found" | cut -d' ' -f2)" | cut -d' ' -f1)"
    [ -z "$owner" ] || fail "This key is already in use by $owner."

    append_key "$type $key $name" || fail "The list of keys could not be changed."
    say "$name can connect now."
    invitation "$name"
}

remove() {
    local name="$1" lines
    case "$name" in
        SHA256:*) lines="$(list_keys | awk -v code="$name" '$2 == code { print $3 }')" ;;
        *) check_name "$name"
           lines="$(list_keys | awk -v name="$name" 'tolower($1) == tolower(name) { print $3 }')" ;;
    esac
    [ -n "$lines" ] || fail "There is no one called $name. See ./people.sh list"
    if ! (umask 077; awk -v lines="$(printf '%s' "$lines" | tr '\n' ' ')" \
            'BEGIN { split(lines, n, " "); for (i in n) gone[n[i]] = 1 } !(NR in gone)' "$KEYS" > "$KEYS.new") ||
       ! mv "$KEYS.new" "$KEYS"; then
        fail "The list of keys could not be changed."
    fi
    close_tunnels
    say "$name can no longer connect. Open tunnels were closed, so other people need to run their command again."
}

invite() {
    check_name "$1"
    has_name "$1" || fail "There is no one called $1. See ./people.sh list"
    invitation "$1"
}

[ -f "$KEYS" ] && [ -f "$SSH_DIR/host_key.pub" ] || fail "Run ./install.sh first."

case "${1:-}" in
    add)    [ $# -eq 3 ] || usage; add "$2" "$3" ;;
    remove) [ $# -eq 2 ] || usage; remove "$2" ;;
    invite) [ $# -eq 2 ] || usage; invite "$2" ;;
    list)   if [ -s "$KEYS" ]; then list_keys | cut -d' ' -f1,2; else say "No one has access yet, except on this Mac."; fi ;;
    *)      usage ;;
esac
