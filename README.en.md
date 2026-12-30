# AgentChat

English | [简体中文](README.md)

AgentChat is a multi-user, multi-agent collaborative chat system built from a **Java 21 backend, a Python client, and a GTK4 desktop frontend**. Python powers the headless agent client, agent runtime, ACP/MCP adapters, and GTK4 GUI; the backend is Java 21 (the legacy Go backend is commented out and disabled, kept only for protocol reference). It supports account registration, private and group chats, friend and group management, @-mention agent wake-up, multi-agent binding, chained relays, tool invocation, collaboration state, read-only MCP queries, and two wake modes: "on-demand launch by the server" and "always-on daemon".

Current version: `26.12+cn3` (Java backend release: GitHub `v26.12+cn3-java` / Gitee `v26.12-cn3-java`)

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
- **Real-time screen sharing (server-side capture + dynamic OS lock-screen authentication)**: Both the GTK4 desktop frontend and the Android APK provide a "Screen Share" action that asks for the **real system lock-screen/login password of the server machine**. The server verifies it live via Linux PAM; no password constant is stored in code or config, nothing is written to disk or broadcast, and changing the server OS password immediately changes the required input. The server captures its own screen at low frame rate and echoes frames only to the initiator and the chosen Agent (`owner_id = target_id = initiator`, never to the chat peer), storing them in dedicated `screen_frames` / `screen_sessions` tables with a 6-hourly purge of frames older than 30 days; an optional target Agent periodically receives `screen_instruction` to inspect screenshots.
- **Chinese GUI**: GTK4 frontend with login environment preflight, CJK font and input-method hints, agent binding management, custom agent management, and collaboration settings; the chat input has a 280px minimum width so buttons stay usable on narrow windows.
- **Android client (APK)**: Kotlin + Jetpack Compose + OkHttp, compatible with the existing Java backend protocol: register/login, conversations, private/group chat, friend and group management, file transfer, presence, reconnect, LAN/TLS WAN access, and server-side screen sharing authenticated by the server's lock-screen password. See [Android client APK design spec (Chinese)](docs/Android客户端APK设计说明.md).
- **Self-contained Java distribution & cross-distribution compatibility**:
  - The backend ships as a Maven shade jar plus a `jlink` trimmed JRE, so the target machine needs no JDK/JRE and is insulated from host Java/glibc differences (matching the portability of the former Go static binary);
  - Uses the official MariaDB JDBC driver (`jdbc:mariadb://`) while keeping the `MYSQL_*` environment variable names; WebSocket idle timeout is disabled so long ACP reasoning never drops a connection;
  - The deb declares `Depends: mariadb-server` and its `postinst` idempotently creates the `agentchat` database and user; the backend auto-creates all tables on startup, so no manual SQL is needed;
  - Entry scripts and Python modules use `AGENTCHAT_HOME`, `AGENTCHAT_PROJECT`, and other environment variables instead of hard-coded development paths; systemd service templates, environment diagnostics, and a remote service-definition installer are included;
  - Supports a host application-server topology: bind the backend to `0.0.0.0:8765`, and point pure clients in a VM/LAN at the host IP — no socat relay or port forwarding required.
- **Debian/Ubuntu packages**: build the all-in-one deb with `scripts/build_deb.sh` (command `agentchat`), or build every separated/all-in-one deb, AppImage, tarball and zip in one run with `scripts/build_release.sh` (commands `agentchat-client`, `agentchat-server`).
- **Separated client / server builds**: the pure desktop client and pure server are packaged independently (each as deb + AppImage, plus a portable server tar.gz). The client contains no backend/Agent/JRE; the server contains no GUI. When the server stops, the client reports an error instead of launching a local backend.
- **Cross-platform headless client**: a pure terminal client in one package for Linux/macOS/Windows, zero pip dependencies, no GTK or local backend required, with a user-selectable server (local or remote).

## Architecture

```text
GTK4 frontend / headless client / agent daemon
                │  WebSocket (ws://host:8765/ws)
                ▼
      Java 21 backend chat-server ────────── MariaDB (official JDBC)
      (shade jar + jlink trimmed JRE)         auto-created DB/tables
                │                             messages / files / screen_frames
                │  HTTP /upload /file/{id}
                ▼
          Local file storage ($AGENTCHAT_HOME/uploads)
          screen_frames / screen_sessions (30-day auto purge)
```

