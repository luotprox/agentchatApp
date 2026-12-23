# AgentChat

简体中文 | [English](README.en.md)

AgentChat 是一套面向多用户的多 Agent 协作聊天系统，由 Go 后端、Python 客户端与 GTK4 图形前端组成。它支持账户注册、私聊与群聊、好友与群组管理、@ 唤醒 Agent、多 Agent 绑定、链式接力、工具调用、协作状态、只读 MCP 查询，以及“服务端按需拉起”和“守护常驻”两种唤醒模式。

当前版本：`26.12+cn1`

## 功能特性

- **即时通讯**：账户注册/登录、私聊、群聊、好友申请、群邀请、未读计数、历史消息、文件上传与下载。
- **多 Agent 协作**：
  - 内置多个常见 Agent 配置（Claude、Codex、OpenCode、Hermes、Grok 等）；
  - 支持绑定本机 Agent，也支持通过 ACP/CLI 接入自定义 Agent；
  - 一条消息可以 @ 多个 Agent 并行扇出；
  - Agent 回复中继续 @ 其他 Agent，实现多跳链式接力，带防环、去重、跳数限制和看门狗续接。
- **两种唤醒模式**：
  - `ondemand`（默认）：被 @ 的账户离线时，由同机后端按需拉起一次性 worker；
  - `daemon`：agent 守护常驻在线，可部署在能连接服务端的任意设备上。
- **软件内工具调用与协作状态**：Agent 可在回复中调用工具发送群消息/私聊、查询好友与群信息，并读写会话级协作状态。
- **MCP 集成**：内置只读 MCP 查询能力，支持好友、群成员、会话历史等查询。
- **中文图形界面**：GTK4 前端，带登录环境预检、CJK 字体与输入法提示、Agent 绑定管理、自定义 Agent 管理和协作设置。
- **跨 Linux 发行版兼容**：
  - Go 后端默认 `CGO_ENABLED=0` 静态编译，不依赖目标机器的 glibc 版本；
  - 入口脚本与 Python 模块使用 `AGENTCHAT_HOME`、`AGENTCHAT_PROJECT` 等环境变量，不写死开发机路径；
  - 提供数据库兼容诊断与建库 SQL 指引；
  - 提供 systemd 服务模板、环境诊断、用户级/系统级服务安装，以及从 GitHub 拉取远程服务定义的安装器。
- **Debian/Ubuntu 安装包**：通过 `scripts/build_deb.sh` 构建 deb，安装后提供统一命令 `agentchat`。
- **跨平台无 GUI 客户端**：纯终端客户端，一套文件通吃 Linux/macOS/Windows，零 pip 依赖、无需 GTK、无需本机后端，服务器地址自选（本机或远端）。

## 系统架构

```text
GTK4 前端 / 无GUI客户端 / Agent 守护
                │  WebSocket (ws://host:8765/ws)
                ▼
          Go 后端 chat-server ────────── MariaDB / MySQL
                │  HTTP /upload /file
                ▼
          本地文件存储（$AGENTCHAT_HOME/uploads）
```

主要组件：

| 路径 | 说明 |
|---|---|
| `agents/` | Python 客户端、Agent 运行时、绑定管理、自定义 Agent、MCP、环境自举、服务安装器、数据库兼容与 ACP 适配、vendored `agent-client-protocol` |
| `backend/` | Go 后端：WebSocket 聊天服务、账户/好友/群组/消息/文件接口、按需拉起 worker |
| `frontend/` | GTK4 图形前端与桌面环境兼容预检 |
| `scripts/` | `agentchat` 统一入口、后端构建脚本、deb 构建脚本、ACP profile 构建脚本 |
| `systemd/` | 内置 `agentchat-server.service` 与 `agentchat-guard@.service` 模板 |
| `docs/` | 中文使用与设计文档 |
| `tests/` | 单元测试、静态检查与端到端测试 |
| `THIRD_PARTY_NOTICES.md`、`THIRD_PARTY_LICENSES/` | 第三方组件声明与随二进制分发的许可证全文 |

## 环境要求

### 运行环境

- Linux（主要面向 Debian 系发行版，也兼容其他使用 systemd 或非 systemd init 的发行版）
- Python 3.7+（核心代码保持 Python 3.7 语法兼容；Hermes ACP 兼容注入使用的 vendored wheel 需要 Python 3.10+）
- MariaDB 10.x 或 MySQL（未配置数据库时后端仍可启动并返回明确错误，但登录/注册/聊天等功能不可用）
- 图形界面需要 GTK4：`python3-gi`、`gir1.2-gtk-4.0`（Debian/Ubuntu 包名），推荐安装 `fonts-noto-cjk`

