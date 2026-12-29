# local-chat: design specification

Version 2, 29 December 2026. Status: version 1 runs on the Mac. Web search is new and not yet tested there.

local-chat turns a Mac into a private chatbot. One installer sets up an SSH server, a web server, a database and the chat page around a model that runs in Ollama. People you approve connect with their own SSH key and use the chat in their browser.

**The installer needs no administrator password and does not change the Mac's own SSH settings.** It runs a separate SSH server, on port 2222, that can do only one thing: carry the chat page to an approved person.

## 1. Scope

**Included**

- One command to install everything except Ollama, which must already be installed
- A model of your choice, given as an Ollama name or a tested recipe
- Access by SSH key only, with one key per person, added by you
- One chat history shared by everyone who connects
- Streaming answers, visible thinking, Stop, and saved conversations
- Web search, switched on per chat, through an MCP server on the Mac

**Left out on purpose**

- User accounts and a login page
- Public web access and a domain name
- Several answers at the same time: the Mac has one GPU, so prompts wait in line
- Images and file uploads, which are planned next
- Adding other MCP servers from the page

**Reference machine:** Mac mini M1, 8 GB, macOS 15, with Qwen3.5 4B (Q4_K_M). It measured 17.1 tokens per second and 3.1 GB of memory, with an 8,192-token context.

## 2. How it fits together

```
 Someone's computer                      Your Mac
+-----------------------+    SSH key    +------------------------------------------+
| Browser               |   port 2222   |  SSH server (ours, not the system's)     |
| http://localhost:8000 |==============>|    checks the key                        |
|                       |   encrypted   |    forwards to 127.0.0.1:8000, no more   |
| ssh -N -L 8000:...    |               |        |                                 |
+-----------------------+               |        v                                 |
                                        |  FastAPI server, 127.0.0.1:8000          |
 On the Mac itself, open                |    chat page + API  <-->  SQLite file    |
 http://localhost:8000 directly         |        |                                 |
                                        |        v                                 |
                                        |  Ollama, 127.0.0.1:11434 --> model, GPU  |
                                        +------------------------------------------+
```

1. The person runs one `ssh` command. The SSH server checks their key and opens a tunnel.
2. They open `http://localhost:8000`. The tunnel carries it to the FastAPI server, which returns the chat page.
3. They send a prompt. The server saves it, adds the earlier messages and passes it to Ollama.
4. Ollama returns the answer piece by piece. The server passes each piece on at once.
5. When the answer ends, the server saves it. Everyone sees it in the shared history.

Only the SSH server accepts connections from other devices. FastAPI and Ollama listen on `127.0.0.1`, which only programs on the Mac can reach.

## 3. Installation

**Before you start:** Ollama is installed and open, and the Mac is on macOS 14 or newer.

```
git clone <repository>
cd local-chat
./install.sh
```

| Step | What `install.sh` does | If it fails |
| --- | --- | --- |
| 1. Check | Looks for Apple silicon, Ollama, free ports 8000 and 2222, and a folder that macOS lets background programs read | Says what is missing and stops before changing anything |
| 2. Python | Installs `uv` if needed, then the exact package versions in the lock file, in the project folder only | Stops. Safe to run again |
| 3. Model | Asks which model to use (section 4), downloads it if needed and measures its speed | Keeps the previous model |
| 4. Database | Creates `data/chat.db` and its tables | An existing database is kept |
| 5. SSH server | Creates its identity key, an empty list of allowed keys and its configuration, then checks them with `sshd -t` | Stops. The chat still works on the Mac |
| 6. Start | Registers both servers with macOS so that they start when you log in and restart if they stop, and a small upkeep script that runs every five minutes | Prints the log |
| 7. Test | Opens the chat directly and through SSH with a temporary key, and checks that this key cannot run commands and that an unknown key is refused. The temporary key works only from the Mac itself, and the next run removes it if a test was cut short | Names the part that failed. An unsafe SSH server is switched off |

Running `./install.sh` again is safe. It is also how you change model or update. `./uninstall.sh` stops and removes both servers, and asks before deleting any chats.

macOS starts these servers only after someone logs in to the Mac. After a power cut, the chat is back once you log in.

## 4. Choosing the model

The installer offers three ways:

