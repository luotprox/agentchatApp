# AgentChat

English | [简体中文](README.md)

AgentChat is a multi-user, multi-agent collaborative chat system built from a **Java 21 backend, a Python client, and a GTK4 desktop frontend**. Python powers the headless agent client, agent runtime, ACP/MCP adapters, and GTK4 GUI; the backend is Java 21 (the legacy Go backend is commented out and disabled, kept only for protocol reference). It supports account registration, private and group chats, friend and group management, @-mention agent wake-up, multi-agent binding, chained relays, tool invocation, collaboration state, read-only MCP queries, and two wake modes: "on-demand launch by the server" and "always-on daemon".

Current version: `26.12+cn1` (Java backend release: GitHub `v26.12+cn1-java` / Gitee `v26.12-cn1-java`)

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
- **Chinese GUI**: GTK4 frontend with login environment preflight, CJK font and input-method hints, agent binding management, custom agent management, and collaboration settings; the chat input has a 280px minimum width so buttons stay usable on narrow windows.
- **Self-contained Java distribution & cross-distribution compatibility**:
  - The backend ships as a Maven shade jar plus a `jlink` trimmed JRE, so the target machine needs no JDK/JRE and is insulated from host Java/glibc differences (matching the portability of the former Go static binary);
  - Uses the official MariaDB JDBC driver (`jdbc:mariadb://`) while keeping the `MYSQL_*` environment variable names; WebSocket idle timeout is disabled so long ACP reasoning never drops a connection;
  - The deb declares `Depends: mariadb-server` and its `postinst` idempotently creates the `agentchat` database and user; the backend auto-creates all tables on startup, so no manual SQL is needed;
  - Entry scripts and Python modules use `AGENTCHAT_HOME`, `AGENTCHAT_PROJECT`, and other environment variables instead of hard-coded development paths; systemd service templates, environment diagnostics, and a remote service-definition installer are included;
  - Supports a host application-server topology: bind the backend to `0.0.0.0:8765`, and point pure clients in a VM/LAN at the host IP — no socat relay or port forwarding required.
- **Debian/Ubuntu package**: build a deb with `scripts/build_deb.sh`, which installs a unified `agentchat` command.
- **Cross-platform headless client**: a pure terminal client in one package for Linux/macOS/Windows, zero pip dependencies, no GTK or local backend required, with a user-selectable server (local or remote).

## Architecture

```text
GTK4 frontend / headless client / agent daemon
                │  WebSocket (ws://host:8765/ws)
                ▼
      Java 21 backend chat-server ────────── MariaDB (official JDBC)
      (shade jar + jlink trimmed JRE)         auto-created DB/tables
                │  HTTP /upload /file
                ▼
          Local file storage ($AGENTCHAT_HOME/uploads)
```

Main components:

| Path | Description |
|---|---|
| `agents/` | Python client, agent runtime, binding management, custom agents, MCP, environment bootstrap, service installer, database compatibility and ACP adapter, vendored `agent-client-protocol` |
| `backend-java/` | Java 21 backend: Jetty 12 same-port WebSocket + HTTP hub, Jackson matching Go JSON semantics, official MariaDB JDBC, account/friend/group/message/file APIs, on-demand worker launch, watchdog, and automatic table creation |
| `backend/` | Legacy Go backend sources (commented out and disabled; kept only as a protocol reference, not built or run) |
| `frontend/` | GTK4 desktop frontend and desktop environment compatibility preflight |
| `scripts/` | `agentchat` unified entry point, self-contained Java backend build script, deb build script, automatic DB setup script, ACP profile build script |
| `systemd/` | Built-in `agentchat-server.service` and `agentchat-guard@.service` templates |
| `docs/` | Usage and design documents (in Chinese) |
| `tests/` | Python unit tests, static checks, and end-to-end tests; `backend-java/src/test` holds Java contract and state-machine unit tests |
| `THIRD_PARTY_NOTICES.md`, `THIRD_PARTY_LICENSES/` | Third-party component notices and full license texts shipped with binaries |

## Requirements

### Runtime

- Linux (primarily targeting Debian-based distributions; also compatible with other distributions using systemd or a non-systemd init)
- **Python 3.10+**: only for the client, agent runtime, and GTK4 frontend (the bundled `agent-client-protocol 0.9.0` wheel requires Python `>=3.10,<3.15`, the AppImage embeds Python 3.12, and Debian 12/Ubuntu 24.04 ship Python 3.11/3.12). The deb depends on system `python3 (>= 3.10)`, `python3-requests`, and `python3-websocket` and **no longer requires `python3-venv`/`python3-pip`**; for an isolated environment, install `python3-venv` yourself and run `agentchat setup`.
- MariaDB (system packages, installed automatically by the deb on Debian/Ubuntu) or MySQL; the backend auto-creates tables, and the deb creates the `agentchat` database and user at install time, so no manual database setup is needed.
- **No JDK/JRE on the target machine**: the backend bundles a `jlink` trimmed JRE.
- GTK4 for the GUI: `python3-gi`, `gir1.2-gtk-4.0` (Debian/Ubuntu package names); installing `fonts-noto-cjk` is recommended.