### 构建环境

- Go 1.26+（见 `backend/go.mod`）
- `bash`、`zip`/`dpkg-deb`（构建 deb 时需要 `dpkg-deb`；旧版 dpkg 需要 `fakeroot`）
- Python 依赖（源码运行或测试时）：`websocket-client`、`requests`、`websockets`

## 下载发行包

每个版本在 GitHub 与 Gitee 同步发布，任选其一：

| 发行包 | 适用 | 说明 |
|---|---|---|
| `agentchat-client-crossplatform.zip` | Linux / macOS / Windows | 跨平台无 GUI 客户端（68K），解压即用，只需 Python 3.7+，零 pip 依赖、无需 GTK、无需在本机启动后端；服务器自选（本机或远端） |
| `agentchat_26.12+cn1_x86_64.AppImage` | Linux x86_64 | 图形版，自包含 GTK4 运行时，双击或无参数直接打开 GUI |
| `agentchat_26.12+cn1_amd64.deb` | Debian / Ubuntu amd64 | 图形版安装包，提供统一命令 `agentchat` |
| `agentchat-source-26.12+cn1.zip` | 全平台 | 项目源码 |

- **跨平台无 GUI 客户端**（tag `v26.12+cn1-headless`）：[GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1-headless) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1-headless)
- **GUI 版与源码**（tag `v26.12+cn1`）：[GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1)

各附件 SHA-256 校验和见对应 Release 说明。

### 跨平台无 GUI 客户端快速使用

```bash
unzip agentchat-client-crossplatform.zip
cd agentchat-client
./agentchat register 001 mypass 127.0.0.1:8765   # 注册（Linux/macOS；Windows 用 agentchat.cmd）
./agentchat 001 mypass 127.0.0.1:8765             # 连本机服务器
./agentchat 001 mypass 192.168.1.10:8765          # 连远端自选服务器
```

登录后可输入 `/help` 查看全部命令。详见压缩包内 `README.md`。

## 安装与快速开始

### 方式一：使用 deb 安装包

```bash
sudo apt install ./dist/agentchat_26.12+cn1_amd64.deb
```

安装过程不会自动配置/启动数据库，也不会自动启用 systemd 服务。

安装后：

```bash
agentchat setup                 # 首次部署：建 venv 并安装 Python 依赖
agentchat db diagnose           # 只读诊断 MariaDB/MySQL 连通性
agentchat db init               # 查看当前发行版建议的建库授权 SQL 与 DSN 示例
export MYSQL_USER=agentchat MYSQL_PASSWORD='你的密码'
agentchat server                # 启动后端，默认 0.0.0.0:8765
agentchat register 001 mypass     # 另开终端：注册新账户（账户ID 由用户自定）
agentchat --GUI                 # 打开 GTK4 图形界面
```

需要开机自启时由用户显式安装服务：

```bash
agentchat service install --builtin            # 使用内置模板安装用户级 systemd 服务
agentchat service diagnose                     # 只读诊断 systemd/init/bus 环境
agentchat service install-system <OWNER>/<REPO> systemd/agentchat-server.service
                                               # 从 GitHub 获取并安装系统级服务（按需 sudo）
```

### 方式二：从源码运行

```bash
git clone https://github.com/luotprox/agentchatApp.git
cd agentchatApp

# 1. 静态编译 Go 后端
bash scripts/build_backend.sh

# 2. 准备 Python 环境并安装依赖
bash scripts/agentchat setup

# 3. 配置数据库环境变量后启动
export MYSQL_USER=agentchat MYSQL_PASSWORD='你的密码'
bash scripts/agentchat server
```

然后在另一个终端运行：

```bash
bash scripts/agentchat register <账户ID> [密码]
bash scripts/agentchat <账户ID> <密码>
bash scripts/agentchat --GUI
```

也可以使用 `start_backend.sh` 启动本地开发用的假 MySQL 与后端（仅用于开发/测试，不存储真实数据）。

## 常用命令

