#!/bin/bash
# Asks the chat 8 questions that need the web. It takes 10 minutes or more.
set -u
. "$(dirname "$0")/ssh/common.sh"
cd "$DIR/backend" || exit 1
[ -x .venv/bin/python ] || fail "Run ./install.sh first."
exec .venv/bin/python -m tests.try_search
