# local-chat

A private chatbot that runs on your Mac. The model runs in [Ollama](https://ollama.com), the chat opens in your browser, and people you approve can use it from their own computers with an SSH key. Nothing you write is sent to an outside service, unless you switch on web search for a chat.

Everyone who can connect shares the same chats. [DESIGN.md](DESIGN.md) explains how it works and why.

## Install

You need a Mac with Apple silicon, macOS 14 or newer, and Ollama installed and open.

Put this folder in your home folder. macOS does not let background programs read Desktop, Documents or Downloads. Then, in Terminal:

```
cd ~/local-chat
./install.sh
```

The installer asks which model to use, sets everything up, tests it and opens the chat at <http://localhost:8000>. It does not ask for an administrator password.

If macOS refuses to run the script because the folder was downloaded, run this once and try again:

```
xattr -dr com.apple.quarantine ~/local-chat
```

After a restart, log in to the Mac and the chat comes back by itself. Ollama must start too: turn on "Launch at login" in its settings, or add it under System Settings > General > Login Items.

## Let someone in

1. They run `ssh-keygen -t ed25519`, press Enter at each question, and send you the text of the file `id_ed25519.pub`. It is in the `.ssh` folder of their home folder. The file **without** `.pub` is private and must stay on their computer.
2. You run this, with their text between the quotes:

```
./people.sh add giulia "ssh-ed25519 AAAA..."
```

3. Send them the message it prints. It has the command that connects them.

`./people.sh list` shows who has access. `./people.sh remove giulia` takes it away at once.

A key opens the chat and nothing else on your Mac. It also lets the person read, continue and delete every chat.

### From other networks

People far away can connect once your router lets them through. It is free, and you do this once, with the Mac on its usual router.

1. **Update macOS** in System Settings > General > Software Update. The SSH server comes with macOS, and an open port needs its latest fixes.
2. Sign in at [DuckDNS](https://www.duckdns.org), add a name, and copy the token.
3. Run `./internet.sh` and paste the name and the token. Your home's internet address can change, and from now on the Mac updates the name by itself.
4. In your router's settings, reserve the Mac's address at home and forward TCP port 2222 to it. `internet.sh` prints the values.
5. Run `./people.sh invite giulia` to get the new message for someone who already has access.
6. Test from another network, such as a phone's hotspot.

If the router's own internet address (WAN) differs from the one `internet.sh` shows, your provider shares one address among customers and port forwarding cannot work.

Anyone who knows the DuckDNS name can look up your home's internet address. To close access, remove the router's rule. `./internet.sh off` stops updating the name.

## Web search

Turn on **Search the web** beside the message box. The model can then search DuckDuckGo and open pages before it answers, and the answer links to them. No account or key is needed. The switch starts off in every chat.

While it is on, DuckDuckGo receives the search words, which the model writes from your chat, and the websites it opens see your home's internet address. The chats themselves stay on the Mac.

- Each message allows up to 3 searches or pages, and such answers take longer.
- `./test-search.sh` asks 8 questions to show how well the model uses it.
- In `.env`, `SEARCH_REGION=it-it` prefers Italian results, and `WEB_SEARCH=false` removes the switch.

## Everyday use

| To do this | Run |
| --- | --- |
| Change the model | `./install.sh` |
| Apply a change made in `.env`, or an update | `./install.sh --keep-model` |
| Back up the chats | `sqlite3 data/chat.db ".backup chats-backup.db"` |
| Remove the copy of the chats made before the web search update | `rm data/chat.db.before-version-1` |
| Print someone's instructions again | `./people.sh invite giulia` |
| Remove local-chat | `./uninstall.sh` |

`.env` holds the settings, each with an explanation.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| "Ollama is not answering" | Open the Ollama app |
| The page does not open on this Mac | Look at the end of `data/logs/server.log` |
| `Permission denied (publickey)` | Check that `./people.sh list` shows the key. If it does, run `./install.sh --keep-model`, which repairs the folder's permissions |
| `Connection refused` or a timeout | Check that the Mac is on. From another network, check the router's rule for port 2222. On the same network as the Mac, use its `.local` name. The ends of `data/logs/ssh.log` and `data/logs/upkeep.log` may say more |
| `Address already in use` on the other computer | Something there uses port 8000. Change the first 8000 in the command to 8001 and open `http://localhost:8001` |
| "DuckDuckGo is refusing automatic searches" | Wait a few minutes. It limits programs that search often |
| There is no "Search the web" switch | Run `./install.sh --keep-model` and read the line "Web search" |
| Answers are slow | Close other large apps on the Mac. `ollama ps` should say `100% GPU` |

## For developers

```
cd backend
uv run pytest
```

The tests run the real server against a stand-in for Ollama. The libraries in `frontend/vendor` are unmodified copies apart from removed source map links, and their licences are in `LICENSES.txt`.