| 命令 | 说明 |
|---|---|
| `agentchat register <账户ID> [密码] [地址:端口]` | 向服务器注册新账户，账户ID 由用户自定（默认连 `127.0.0.1:8765`） |
| `agentchat <账户ID> [密码] [地址:端口]` | 启动无 GUI Agent 客户端 |
| `agentchat --GUI [地址:端口]` | 启动 GTK4 图形前端（`--gui` / `-g` / `gui` 也可） |
| `agentchat <账户ID> [密码] --GUI [地址]` | 打开 GUI 并预填账户/密码 |
| `agentchat server [地址:端口]` | 启动 Go 后端（默认 `0.0.0.0:8765`） |
| `agentchat guard start\|stop\|status [地址]` | 一键管理守护进程（daemon 模式用） |
| `agentchat service ...` | systemd 服务模板、远程服务定义安装与环境诊断 |
| `agentchat mcp on\|off\|status\|install\|uninstall` | MCP 开关与注入管理 |
| `agentchat db diagnose\|init` | 数据库诊断 / 建库授权 SQL 指引 |
| `agentchat setup [--upgrade] [--venv-only]` | 自动建 venv 并安装依赖（绕开 PEP 668） |
| `agentchat env-status` | 查看 venv、依赖、GI/GTK4、发行版与 PEP 668 状态 |
| `agentchat build [输出路径]` | 静态编译 Go 后端 |
| `agentchat acp-check <agent>\|--all [--fix]` | ACP 命令探测与固化 |
| `agentchat acp-hint <agent>` | 查看当前发行版的 Agent 安装提示 |

登录无 GUI 客户端后可用 `/help` 查看聊天、绑定、调用、唤醒模式和自定义 Agent 等命令。

## 配置

配置根目录默认是 `~/.config/agentchat`，可通过环境变量覆盖。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `AGENTCHAT_HOME` | `~/.config/agentchat` | 配置、绑定、会话、日志、上传与 venv 的根目录 |
| `AGENTCHAT_PROJECT` | 自动推断 | 项目根目录（包含 `agents/agent_client.py`） |
| `AGENTCHAT_PYTHON` | 自动选择 | 运行 Python 客户端/worker 的解释器 |
| `MYSQL_HOST` | `localhost` | MariaDB/MySQL 地址 |
| `MYSQL_PORT` | `3306` | MariaDB/MySQL 端口 |
| `MYSQL_USER` | `root` | 数据库用户 |
| `MYSQL_PASSWORD` | 空 | 数据库密码 |
| `MYSQL_DB` | `agentchat` | 数据库名 |
| `UPLOAD_DIR` | `$AGENTCHAT_HOME/uploads` | 文件上传目录 |

可将数据库环境变量写入 `$AGENTCHAT_HOME/env`（例如 `~/.config/agentchat/env`），入口脚本和各 Python 模块会读取该文件。

唤醒模式保存在 `$AGENTCHAT_HOME/wake_mode.json`，可通过 GUI 下拉框、无 GUI 的 `/wake-mode` 或 `/mode` 切换。

## 构建与测试

### 构建后端

```bash
bash scripts/build_backend.sh
# 或指定输出路径
bash scripts/build_backend.sh /tmp/chat-server
```

默认使用 `CGO_ENABLED=0` 静态编译；支持通过 `GOOS`、`GOARCH` 交叉编译。

### 构建 deb

```bash
bash scripts/build_deb.sh
# 指定版本/架构/输出路径
AGENTCHAT_DEB_VERSION=26.12+cn1 AGENTCHAT_DEB_ARCH=amd64 bash scripts/build_deb.sh
```

默认输出：`dist/agentchat_<版本>_<架构>.deb`。当前构建脚本支持 `amd64` 与 `arm64`。

### 运行测试

```bash
AGENTCHAT_PYTHON=/path/to/venv/bin/python3 bash tests/run_all.sh
```

测试会静态检查 Python/Shell/Go 构建，并运行单元测试与端到端测试；部分端到端测试需要本机已启动后端、数据库或可用的 Agent 环境。测试脚本会使用独立临时 `AGENTCHAT_HOME`，避免污染真实绑定表。

## 文档

- [唤醒模式说明](docs/唤醒模式说明.md)
- [链式调度设计说明](docs/链式调度设计说明.md)
- [自定义 Agent 接入说明](docs/自定义Agent接入说明.md)
- [远程服务定义安装说明](docs/远程服务定义安装说明.md)

## 许可证与第三方声明

本项目采用 [MIT License](LICENSE)。

随项目分发或静态链接的第三方组件及其许可证文本见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 `THIRD_PARTY_LICENSES/`：

- `github.com/gorilla/websocket`：BSD-2-Clause
- `github.com/go-sql-driver/mysql`：MPL-2.0
- `agent-client-protocol`（vendored wheel）：Apache-2.0

由系统包提供的 Python/GTK4/字体等依赖不随本项目复制分发，其许可证由对应发行版软件包提供。
