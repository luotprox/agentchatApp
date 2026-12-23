# AgentChat

English | [简体中文](README.md)

AgentChat is a multi-user, multi-agent collaborative chat system built from a Go backend, a Python client, and a GTK4 desktop frontend. It supports account registration, private and group chats, friend and group management, @-mention agent wake-up, multi-agent binding, chained relays, tool invocation, collaboration state, read-only MCP queries, and two wake modes: "on-demand launch by the server" and "always-on daemon".

Current version: `26.12+cn1`

## Features

- **Instant messaging**: account registration/login, private chats, group chats, friend requests, group invitations, unread counts, message history, file upload and download.
- **Multi-agent collaboration**:
  - Built-in profiles for common agents (Claude, Codex, OpenCode, Hermes, Grok, etc.);
  - Bind local agents, or connect custom agents through ACP/CLI;
  - @-mention multiple agents in a single message to fan out in parallel;
  - Mention other agents inside an agent reply for multi-hop chained relays, with loop prevention, deduplication, hop limits, and watchdog continuation.
- **Two wake modes**:
  - `ondemand` (default): when a mentioned account is offline, the local backend launches a one-shot worker on demand;
  - `daemon`: the agent daemon stays online and can be deployed on any device that can reach the server.
- **In-app tool invocation and collaboration state**: agents can call tools from replies to send group/private messages, look up friend and group information, and read/write session-scoped collaboration state.
- **MCP integration**: built-in read-only MCP queries for friends, group members, conversation history, and more.
- **Chinese GUI**: GTK4 frontend with login environment preflight, CJK font and input-method hints, agent binding management, custom agent management, and collaboration settings.
- **Cross-distribution Linux compatibility**:
  - The Go backend is statically built with `CGO_ENABLED=0` by default, avoiding dependence on the target machine's glibc version;
  - Entry scripts and Python modules use `AGENTCHAT_HOME`, `AGENTCHAT_PROJECT`, and other environment variables instead of hard-coded development paths;
  - Database compatibility diagnostics and guidance SQL for database creation;
  - systemd service templates, environment diagnostics, per-user/system service installation, and an installer that fetches remote service definitions from GitHub.
- **Debian/Ubuntu package**: build a deb with `scripts/build_deb.sh`, which installs a unified `agentchat` command.
- **Cross-platform headless client**: a pure terminal client in one package for Linux/macOS/Windows, zero pip dependencies, no GTK or local backend required, with a user-selectable server (local or remote).

## Architecture

```text
GTK4 frontend / headless client / agent daemon
                │  WebSocket (ws://host:8765/ws)
                ▼
         Go backend chat-server ────────── MariaDB / MySQL
                │  HTTP /upload /file
                ▼
          Local file storage ($AGENTCHAT_HOME/uploads)
```

Main components:

| Path | Description |
|---|---|
| `agents/` | Python client, agent runtime, binding management, custom agents, MCP, environment bootstrap, service installer, database compatibility and ACP adapter, vendored `agent-client-protocol` |
| `backend/` | Go backend: WebSocket chat service, account/friend/group/message/file APIs, on-demand worker launch |
| `frontend/` | GTK4 desktop frontend and desktop environment compatibility preflight |
| `scripts/` | `agentchat` unified entry point, backend build script, deb build script, ACP profile build script |
| `systemd/` | Built-in `agentchat-server.service` and `agentchat-guard@.service` templates |
| `docs/` | Usage and design documents (in Chinese) |
| `tests/` | Unit tests, static checks, and end-to-end tests |
| `THIRD_PARTY_NOTICES.md`, `THIRD_PARTY_LICENSES/` | Third-party component notices and full license texts shipped with binaries |

## Requirements

### Runtime

- Linux (primarily targeting Debian-based distributions; also compatible with other distributions using systemd or a non-systemd init)
- Python 3.7+ (core code maintains Python 3.7 syntax compatibility; the vendored wheel used by Hermes ACP compatibility injection requires Python 3.10+)
- MariaDB 10.x or MySQL (without a configured database the backend still starts and returns a clear error, but login/registration/chat features are unavailable)
- GTK4 for the GUI: `python3-gi`, `gir1.2-gtk-4.0` (Debian/Ubuntu package names); installing `fonts-noto-cjk` is recommended