Main components:

| Path | Description |
|---|---|
| `agents/` | Python client, agent runtime, binding management, custom agents, MCP, environment bootstrap, service installer, database compatibility and ACP adapter, vendored `agent-client-protocol` |
| `backend-java/` | Java 21 backend: Jetty 12 same-port WebSocket + HTTP hub, Jackson matching Go JSON semantics, official MariaDB JDBC, account/friend/group/message/file APIs, screen sharing (`screen_frames`/`screen_sessions`, 30-day purge, Agent `screen_instruction`), on-demand worker launch, watchdog, and automatic table creation |
| `backend/` | Legacy Go backend sources (commented out and disabled; kept only as a protocol reference, not built or run) |
| `frontend/` | GTK4 desktop frontend and desktop environment compatibility preflight; `screen_auth.py` is the server-side capture / PAM password-verification helper invoked by the Java backend (excluded from client packages) |
| `android-client/` | Android Kotlin/Compose client project, protocol and screen-share smoke tests, build instructions |
| `scripts/` | `agentchat` unified entry point, self-contained Java backend build script, all-in-one deb script, full-release `build_release.sh`, automatic DB setup script, ACP profile build script |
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
- Screen-share capture and PAM authentication happen on the **server machine**: the server needs Python 3.10+, `python3-gi`, and `imagemagick` (installed via the server deb Depends); `xdg-desktop-portal` is recommended on Wayland, and Pop!_OS COSMIC uses the built-in `cosmic-screenshot` with priority. The server must run in an active graphical session. Frame retention needs only MariaDB; clients need no PAM and no screen-recording permission.

### Build

- JDK 21+ (including `jlink`, for compiling Java 21 and generating the trimmed bundled JRE) and Maven 3.x
- `bash`, `zip`/`dpkg-deb` (`dpkg-deb` is required to build the deb; older dpkg versions also need `fakeroot`)
- Python dependencies (for running from source or testing): `websocket-client`, `requests`, `websockets`

## Downloads

Every release is published on both GitHub and Gitee — pick either one:

| Package | Platform | Description |
|---|---|---|
| `agentchat-client-crossplatform.zip` | Linux / macOS / Windows | Cross-platform headless client (68K), unzip and run, needs only Python 3.10+, zero pip dependencies, no GTK or local backend required; user-selectable server (local or remote) |
| `agentchat_26.12+cn3_x86_64.AppImage` | Linux x86_64 | GUI edition, self-contained GTK4 runtime and Java backend, double-click or run with no arguments to open the GUI |
| `agentchat_26.12+cn3_amd64.deb` | Debian / Ubuntu amd64 | GUI installation package, bundles the Java backend and trimmed JRE, installs and configures MariaDB automatically, provides the unified `agentchat` command |
| `agentchat-client_26.12+cn3_x86_64.AppImage` | Linux x86_64 | **Client-only** GUI AppImage (~48 MB), no backend/Agent; reports an error and exits when the server is down |
| `agentchat-client_26.12+cn3_amd64.deb` | Debian / Ubuntu amd64 | **Client-only** deb (~90 KB), command `agentchat-client`, uses system Python 3.10+ / GTK4; no local capture or PAM auth |
| `agentchat-server_26.12+cn3_x86_64.AppImage` | Linux x86_64 | **Server-only** AppImage (~46 MB), self-contained Java 21 backend + Agent runtime, no GUI |
| `agentchat-server_26.12+cn3_amd64.deb` | Debian / Ubuntu amd64 | **Server-only** deb (~44 MB), command `agentchat-server`, installs and configures MariaDB plus PAM capture dependencies (`python3-gi`, `imagemagick`) |
| `agentchat-server_26.12+cn3_x86_64.tar.gz` | Linux x86_64 | **Server-only** portable tarball (~46 MB), same contents as the server AppImage |
| `agentchat-separated_26.12+cn3.zip` | All platforms | **Separated distribution bundle** (~183 MB): all 5 client/server packages above + guide + MD5/SHA256 checksums |
| `AgentChat-1.0.5-release.apk` / `AgentChat-1.0.5-debug.apk` | Android 8.0+ | **Android phone client** (1.0.5), Kotlin + Compose + OkHttp, enters the server lock-screen password to view the server screen; no screen-recording permission; signed release build and debug build |
| `agentchat-source-26.12+cn3.zip` | All platforms | Project source code (including Android client sources) |