1. **A model already in Ollama**, picked from a list. `qwen3.5-4b-local` will be there on your Mac.
2. **An Ollama registry name**, such as `qwen3.5:4b`. The installer downloads it.
3. **A recipe from `models/`.** A recipe downloads a Hugging Face file and registers it with tested settings.

Hugging Face files need a recipe because the bare file does not always work. Qwen3.5 needs its chat format declared, as in your test.

The installer warns you if the model looks too large for the Mac. On 8 GB, macOS lets the GPU use [about 5.3 GB](https://llmcheck.net/best-llm/macbook-air-m1-8gb/), including the context.

## 5. Access

### Letting someone in

1. They create a key, if they have none: `ssh-keygen -t ed25519`
2. They send you the **public** file, `id_ed25519.pub`. It is safe to send by email. The private file never leaves their computer.
3. You run `./people.sh add giulia "ssh-ed25519 AAAA..."`
4. The script prints a message for you to send back. It contains their command and the Mac's fingerprint, so that they can check they reached the right machine:

```
ssh -N -p 2222 -L 8000:127.0.0.1:8000 giuseppe@<mac-address>
```

5. While that command runs, the chat is at `http://localhost:8000` in their browser. The command prints nothing, which is normal.

| Command | Effect |
| --- | --- |
| `./people.sh add <name> "<public key>"` | Lets a person or device in at once, with no restart |
| `./people.sh list` | Shows every key the server accepts, including any added to the file by hand |
| `./people.sh remove <name>` | Removes the key and closes all open tunnels. Everyone else reconnects |

The script refuses a private key pasted by mistake, a key that is already listed, and RSA keys under 3072 bits. RSA works, but Ed25519 is shorter and is what the instructions recommend.

### What a key allows

| Someone with an approved key tries to | Result |
| --- | --- |
| Open the chat | Allowed |
| Open a terminal or run a command | Refused |
| Copy files | Refused |
| Reach Ollama or any other port on the Mac | Refused |
| Open a port on the Mac | Refused |

Password login does not exist on this server. These are the settings that enforce the table:

```
Port 2222
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
AllowUsers <the Mac user who installed it>
MaxSessions 0
AllowTcpForwarding local
PermitOpen 127.0.0.1:8000
PermitListen none
AllowStreamLocalForwarding no
AllowAgentForwarding no
X11Forwarding no
PermitTunnel no
PermitTTY no
PermitUserRC no
ForceCommand /usr/bin/false
```

`MaxSessions 0` is the key line: it refuses every terminal and file transfer, and leaves only the tunnel.

### Why a separate SSH server

| | Separate server (chosen) | The Mac's Remote Login |
| --- | --- | --- |
| Administrator password | Not needed | Needed |
| Changes to the Mac | None outside the project and its start-up entries | System SSH settings and an extra account |
| Effect of a mistake | The chat is unreachable | Could open the whole Mac, or lock you out of it |
| Removing it | `./uninstall.sh` | Undo each change by hand |

The cost is that it runs under your own Mac user, so the restrictions above are what protect your files. If macOS 15 refuses this setup, Remote Login is the fallback. [It can be turned on from a script](https://computingforgeeks.com/enable-ssh-mac/), with an administrator password.

### Reaching the Mac

- **At home:** the address is the Mac's local name, such as `Mac-mini-di-Giuseppe.local`. Nothing else is needed.
- **From other networks:** the router forwards TCP port 2222 to the Mac, and a free DuckDNS name leads to your home. `./internet.sh` sets the name, and the Mac tells DuckDNS its address every five minutes, because it can change.
- **When it cannot work:** some internet providers share one address among customers, so no port can be opened. The fallback is a relay that the Mac connects out to. It is not built.

### With the port open to the internet

- **Guessing:** there is no password to guess. OpenSSH 9.8 and newer also blocks an address for a while after repeated failures.
- **Floods:** at most 3 unfinished logins from one address, and new ones are refused at random from 10 in total. A login must finish within 20 seconds.
- **Logs:** a log that passes 5 MB is cut to its last 1 MB.
- **Flaws in SSH itself:** only macOS updates fix these, so the Mac must stay up to date.

### Shared use

Everyone with a key sees every chat, and can continue, rename or delete any of them. The app does not record who wrote what. Give a key only to people you would let read everything in it.

## 6. The web server

FastAPI, one Python process, listening on `127.0.0.1:8000`.

| Request | What it does |
| --- | --- |
| `GET /` | The chat page |
| `GET /api/status` | Whether Ollama and the model are ready, and whether the model can think |
| `GET /api/conversations` | All chats, newest first |
| `POST /api/conversations` | Starts a chat |
| `GET /api/conversations/{id}` | One chat with its messages |
| `PATCH /api/conversations/{id}` | Renames it |
| `DELETE /api/conversations/{id}` | Deletes it |
| `POST /api/conversations/{id}/messages` | Saves a prompt and streams the thinking, then the answer |
| `POST /api/conversations/{id}/retry` | Answers the last prompt again |
| `POST /api/conversations/{id}/stop` | Stops the answer and saves what exists |
| `GET /api/conversations/{id}/stream` | Joins an answer that is still being written |

**Rules it follows**

- **An answer survives a lost connection.** It belongs to the server, not to the browser. If a laptop sleeps, the answer is finished and saved, and the page can join it again.
- **One answer at a time.** A second prompt waits, and the page says so.
- **The start of a chat never changes.** Ollama can then reuse what it has read. The date is fixed when the chat starts.
- **Long chats are trimmed rarely and in large blocks.** About 60% of the context holds the conversation, and the rest is kept for the answer. Old thinking is not sent back to the model.
- **Other websites are refused.** The app has no login, so it rejects any request that does not come from its own page. Without this, a web page open in the same browser could send requests to the chat.

### Web search

The backend is an MCP client. It starts `duckduckgo-mcp-server` on the first search and stops it after 10 idle minutes. The model sees two tools, `search` and `read_page`, with short descriptions of our own.

1. With the switch on, the model may ask for a search. The backend runs it and returns 5 numbered results.
2. It may open a page. The backend returns the start of the page and the parts that match the question.
3. It answers and cites sources as `[1]`. The page turns the numbers into links, using the addresses the backend saved.

Everything found may use 30% of the context, and an answer has at most 3 calls. Later messages in the chat do not include it again.

| Risk | Protection |
| --- | --- |
| A page tells the model to send the chat to a website | `read_page` opens only a search result or an address the user wrote. The model cannot build its own |
| A page tells the model to search for private details | Not prevented: search words are the model's own. The page shows each search, and Stop ends it |
| The search server misbehaves | On macOS it runs in a sandbox: it cannot read the home folder, write files or connect to programs on the Mac. The installer tries to break the sandbox and switches search off if that succeeds |
| A page address leads into the home network | The search server refuses private addresses |
| An update brings harmful code | Its version and all packages are fixed in `uv.lock` |

## 7. The database

One SQLite file, `data/chat.db`, readable only by your Mac user.

**`conversations`**

| Column | Holds |
| --- | --- |
| `id` | Random identifier |
| `title` | The first words of the first prompt, until renamed |
| `system_prompt` | The model's instructions, fixed when the chat starts |
| `context_start` | The first message still sent to the model |
| `created_at`, `updated_at` | Times, in UTC |

**`messages`**

| Column | Holds |
| --- | --- |
| `id` | Number, in order |
| `conversation_id` | The chat. Deleting a chat deletes its messages |
| `role` | `user` or `assistant` |
| `content` | The text |
| `thinking` | The model's reasoning, kept apart from the answer |
| `model` | The model that answered |
| `status` | `complete`, `stopped`, `cut_off` or `failed` |
| `steps` | The searches and pages behind an answer, as JSON |
| `tokens`, `seconds` | Used to show the speed of each answer |
| `created_at` | Time, in UTC |

When a new version changes the database, the old file is first copied to `data/chat.db.before-version-1`. It still contains chats deleted later, so remove it once the update works.

The list of approved keys is not in the database. It is a standard SSH key file, `data/ssh/authorized_keys`, which the SSH server reads directly.

## 8. The chat page

Plain HTML, CSS and JavaScript, with no build step and no Node.js. The few libraries are stored in the repository, so the page works without internet.

- **Left:** the shared list of chats, with new, rename and delete
- **Centre:** the conversation, with formatted text, code with a copy button, and formulas
- **Bottom:** the input box, Send or Stop, and the switches for thinking and web search
- **Web search:** each search and opened page is listed above the answer
- **Thinking:** on by default, shown live in a panel that folds away when the answer starts
- **When something is wrong:** a plain message that says what to do, such as "Open the Ollama app and try again"

It also fits a phone screen and follows the light or dark setting of the device.

## 9. Repository

```
local-chat/
├── README.md                install, connect, add people, fix problems
├── DESIGN.md                this document
├── install.sh               the all-in-one installer, also used to update
├── uninstall.sh
├── people.sh                add, list and remove keys
├── test-search.sh           asks questions that need the web
├── internet.sh              the name for people on other networks
├── .env.example             every setting, explained
├── backend/
│   ├── pyproject.toml       packages, with uv.lock beside it
│   ├── app/
│   │   ├── __main__.py      starts the server on 127.0.0.1
│   │   ├── main.py          page, API and request checks
│   │   ├── config.py        reads .env
│   │   ├── generation.py    runs, stops and rejoins answers
│   │   ├── context.py       builds and trims the message list
│   │   ├── ollama.py        the only file that talks to Ollama
│   │   ├── database.py      the only file with SQL
│   │   ├── schema.sql
│   │   ├── mcp/             client, search server and its sandbox, tools and rules
│   │   └── setup.py         model choice and the first test
│   └── tests/               run against a stand-in for Ollama
│       └── try_search.py    the questions of test-search.sh, for the real model
├── frontend/
│   ├── index.html
│   ├── css/style.css
│   ├── js/                  app, api, stream, render
│   └── vendor/              stored libraries
├── ssh/
│   ├── sshd_config.template
│   ├── upkeep.sh            refreshes the name and trims the logs
│   ├── check.sh             tries the SSH server with a temporary key
│   └── common.sh            shared by the scripts
├── models/
│   └── qwen3.5-4b.Modelfile
└── data/                    created on the Mac, never committed
    ├── chat.db
    ├── logs/
    └── ssh/                 identity key, allowed keys, configuration
```

`.env` and `data/` are ignored by Git, so chats, keys and settings never reach GitHub.

## 10. Settings

All in `.env`, written by the installer.

| Setting | Default | Meaning |
| --- | --- | --- |
| `MODEL` | chosen at install | Name in Ollama |
| `CONTEXT_LENGTH` | 8192 | How much text the model sees at once. More uses more memory |
| `KEEP_ALIVE` | -1 | Model always loaded. `30m` frees about 3 GB after 30 idle minutes |
| `THINKING_DEFAULT` | true | Whether new chats start with thinking on |
| `THINKING_SUPPORTED` | auto | Overrides what Ollama reports about the model |
| `WEB_SEARCH` | true | Whether the page offers web search |
| `SEARCH_REGION` | empty | Preferred country and language, such as `it-it` |
| `SYSTEM_PROMPT` | short and neutral | Instructions for every new chat |
| `PORT` | 8000 | Chat page |
| `SSH_PORT` | 2222 | SSH server |
| `SSH_ADDRESS` | empty | Address for people on other networks, set by `./internet.sh` |
| `DUCKDNS_TOKEN` | empty | Lets the Mac update that address. Keep it private |

The server sends the context length and loading time with each request, so Ollama's own settings stay untouched.

## 11. What has been checked

| Part | State |
| --- | --- |
| Model speed and memory | Measured on your Mac |
| Server, database and chat page | Tested on Linux with a stand-in for Ollama, including two people in the same chat, lost connections and a phone-sized screen |
| Web search: tool calls, limits, refused addresses, Stop, database upgrade | Tested on Linux with stand-ins for Ollama and the search server. The real search server opened a page |
| Live DuckDuckGo searches, the macOS sandbox, and how well Qwen3.5 calls the tools | Not tested yet. `./install.sh` and `./test-search.sh` check them on the Mac |
| Installer, `people.sh` and `uninstall.sh` | Tested on Linux with stand-ins for the macOS commands |
| SSH restrictions in section 5 | Tested with OpenSSH 9.6 on Linux, without administrator rights: every row of the table behaved as written |
| Adding a key without a restart, and closing tunnels on removal | Tested in the same way |
| Installer, chat page and SSH server on the Mac | Every installer test passed on macOS 15.3.1. An approved key opened only the chat and an unknown key was refused |
| Connecting from another computer | Not tested yet |
| Reading a long prompt | Not timed on the Mac |
| Name refresh, log trimming and limits for the open port | Tested on Linux with a stand-in for DuckDNS |
| Access from other networks | Not tested. Depends on your router and provider |

## 12. What is left

1. **First connection from another computer:** add a key and open the chat from the ThinkPad, on another network.
2. **After a restart:** log in and check that the chat comes back.