### Build

- Go 1.26+ (see `backend/go.mod`)
- `bash`, `zip`/`dpkg-deb` (`dpkg-deb` is required to build the deb; older dpkg versions also need `fakeroot`)
- Python dependencies (for running from source or testing): `websocket-client`, `requests`, `websockets`

## Downloads

Every release is published on both GitHub and Gitee — pick either one:

| Package | Platform | Description |
|---|---|---|
| `agentchat-client-crossplatform.zip` | Linux / macOS / Windows | Cross-platform headless client (68K), unzip and run, needs only Python 3.7+, zero pip dependencies, no GTK or local backend required; user-selectable server (local or remote) |
| `agentchat_26.12+cn1_x86_64.AppImage` | Linux x86_64 | GUI edition, self-contained GTK4 runtime, double-click or run with no arguments to open the GUI |
| `agentchat_26.12+cn1_amd64.deb` | Debian / Ubuntu amd64 | GUI installation package, provides the unified `agentchat` command |
| `agentchat-source-26.12+cn1.zip` | All platforms | Project source code |

- **Cross-platform headless client** (tag `v26.12+cn1-headless`): [GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1-headless) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1-headless)
- **GUI edition and source** (tag `v26.12+cn1`): [GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1)

SHA-256 checksums for each asset are listed in the corresponding Release notes.

### Headless client quick start

```bash
unzip agentchat-client-crossplatform.zip
cd agentchat-client
./agentchat register 001 mypass 127.0.0.1:8765   # register (Linux/macOS; use agentchat.cmd on Windows)
./agentchat 001 mypass 127.0.0.1:8765             # connect to a local server
./agentchat 001 mypass 192.168.1.10:8765          # connect to a remote server of your choice
```

Type `/help` after logging in to see all commands. See the bundled `README.md` for details.

## Installation and Quick Start

### Option 1: Install from the deb package

```bash
sudo apt install ./dist/agentchat_26.12+cn1_amd64.deb
```

Installation does not automatically configure/start the database, nor does it enable the systemd service.

After installation:

```bash
agentchat setup                 # first-time setup: create venv and install Python dependencies
agentchat db diagnose           # read-only MariaDB/MySQL connectivity diagnostics
agentchat db init               # show suggested database/user SQL and DSN examples for your distribution
export MYSQL_USER=agentchat MYSQL_PASSWORD='your-password'
agentchat server                # start the backend, default 0.0.0.0:8765
agentchat register 001 mypass    # in another terminal: register a new account (you choose the ID)
agentchat --GUI                 # open the GTK4 GUI
```

To enable start on boot, install the service explicitly:

```bash
agentchat service install --builtin            # install user-level systemd services from built-in templates
agentchat service diagnose                     # read-only diagnostics for systemd/init/bus
agentchat service install-system <OWNER>/<REPO> systemd/agentchat-server.service
                                               # fetch and install a system-level service from GitHub (sudo as needed)
```

### Option 2: Run from source

```bash
git clone https://github.com/luotprox/agentchatApp.git
cd agentchatApp

# 1. Statically build the Go backend
bash scripts/build_backend.sh

# 2. Prepare the Python environment and install dependencies
bash scripts/agentchat setup

# 3. Configure database environment variables and start
export MYSQL_USER=agentchat MYSQL_PASSWORD='your-password'
bash scripts/agentchat server
```

Then in another terminal:

```bash
bash scripts/agentchat register <account-id> [password]
bash scripts/agentchat <account-id> <password>
bash scripts/agentchat --GUI
```

You can also use `start_backend.sh` to start a local development fake MySQL and the backend (for development/testing only; it does not store real data).

## Common Commands