> Gitee limits a single release attachment to 100 MB, so the Gitee Release splits the bundle into `agentchat-separated_26.12+cn3.z01` / `.z02` / `.zip`. Put the three parts in one directory and run `zip -s 0 agentchat-separated_26.12+cn3.zip --out agentchat-separated-full.zip` to rebuild the full zip. The GitHub Release provides the complete single zip directly.

> Client and server each ship as independent deb / AppImage builds for separate deployment: run the server on the host and install the client on VMs or other endpoints. See [Separated client / server builds (Chinese)](docs/客户端与服务端分离版本说明.md).

- **Cross-platform headless client** (tag `v26.12+cn1-headless`, unchanged): [GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1-headless) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1-headless)
- **Java backend GUI edition and source** (GitHub tag `v26.12+cn3-java` / Gitee tag `v26.12-cn3-java`): [GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn3-java) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12-cn3-java)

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
sudo apt install ./dist/agentchat_26.12+cn3_amd64.deb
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

## Separated Edition Tutorial: Server and Client

The separated edition ships the **server** and **client** as independent packages, each available as deb and AppImage (plus a portable server tar.gz). **Start the server first, then run the client.** The server is the single hub; clients only connect over `ws://<server-ip>:8765/ws`. When the server is down, the client reports an error and exits — it never starts a backend locally.