### Build

- JDK 21+ (including `jlink`, for compiling Java 21 and generating the trimmed bundled JRE) and Maven 3.x
- `bash`, `zip`/`dpkg-deb` (`dpkg-deb` is required to build the deb; older dpkg versions also need `fakeroot`)
- Python dependencies (for running from source or testing): `websocket-client`, `requests`, `websockets`

## Downloads

Every release is published on both GitHub and Gitee — pick either one:

| Package | Platform | Description |
|---|---|---|
| `agentchat-client-crossplatform.zip` | Linux / macOS / Windows | Cross-platform headless client (68K), unzip and run, needs only Python 3.10+, zero pip dependencies, no GTK or local backend required; user-selectable server (local or remote) |
| `agentchat_26.12+cn1_x86_64.AppImage` | Linux x86_64 | GUI edition, self-contained GTK4 runtime and Java backend, double-click or run with no arguments to open the GUI |
| `agentchat_26.12+cn1_amd64.deb` | Debian / Ubuntu amd64 | GUI installation package, bundles the Java backend and trimmed JRE, installs and configures MariaDB automatically, provides the unified `agentchat` command |
| `agentchat-client_26.12+cn1_x86_64.AppImage` | Linux x86_64 | **Client-only** GUI AppImage (~48 MB), no backend/Agent; reports an error and exits when the server is down |
| `agentchat-client_26.12+cn1_amd64.deb` | Debian / Ubuntu amd64 | **Client-only** deb (~87 KB), command `agentchat-client`, uses system Python 3.10+ / GTK4 |
| `agentchat-server_26.12+cn1_x86_64.AppImage` | Linux x86_64 | **Server-only** AppImage (~46 MB), self-contained Java 21 backend + Agent runtime, no GUI |
| `agentchat-server_26.12+cn1_amd64.deb` | Debian / Ubuntu amd64 | **Server-only** deb (~43 MB), command `agentchat-server`, installs and configures MariaDB automatically |
| `agentchat-server_26.12+cn1_x86_64.tar.gz` | Linux x86_64 | **Server-only** portable tarball (~46 MB), same contents as the server AppImage |
| `agentchat-separated_26.12+cn1.zip` | All platforms | **Separated distribution bundle** (~183 MB): all 5 client/server packages above + guide + MD5/SHA256 checksums |
| `agentchat-source-26.12+cn1.zip` | All platforms | Project source code |

> Gitee limits a single release attachment to 100 MB, so the Gitee Release splits the bundle into `agentchat-separated_26.12+cn1.z01` / `.z02` / `.zip`. Put the three parts in one directory and run `zip -s 0 agentchat-separated_26.12+cn1.zip --out agentchat-separated-full.zip` to rebuild the full zip. The GitHub Release provides the complete single zip directly.

> Client and server each ship as independent deb / AppImage builds for separate deployment: run the server on the host and install the client on VMs or other endpoints. See [Separated client / server builds (Chinese)](docs/客户端与服务端分离版本说明.md).

- **Cross-platform headless client** (tag `v26.12+cn1-headless`): [GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1-headless) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1-headless)
- **Java backend GUI edition and source** (GitHub tag `v26.12+cn1-java` / Gitee tag `v26.12-cn1-java`): [GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1-java) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12-cn1-java)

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

The package declares `Depends: mariadb-server`, and `postinst` starts the service and idempotently creates the `agentchat` database and `agentchat` user (default password `agentchat`, local `localhost:3306`); the backend auto-creates all tables on startup. **No manual database or table setup is required**, and the systemd service is not enabled automatically.

After installation:

```bash
agentchat server                # start the Java backend, default 0.0.0.0:8765
agentchat db diagnose           # read-only MariaDB/MySQL connectivity diagnostics
agentchat db init               # show database/user SQL and DSN examples for custom credentials
agentchat register 001 mypass   # in another terminal: register a new account (you choose the ID)
agentchat --GUI                 # open the GTK4 GUI
```

For custom credentials, set environment variables or write them to `$AGENTCHAT_HOME/env`, then restart the backend. To enable start on boot, install the service explicitly:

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

# 1. Build the self-contained Java backend (Maven shade jar + jlink trimmed JRE)
bash scripts/build_backend.sh

# 2. Prepare MariaDB and Python client dependencies (see Option 1 for automatic DB setup)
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

### Host application server + VM pure client

Bind the backend to `0.0.0.0:8765` connected to the host's local MariaDB, and point pure clients inside a VM at the host bridge IP (e.g. `192.168.122.1:8765`). All clients share one database and account set without socat relays or extra port mapping.

## Common Commands