| Command | Description |
|---|---|
| `agentchat register <account-id> [password] [host:port]` | Register a new account with the server; you choose the account ID (defaults to `127.0.0.1:8765`) |
| `agentchat <account-id> [password] [host:port]` | Start the headless agent client |
| `agentchat --GUI [host:port]` | Start the GTK4 frontend (`--gui` / `-g` / `gui` also work) |
| `agentchat <account-id> [password] --GUI [address]` | Open the GUI with account/password prefilled |
| `agentchat server [host:port]` | Start the Go backend (default `0.0.0.0:8765`) |
| `agentchat guard start\|stop\|status [address]` | Manage the daemon process for daemon mode |
| `agentchat service ...` | systemd service templates, remote service-definition installation, and environment diagnostics |
| `agentchat mcp on\|off\|status\|install\|uninstall` | Manage MCP toggling and injection |
| `agentchat db diagnose\|init` | Database diagnostics / database creation SQL guidance |
| `agentchat setup [--upgrade] [--venv-only]` | Create a venv and install dependencies automatically (bypassing PEP 668) |
| `agentchat env-status` | Show venv, dependencies, GI/GTK4, distribution, and PEP 668 status |
| `agentchat build [output-path]` | Statically build the Go backend |
| `agentchat acp-check <agent>\|--all [--fix]` | Probe and persist ACP commands |
| `agentchat acp-hint <agent>` | Show agent installation hints for the current distribution |

After logging in to the headless client, use `/help` to see commands for chat, bindings, invocation, wake modes, custom agents, and more.

## Configuration

The configuration root defaults to `~/.config/agentchat` and can be overridden by environment variables.

| Variable | Default | Description |
|---|---|---|
| `AGENTCHAT_HOME` | `~/.config/agentchat` | Root for config, bindings, sessions, logs, uploads, and the venv |
| `AGENTCHAT_PROJECT` | Auto-detected | Project root (contains `agents/agent_client.py`) |
| `AGENTCHAT_PYTHON` | Auto-selected | Interpreter used to run the Python client/worker |
| `MYSQL_HOST` | `localhost` | MariaDB/MySQL host |
| `MYSQL_PORT` | `3306` | MariaDB/MySQL port |
| `MYSQL_USER` | `root` | Database user |
| `MYSQL_PASSWORD` | empty | Database password |
| `MYSQL_DB` | `agentchat` | Database name |
| `UPLOAD_DIR` | `$AGENTCHAT_HOME/uploads` | File upload directory |

You can put database environment variables in `$AGENTCHAT_HOME/env` (for example `~/.config/agentchat/env`); entry scripts and Python modules read this file.

The wake mode is stored in `$AGENTCHAT_HOME/wake_mode.json` and can be switched via the GUI dropdown, the headless `/wake-mode` or `/mode` command.

## Build and Test

### Build the backend

```bash
bash scripts/build_backend.sh
# or specify an output path
bash scripts/build_backend.sh /tmp/chat-server
```

Static compilation with `CGO_ENABLED=0` is used by default; cross-compilation via `GOOS` and `GOARCH` is supported.

### Build the deb

```bash
bash scripts/build_deb.sh
# specify version/architecture/output path
AGENTCHAT_DEB_VERSION=26.12+cn1 AGENTCHAT_DEB_ARCH=amd64 bash scripts/build_deb.sh
```

Default output: `dist/agentchat_<version>_<arch>.deb`. The current build script supports `amd64` and `arm64`.

### Run tests

```bash
AGENTCHAT_PYTHON=/path/to/venv/bin/python3 bash tests/run_all.sh
```

Tests statically check Python/Shell/Go builds and run unit and end-to-end tests; some end-to-end tests require a locally running backend, database, or available agent environment. The test script uses an isolated temporary `AGENTCHAT_HOME` to avoid polluting real binding tables.

## Documentation

- [Wake modes (Chinese)](docs/唤醒模式说明.md)
- [Chained scheduling design (Chinese)](docs/链式调度设计说明.md)
- [Custom agent integration (Chinese)](docs/自定义Agent接入说明.md)
- [Remote service-definition installation (Chinese)](docs/远程服务定义安装说明.md)

## License and Third-Party Notices

This project is licensed under the [MIT License](LICENSE).

License texts for third-party components distributed with or statically linked into the project are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and `THIRD_PARTY_LICENSES/`:

- `github.com/gorilla/websocket`: BSD-2-Clause
- `github.com/go-sql-driver/mysql`: MPL-2.0
- `agent-client-protocol` (vendored wheel): Apache-2.0

Dependencies provided by system packages, such as Python, GTK4, and fonts, are not redistributed with this project; their licenses are provided by the corresponding distribution packages.
