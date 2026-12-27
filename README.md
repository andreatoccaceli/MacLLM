# local-chat

A private chatbot that runs on your Mac. The model runs in [Ollama](https://ollama.com), the chat opens in your browser, and people you approve can use it from their own computers with an SSH key. Nothing you write is sent to an outside service.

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

### From outside your home

1. In your router's settings, forward TCP port 2222 to this Mac.
2. Put your home's public address in `.env`, as `SSH_ADDRESS=...`. The messages from `people.sh` will then use it.

Some internet providers share one public address among several customers, and forwarding cannot work there. Your public address may also change from time to time.

## Everyday use

| To do this | Run |
| --- | --- |
| Change the model | `./install.sh` |
| Apply a change made in `.env`, or an update | `./install.sh --keep-model` |
| Back up the chats | `sqlite3 data/chat.db ".backup chats-backup.db"` |
| Remove local-chat | `./uninstall.sh` |

`.env` holds the settings, each with an explanation.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| "Ollama is not answering" | Open the Ollama app |
| The page does not open on this Mac | Look at the end of `data/logs/server.log` |
| `Permission denied (publickey)` | Check that `./people.sh list` shows the key. If it does, run `./install.sh --keep-model`, which repairs the folder's permissions |
| `Connection refused` or a timeout | Check the address and that the Mac is on. The end of `data/logs/ssh.log` may say more |
| `Address already in use` on the other computer | Something there uses port 8000. Change the first 8000 in the command to 8001 and open `http://localhost:8001` |
| Answers are slow | Close other large apps on the Mac. `ollama ps` should say `100% GPU` |

## For developers

```
cd backend
uv run pytest
```

The tests run the real server against a stand-in for Ollama. The libraries in `frontend/vendor` are unmodified copies apart from removed source map links, and their licences are in `LICENSES.txt`.