| Command | Description |
|---|---|
| `agentchat register <account-id> [password] [host:port]` | Register a new account with the server; you choose the account ID (defaults to `127.0.0.1:8765`) |
| `agentchat <account-id> [password] [host:port]` | Start the headless agent client |
| `agentchat --GUI [host:port]` | Start the GTK4 frontend (`--gui` / `-g` / `gui` also work) |
| `agentchat <account-id> [password] --GUI [address]` | Open the GUI with account/password prefilled |
| `agentchat server [host:port]` | Start the Java backend (default `0.0.0.0:8765`) |
| `agentchat guard start\|stop\|status [address]` | Manage the daemon process for daemon mode |
| `agentchat service ...` | systemd service templates, remote service-definition installation, and environment diagnostics |
| `agentchat mcp on\|off\|status\|install\|uninstall` | Manage MCP toggling and injection |
| `agentchat db diagnose\|init` | Database diagnostics / SQL guidance for custom credentials |
| `agentchat setup [--upgrade] [--venv-only]` | Optional: create a venv and install Python dependencies (requires `python3-venv` to be installed separately, bypassing PEP 668) |
| `agentchat env-status` | Show venv, dependencies, GI/GTK4, distribution, and PEP 668 status |
| `agentchat build [output-path]` | Build the self-contained Java backend (shade jar + jlink JRE) |
| `agentchat acp-check <agent>\|--all [--fix]` | Probe and persist ACP commands |
| `agentchat acp-hint <agent>` | Show agent installation hints for the current distribution |

After logging in to the headless client, use `/help` to see commands for chat, bindings, invocation, wake modes, custom agents, and more.

## Configuration

The configuration root defaults to `~/.config/agentchat` and can be overridden by environment variables.

| Variable | Default | Description |
|---|---|---|
| `AGENTCHAT_HOME` | `~/.config/agentchat` | Root for config, bindings, sessions, logs, uploads, and the optional venv |
| `AGENTCHAT_PROJECT` | Auto-detected | Project root (contains `agents/agent_client.py`) |
| `AGENTCHAT_PYTHON` | Auto-selected | Interpreter used to run the Python client/worker |
| `MYSQL_HOST` | `localhost` | MariaDB/MySQL host |
| `MYSQL_PORT` | `3306` | MariaDB/MySQL port |
| `MYSQL_USER` | `root` | Database user (`agentchat` after deb automatic DB setup) |
| `MYSQL_PASSWORD` | empty | Database password (default `agentchat` after deb automatic DB setup) |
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

Builds with JDK 21+ into a shade jar and generates a `jlink` trimmed JRE; the output directory holds the `chat-server` launcher, the jar, and `runtime/`, and can be copied as a whole to another machine of the same architecture. Only same-architecture builds (amd64/arm64) are supported; cross-compilation is not available.

### Build the deb / AppImage

```bash
bash scripts/build_deb.sh
# specify version/architecture/output path
AGENTCHAT_DEB_VERSION=26.12+cn1 AGENTCHAT_DEB_ARCH=amd64 bash scripts/build_deb.sh
```

Default output: `dist/agentchat_<version>_<arch>.deb`. The current build script supports `amd64` and `arm64`; the AppImage is built with the bundled `appimagetool-x86_64.AppImage` and also written to `dist/`.

### Run tests

```bash
AGENTCHAT_PYTHON=/path/to/venv/bin/python3 bash tests/run_all.sh
cd backend-java && mvn test     # Java backend contract and state-machine unit tests
```

Python-side tests statically check Python/Shell and run unit and end-to-end tests; some end-to-end tests require a locally running backend, database, or available agent environment. The test script uses an isolated temporary `AGENTCHAT_HOME` to avoid polluting real binding tables.

## Documentation

- [Wake modes (Chinese)](docs/唤醒模式说明.md)
- [Chained scheduling design (Chinese)](docs/链式调度设计说明.md)
- [Custom agent integration (Chinese)](docs/自定义Agent接入说明.md)
- [Remote service-definition installation (Chinese)](docs/远程服务定义安装说明.md)
- [VM / LAN deployment and connection troubleshooting (Chinese)](docs/虚拟机部署与连接排障指南.md)
- [Android client APK design spec (Chinese)](docs/Android客户端APK设计说明.md)
- [Separated client / server builds (Chinese)](docs/客户端与服务端分离版本说明.md)

## License and Third-Party Notices

This project is licensed under the [MIT License](LICENSE).

License texts for third-party components distributed with or bundled into the shade jar are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and `THIRD_PARTY_LICENSES/`:

- `com.fasterxml.jackson.core:jackson-databind` (2.18.2): Apache-2.0
- `org.eclipse.jetty` / `jetty-websocket-jetty-server` (12.0.15): EPL-2.0 / Apache-2.0
- `org.mariadb.jdbc:mariadb-java-client` (3.4.1): LGPL-2.1
- `agent-client-protocol` (vendored wheel): Apache-2.0

Dependencies provided by system packages, such as Python, GTK4, fonts, and MariaDB/MySQL, are not redistributed with this project; their licenses are provided by the corresponding distribution packages.