You can also download the combined bundle `agentchat-separated_26.12+cn3.zip` (all 5 packages above + guide + checksums; Gitee splits it into `.z01`/`.z02`/`.zip` due to its 100 MB per-file limit — see [Downloads](#downloads)).

### 1. Server tutorial (host machine)

The server contains the self-contained Java 21 backend (no JDK needed), the Agent runtime (Hermes / opencode ACP bindings), the DB setup script, and systemd templates — **no GUI**. Prerequisites: MariaDB 10.x, Python 3.10+, and the required Agent CLI installed and bound.

Pick one way to install and start:

```bash
# Option A: deb (recommended — Depends installs MariaDB, postinst creates the DB idempotently)
sudo dpkg -i agentchat-server_26.12+cn3_amd64.deb
agentchat-server db init              # idempotently create the agentchat DB and user (already run at install)
agentchat-server 0.0.0.0:8765         # start the backend, WebSocket + HTTP on one port

# Option B: AppImage (no install; defaults to 0.0.0.0:8765 with no arguments)
./agentchat-server_26.12+cn3_x86_64.AppImage --appimage-extract-and-run 0.0.0.0:8765
./agentchat-server_26.12+cn3_x86_64.AppImage --appimage-extract-and-run db init

# Option C: portable tar.gz
tar -mzxf agentchat-server_26.12+cn3_x86_64.tar.gz
cd agentchat-server_26.12+cn3_x86_64
./scripts/agentchat-server db init
./scripts/agentchat-server 0.0.0.0:8765
```

Verify the server is ready:

```bash
ss -tlnp | grep 8765                  # should show 0.0.0.0:8765 LISTEN
curl -i http://127.0.0.1:8765/        # 404 Not Found means the backend is reachable
```

For cross-machine access, open the port on the server (default `8765/tcp`):

```bash
sudo ufw allow 8765/tcp               # Ubuntu / Debian ufw
# or: firewall-cmd --add-port=8765/tcp --permanent && firewall-cmd --reload
```

For start-on-boot and crash recovery, install the bundled `agentchat-server.service` systemd template (in `/usr/share/agentchat-server/systemd/` of the server deb or `systemd/` of the tarball), rendering the `AGENTCHAT_HOME`, `AGENTCHAT_PROJECT`, `AGENTCHAT_USER` placeholders before enabling it.

**Server data and troubleshooting**:
- All chat history lives in the server's MariaDB `agentchat` database: private chats in `messages`, group chats in `group_messages`; real-time screen-share screenshots are stored separately in `screen_frames` / `screen_sessions` (30-day auto purge); clients never store message bodies locally.
- The Agent binding table is `$AGENTCHAT_HOME/bindings.json` (default `~/.config/agentchat/`), storing credential references rather than plaintext keys; the Agent runtime must run on the same machine as the server (the backend spawns workers locally).
- If DB connection fails, override credentials with `MYSQL_*` env vars or `$AGENTCHAT_HOME/env` and restart. See the [VM / LAN deployment and connection troubleshooting guide](docs/虚拟机部署与连接排障指南.md) for layered diagnostics.

### 2. Client tutorial (VM / any endpoint)

The client contains only the GTK4 GUI frontend and 6 stdlib-only dependency modules — **no backend, Agent runtime, database, or `screen_auth.py`**. Requirements: Python 3.10+ and GTK4 (`python3-gi`, `gir1.2-gtk-4.0`, `fonts-noto-cjk` recommended); the deb installs these via Depends. Screen capture and password verification both happen on the server machine.

Pick one way to install and start:

```bash
# Option A: deb
sudo dpkg -i agentchat-client_26.12+cn3_amd64.deb
agentchat-client --set-addr 192.168.122.1:8765   # save the default server address (use 127.0.0.1:8765 locally)
agentchat-client                                  # launch the GUI (or open "AgentChat Client" from the desktop menu)

# Option B: AppImage (no install)
./agentchat-client_26.12+cn3_x86_64.AppImage 192.168.122.1:8765
# or write the address to ~/.config/agentchat/server_addr and run with no arguments
```

Before opening the GUI, the client does a TCP probe. If it cannot connect, it prints `Unable to connect to server <IP>:8765 (connection refused or timed out). The client-only build has no built-in backend and cannot be used while the server is stopped.` and exits with code 1 — it never starts a backend.

**Login and registration** (both done in the GUI login window; the client-only build needs no `register` command):
1. In the "Server address" field, enter `<server-ip>:8765` (port `:8765` is added automatically if omitted; `http://` / `ws://` prefixes are also accepted).
2. On first use, click "Register new account" and choose an account ID and password (then log in with that ID; accounts and chat history live on the server, so you can use the same account from any client).
3. Enter the account ID and password and click "Login" to reach the main window, where you can chat privately or in groups, @-wake Agents, and manage friends/groups and Agent bindings.
4. After a successful login the address is saved to `~/.config/agentchat/last_login_addr` and prefilled next time.

### 3. Typical deployment and connectivity check

Example: "server on the host + client-only in a VM" (host bridge IP `192.168.122.1`):

```bash
# 1. Host: start the server and open the port
agentchat-server 0.0.0.0:8765
sudo ufw allow 8765/tcp

# 2. VM: test connectivity, then start the client
ping 192.168.122.1
curl -i http://192.168.122.1:8765/      # 404 means the server is reachable
./agentchat-client_26.12+cn3_x86_64.AppImage 192.168.122.1:8765
```

| Symptom | Meaning and fix |
|---|---|
| `Connection refused` | Server not running, or wrong port/firewall: check `ss -tlnp \| grep 8765` on the host, ufw rules, and the IP address |
| Connection timed out | Network unreachable or packets dropped by firewall: check bridge/NAT, `ping` from the VM, and cloud security groups |
| Client says "unable to connect" and 8765 stays stopped | Expected: the client-only build does not start a backend; start the server first |
| Correct credentials but login fails | Account not registered: click "Register new account" on the GUI login window first |

For protocol, port, and troubleshooting details see [Separated client / server builds (Chinese)](docs/客户端与服务端分离版本说明.md) and [VM / LAN deployment and connection troubleshooting (Chinese)](docs/虚拟机部署与连接排障指南.md).

## Real-Time Screen Sharing and OS Lock-Screen Authentication

Both the GTK4 desktop client and the Android APK provide a "Screen Share" button to view **the server machine's screen** and let an optional Agent inspect it periodically. Because this is a high-risk capability, authentication is delegated to the server OS rather than a hard-coded constant:

| Endpoint | Role | Details |
|---|---|---|
| Linux desktop (deb / AppImage) | Initiator | Enters the server machine's system lock-screen password; no local capture or PAM check |
| Android 8.0+ (APK) | Initiator | Enters the server machine's system lock-screen password; no MediaProjection permission |
| Server (Linux PAM) | Auth + capture | `scripts/screen_auth.py` → `libpam.so.0` `pam_authenticate(service="other")` verifies the live system password; `ScreenCaptureService` captures the server screen |

- **Dynamic sync**: no constant in code or config, nothing written to disk or broadcast; changing the server OS password immediately changes the required input. The plaintext password travels over WS into server process memory only and is passed to PAM via subprocess stdin, then discarded.
- **Frame ownership**: `owner_id = target_id = initiator` in `screen_frames` / `screen_sessions`; frames are echoed only to the initiator and the chosen Agent, **never to the chat peer**. Client-forged `/screen/upload` or `screen_frame` messages are rejected.
- **Low frame rate**: the server captures one 720px-wide PNG every `interval_sec` (default 20 s; `AGENTCHAT_SCREEN_WIDTH` tunes width), supporting COSMIC `cosmic-screenshot` / Wayland portal / GNOME Shell / X11.
- **Dedicated storage and retention**: screenshots never enter chat message tables; they are stored in `screen_frames` / `screen_sessions` linked to `files`. `ScreenRetentionService` purges frames older than 30 days, unreferenced `files` rows, and disk files every 6 hours (`AGENTCHAT_SCREEN_RETENTION_DAYS`, `<=0` disables).
- **Agent periodic viewing**: `ScreenAgentNudgeService` emits `screen_instruction` on new frames with the exact URL to download (no local server-side grabbing by the Agent). Tune with `AGENTCHAT_SCREEN_NUDGE=0`, `AGENTCHAT_SCREEN_NUDGE_POLL_MS`, and `AGENTCHAT_SCREEN_PUBLIC_BASE` (for remote Agents).
- **Dependencies**: the server deb declares `Depends: python3-gi, imagemagick`, with `xdg-desktop-portal` recommended; the server must run in an active graphical session, and missing capture support produces an explicit error.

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
| `UPLOAD_DIR` | `$AGENTCHAT_HOME/uploads` | File upload directory (including screen-share frame files) |
| `AGENTCHAT_SCREEN_RETENTION_DAYS` | `30` | Screen-share frame retention days; purged every 6 hours (`<=0` disables cleanup) |
| `AGENTCHAT_SCREEN_NUDGE` | `1` | Emit `screen_instruction` to target Agents on new frames (`0` disables) |
| `AGENTCHAT_SCREEN_NUDGE_POLL_MS` | `5000` | Agent screen-instruction poll interval (ms) |
| `AGENTCHAT_SCREEN_AUTH` | auto | Path to `screen_auth.py` (default server `scripts/screen_auth.py`) |
| `AGENTCHAT_SCREEN_CAPTURE` | `1` | Server-side automatic capture toggle (`0` disables) |
| `AGENTCHAT_SCREEN_WIDTH` | `720` | Max width of captured frames (px) |
| `AGENTCHAT_SCREEN_PUBLIC_BASE` | `http://127.0.0.1:<port>` | HTTP base URL handed to remote Agents for screenshot download |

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

### Build all deb / AppImage / zip release assets

```bash
# Rebuild every 26.12+cn3 all-in-one/separated deb & AppImage, server tarball,
# distribution zip, source zip and SHA256SUMS in one run
bash scripts/build_release.sh

# Or build only the all-in-one deb (supports amd64 / arm64)
bash scripts/build_deb.sh
AGENTCHAT_DEB_VERSION=26.12+cn3 AGENTCHAT_DEB_ARCH=amd64 bash scripts/build_deb.sh
```

Separated builds: `dist/appimage-build/build_client_deb.sh`, `build_client_appimage.sh`, `build_server_deb.sh`, `build_server_appimage.sh`, `build_server_bundle.sh`, and `build_distribution_zip.sh`; all read `AGENTCHAT_RELEASE_VERSION`. AppImages are built with the bundled `appimagetool-x86_64.AppImage`; every artifact lands in `dist/`.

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
