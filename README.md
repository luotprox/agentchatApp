# AgentChat

简体中文 | [English](README.en.md)

AgentChat 是一套面向多用户的多 Agent 协作聊天系统，由 **Java 21 后端、Python 客户端与 GTK4 图形前端**组成。Python 负责无 GUI Agent 客户端、Agent 运行时、ACP/MCP 适配与 GTK4 界面；后端为 Java 21（原 Go 后端已停用并注释，仅作历史参考）。它支持账户注册、私聊与群聊、好友与群组管理、@ 唤醒 Agent、多 Agent 绑定、链式接力、工具调用、协作状态、只读 MCP 查询，以及“服务端按需拉起”和“守护常驻”两种唤醒模式。

当前版本：`26.12+cn4`（Java 后端发行版：GitHub `v26.12+cn4-java` / Gitee `v26.12-cn4-java`；Android APK `1.0.6`）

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
- **实时截图双通道 + Agent 周期查看分析**：桌面 GTK4 与 Android APK 均提供「服务端屏幕」（输入服务端机器真实系统锁屏密码，经 Linux PAM 实时校验，采集服务端所在机器画面）与「本机抓屏」（客户端自己发起、抓本机画面上传，无需服务端密码）。两通道均 `owner_id = target_id = 发起者`、仅回显本人与指定 Agent、不发给聊天对方，独立存 `screen_frames` / `screen_sessions` 表并 30 天自动清理；Agent 按周期下载并分析画面变化与异常原因，避免出错时无从排查。
- **中文图形界面**：GTK4 前端，带登录环境预检、CJK 字体与输入法提示、Agent 绑定管理、自定义 Agent 管理和协作设置；输入框设置了 280px 最小宽度，避免窄屏下按钮挤压。
- **Android 客户端（APK）**：Kotlin + Jetpack Compose + OkHttp，对接受现有 Java 后端协议，支持登录注册、会话列表、私聊群聊、好友/群管理、文件上传下载、在线状态、断线重连、局域网与 TLS 广域网，以及双通道实时截图（服务端屏幕 / 本机 MediaProjection 抓屏）。详见 [Android 客户端 APK 设计说明](docs/Android客户端APK设计说明.md)。
- **Java 自包含分发与跨发行版兼容**：
  - 后端以 Maven shade jar + `jlink` 裁剪 JRE 随包分发，目标机免装 JDK/JRE，也不受目标机 Java 或 glibc 版本差异影响（对标原 Go 静态编译的跨发行版兼容性）；
  - 使用 MariaDB 官方 JDBC 驱动（`jdbc:mariadb://`），保留 `MYSQL_*` 环境变量名；WebSocket 空闲超时已关闭，长时间 ACP 推理不会掉线；
  - deb 通过 `Depends: mariadb-server` 自动安装系统源 MariaDB，并由 `postinst` 幂等创建 `agentchat` 库与用户；后端启动时自动建表，无需手工执行 SQL；
  - 入口脚本与 Python 模块使用 `AGENTCHAT_HOME`、`AGENTCHAT_PROJECT` 等环境变量，不写死开发机路径；提供 systemd 服务模板、环境诊断与远程服务定义安装器；
  - 支持宿主机应用服务器模式：后端监听 `0.0.0.0:8765`，虚拟机/局域网内的纯客户端直连宿主机 IP，无需端口转发或 socat 中转。
- **Debian/Ubuntu 安装包**：通过 `scripts/build_deb.sh` 构建一体化 deb，通过 `scripts/build_release.sh` 一键构建一体化/客户端/服务端全部 deb、AppImage、tar.gz 与 zip；安装后提供 `agentchat`、`agentchat-client`、`agentchat-server` 等命令。
- **客户端/服务端分离包**：桌面纯客户端与纯服务端各自独立打包（各含 deb + AppImage，服务端另有绿色 tar.gz），客户端不含后端/Agent/JRE，服务端不含 GUI；服务端停止时客户端明确报错退出、绝不自启后端。
- **跨平台无 GUI 客户端**：纯终端客户端，一套文件通吃 Linux/macOS/Windows，零 pip 依赖、无需 GTK、无需本机后端，服务器地址自选（本机或远端）。

## 系统架构

```text
GTK4 前端 / 无GUI客户端 / Agent 守护
                │  WebSocket (ws://host:8765/ws)
                ▼
      Java 21 后端 chat-server ────────── MariaDB（官方 JDBC）
      (shade jar + jlink 裁剪 JRE)         自动建库/建表
                │                          消息/文件/屏幕截图独立表
                │  HTTP /upload /file/{id}
                ▼
          本地文件存储（$AGENTCHAT_HOME/uploads）
          screen_frames / screen_sessions（30 天自动清理）
```

主要组件：

| 路径 | 说明 |
|---|---|
| `agents/` | Python 客户端、Agent 运行时、绑定管理、自定义 Agent、MCP、环境自举、服务安装器、数据库兼容与 ACP 适配、vendored `agent-client-protocol` |
| `backend-java/` | Java 21 后端：Jetty 12 同端口 WebSocket + HTTP 消息枢纽、Jackson 兼容 Go JSON 语义、MariaDB 官方 JDBC、账户/好友/群组/消息/文件接口、屏幕共享（`screen_frames`/`screen_sessions`、30 天清理、Agent `screen_instruction`）、按需拉起 worker、看门狗与自动建表 |
| `backend/` | 历史 Go 后端源码（已整体注释停用，仅保留作协议对照，不参与构建与运行） |
| `frontend/` | GTK4 图形前端、桌面环境兼容预检；`screen_auth.py` 为服务端本机采集与 PAM 口令鉴权辅助（仅服务端包），`screen_capture.py` 为客户端本机抓屏脚本（无 PAM 依赖，客户端包收录） |
| `android-client/` | Android Kotlin/Compose 客户端工程、协议与屏幕共享冒烟测试、构建说明 |
| `scripts/` | `agentchat` 统一入口、Java 后端自包含构建脚本、一体化 deb 与全量发行包 `build_release.sh`、自动建库授权脚本、ACP profile 构建脚本 |
| `systemd/` | 内置 `agentchat-server.service` 与 `agentchat-guard@.service` 模板 |
| `docs/` | 中文使用与设计文档 |
| `tests/` | Python 单元测试、静态检查与端到端测试；`backend-java/src/test` 为 Java 契约与状态机单测 |
| `THIRD_PARTY_NOTICES.md`、`THIRD_PARTY_LICENSES/` | 第三方组件声明与随二进制分发的许可证全文 |

## 环境要求

### 运行环境

- Linux（主要面向 Debian 系发行版，也兼容其他使用 systemd 或非 systemd init 的发行版）
- **Python 3.10+**：仅用于客户端、Agent 运行时与 GTK4 前端（随项目分发的 `agent-client-protocol 0.9.0` wheel 要求 Python `>=3.10,<3.15`，AppImage 内嵌 Python 3.12，Debian 12/Ubuntu 24.04 系统 Python 为 3.11/3.12）。deb 依赖系统 `python3 (>= 3.10)`、`python3-requests`、`python3-websocket`，**不再强制要求 `python3-venv`/`python3-pip`**；需要隔离环境时可自行安装 `python3-venv` 后运行 `agentchat setup`。
- MariaDB（系统源，Debian/Ubuntu 由 deb 自动安装）或 MySQL；后端内置自动建表，deb 安装时自动创建 `agentchat` 库与用户，无需手工建库。
- **无需目标机安装 JDK/JRE**：Java 后端随包携带 `jlink` 裁剪 JRE。
- 图形界面需要 GTK4：`python3-gi`、`gir1.2-gtk-4.0`（Debian/Ubuntu 包名），推荐安装 `fonts-noto-cjk`。
- 服务端屏幕通道由**服务端所在机器**采集画面并校验其系统锁屏口令：服务端需 Python 3.10+、`python3-gi`、`imagemagick`（服务端 deb 已通过 Depends 安装），Wayland 建议 `xdg-desktop-portal`，Pop!_OS COSMIC 优先使用自带 `cosmic-screenshot`；服务端须运行在有图形会话的桌面上。客户端本机抓屏通道不依赖 PAM（桌面用 `screen_capture.py` + `imagemagick`/portal/COSMIC，Android 用系统 MediaProjection 授权）。截图留存依赖 MariaDB。

### 构建环境

- JDK 21+（需含 `jlink`，用于编译 Java 21 与生成随包裁剪 JRE）与 Maven 3.x
- `bash`、`zip`/`dpkg-deb`（构建 deb 时需要 `dpkg-deb`；旧版 dpkg 需要 `fakeroot`）
- Python 依赖（源码运行或测试时）：`websocket-client`、`requests`、`websockets`

## 下载发行包

每个版本在 GitHub 与 Gitee 同步发布，任选其一：

| 发行包 | 适用 | 说明 |
|---|---|---|
| `agentchat-client-crossplatform.zip` | Linux / macOS / Windows | 跨平台无 GUI 客户端（68K），解压即用，只需 Python 3.10+，零 pip 依赖、无需 GTK、无需在本机启动后端；服务器自选（本机或远端） |
| `agentchat_26.12+cn4_x86_64.AppImage` | Linux x86_64 | 图形版，自包含 GTK4 运行时与 Java 后端，双击或无参数直接打开 GUI |
| `agentchat_26.12+cn4_amd64.deb` | Debian / Ubuntu amd64 | 图形版安装包，自带 Java 后端与裁剪 JRE，自动安装并配置 MariaDB，提供统一命令 `agentchat` |
| `agentchat-client_26.12+cn4_x86_64.AppImage` | Linux x86_64 | **纯客户端**图形版（~48 MB），不含后端/Agent；服务端停止时明确报错退出 |
| `agentchat-client_26.12+cn4_amd64.deb` | Debian / Ubuntu amd64 | **纯客户端**安装包，命令 `agentchat-client`，依赖系统 Python 3.10+ / GTK4 / imagemagick；支持本机抓屏，不含服务端 PAM 鉴权 |
| `agentchat-server_26.12+cn4_x86_64.AppImage` | Linux x86_64 | **纯服务端**（~46 MB），Java 21 自包含后端 + Agent 运行时，无 GUI |
| `agentchat-server_26.12+cn4_amd64.deb` | Debian / Ubuntu amd64 | **纯服务端**安装包（~44 MB），命令 `agentchat-server`，自动安装并配置 MariaDB、PAM 截图依赖（`python3-gi`、`imagemagick`） |
| `agentchat-server_26.12+cn4_x86_64.tar.gz` | Linux x86_64 | **纯服务端**绿色包（~46 MB），内容与服务端 AppImage 一致 |
| `agentchat-separated_26.12+cn4.zip` | 全平台 | **分离版整包分发**（~183 MB），含上面 5 个客户端/服务端包 + 说明 + MD5/SHA256 校验和 |
| `AgentChat-1.0.6-release.apk` / `AgentChat-1.0.6-debug.apk` | Android 8.0+ | **Android 手机客户端**（1.0.6），Kotlin + Compose + OkHttp，可选「服务端屏幕」（输入服务端锁屏密码）或「本机抓屏」（MediaProjection）；debug 包便于抓包，release 包已签名 |
| `agentchat-source-26.12+cn4.zip` | 全平台 | 项目源码（含 Android 客户端工程源码） |

> Gitee 单附件上限 100 MB，故 Gitee Release 提供整包的三个分卷 `agentchat-separated_26.12+cn4.z01` / `.z02` / `.zip`。下载到同一目录后执行 `zip -s 0 agentchat-separated_26.12+cn4.zip --out agentchat-separated-full.zip` 即可还原为完整单 zip；GitHub Release 直接提供完整单 zip。

> 客户端与服务端各有独立的 deb / AppImage，可分开部署：服务端跑在宿主机，客户端装在虚拟机或任意终端。详见 [客户端与服务端分离版本说明](docs/客户端与服务端分离版本说明.md)。

- **跨平台无 GUI 客户端**（tag `v26.12+cn1-headless`，客户端未变更）：[GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn1-headless) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12+cn1-headless)
- **Java 后端 GUI 版与源码**（GitHub tag `v26.12+cn4-java` / Gitee tag `v26.12-cn3-java`）：[GitHub](https://github.com/luotprox/agentchatApp/releases/tag/v26.12%2Bcn3-java) · [Gitee](https://gitee.com/qq2297414100/agentchatApp/releases/v26.12-cn3-java)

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
sudo apt install ./dist/agentchat_26.12+cn4_amd64.deb
```

安装时通过 `Depends` 自动安装系统源 `mariadb-server`，`postinst` 会自动启动服务并幂等创建 `agentchat` 库与 `agentchat` 用户（默认密码 `agentchat`，本机 `localhost:3306`）；后端启动时自动建表。**安装后无需手动建库建表**，也不会自动启用 systemd 服务。

安装后：

```bash
agentchat server                # 启动 Java 后端，默认 0.0.0.0:8765
agentchat db diagnose           # 只读诊断 MariaDB/MySQL 连通性
agentchat db init               # 查看自定义凭据时的建库授权 SQL 与 DSN 示例
agentchat register 001 mypass   # 另开终端：注册新账户（账户ID 由用户自定）
agentchat --GUI                 # 打开 GTK4 图形界面
```

如使用自定义数据库凭据，可写入环境变量或 `$AGENTCHAT_HOME/env` 后重启后端。需要开机自启时由用户显式安装服务：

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

# 1. 构建 Java 自包含后端（Maven shade jar + jlink 裁剪 JRE）
bash scripts/build_backend.sh

# 2. 准备 MariaDB 与 Python 客户端依赖（详见方式一的自动建库说明）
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

### 宿主机应用服务器 + 虚拟机纯客户端

后端监听 `0.0.0.0:8765` 连接宿主机本地 MariaDB，虚拟机内只运行客户端并指向宿主机桥接 IP（如 `192.168.122.1:8765`），即可共享同一套数据库与账户，无需 socat 或额外端口映射。

## 分离版使用教程：服务端与客户端

分离版把「服务端」与「客户端」做成互不依赖的独立包，各有 deb 与 AppImage 两种格式（另有绿色服务端 tar.gz）。**先启动服务端，再运行客户端**；服务端是唯一中枢，客户端只按 `ws://<服务端IP>:8765/ws` 协议连接它，服务端停止时客户端会明确报错退出、绝不在本机拉起后端。

也可以直接下载整包 `agentchat-separated_26.12+cn4.zip`（内含下面全部 5 个包 + 说明 + 校验和；Gitee 因单附件上限 100 MB 提供 `.z01`/`.z02`/`.zip` 分卷，见[下载发行包](#下载发行包)）。

### 一、服务端使用教程（宿主机）

服务端包含 Java 21 自包含后端（免装 JDK）、Agent 运行时（Hermes / opencode 等 ACP 绑定）、自动建库脚本与 systemd 模板，**不含 GUI**。前置要求：MariaDB 10.x、Python 3.10+、已安装并绑定所需 Agent CLI。

选一种方式安装并启动：

```bash
# 方式 A：deb（推荐，Depends 自动装 MariaDB，postinst 幂等建库授权）
sudo dpkg -i agentchat-server_26.12+cn4_amd64.deb
agentchat-server db init              # 幂等创建 agentchat 库与用户（安装时已自动执行）
agentchat-server 0.0.0.0:8765         # 启动后端，WS + HTTP 同端口

# 方式 B：AppImage（免安装，无参数默认监听 0.0.0.0:8765）
./agentchat-server_26.12+cn4_x86_64.AppImage --appimage-extract-and-run 0.0.0.0:8765
./agentchat-server_26.12+cn4_x86_64.AppImage --appimage-extract-and-run db init

# 方式 C：绿色 tar.gz（免安装）
tar -mzxf agentchat-server_26.12+cn4_x86_64.tar.gz
cd agentchat-server_26.12+cn4_x86_64
./scripts/agentchat-server db init
./scripts/agentchat-server 0.0.0.0:8765
```

启动后验证服务端就绪：

```bash
ss -tlnp | grep 8765                  # 应看到 0.0.0.0:8765 处于 LISTEN
curl -i http://127.0.0.1:8765/        # 返回 404 Not Found 即代表后端可达（根路径无页面）
```

跨机访问需在服务端放行端口（默认 `8765/tcp`）：

```bash
sudo ufw allow 8765/tcp               # Ubuntu / Debian ufw
# 或 firewall-cmd --add-port=8765/tcp --permanent && firewall-cmd --reload  # RHEL 系
```

如需开机自启与崩溃重启，可安装随包 systemd 模板 `agentchat-server.service`（在服务端 deb 的 `/usr/share/agentchat-server/systemd/` 或绿色包 `systemd/` 下），按模板占位符渲染 `AGENTCHAT_HOME`、`AGENTCHAT_PROJECT`、`AGENTCHAT_USER` 等后启用。

**服务端数据与排障**：
- 聊天记录全部保存在服务端 MariaDB `agentchat` 库：好友私聊在 `messages` 表，群聊在 `group_messages` 表；实时屏幕共享截图独立存于 `screen_frames` / `screen_sessions` 表（30 天自动清理）；客户端本地不存正文。
- Agent 绑定表在 `$AGENTCHAT_HOME/bindings.json`（默认 `~/.config/agentchat/`），只存凭证引用不存明文 Key；Agent 运行时需与服务端同机（后端本地 spawn worker）。
- 数据库连接失败时可用 `MYSQL_*` 环境变量或 `$AGENTCHAT_HOME/env` 覆盖凭据后重启；详细分层排查见[虚拟机部署与连接排障指南](docs/虚拟机部署与连接排障指南.md)。

### 二、客户端使用教程（虚拟机 / 任意终端）

客户端只含 GTK4 图形前端、无 PAM 依赖的 `screen_capture.py` 与 6 个纯标准库依赖模块，**不含后端、Agent 运行时、数据库与服务端 `screen_auth.py`**。系统需 Python 3.10+、GTK4（`python3-gi`、`gir1.2-gtk-4.0`，推荐 `fonts-noto-cjk`）与 `imagemagick`；deb 已通过 Depends 自动安装。「本机抓屏」由客户端抓自己设备画面，「服务端屏幕」的画面与口令校验均在服务端所在机器完成。

选一种方式安装并启动：

```bash
# 方式 A：deb
sudo dpkg -i agentchat-client_26.12+cn4_amd64.deb
agentchat-client --set-addr 192.168.122.1:8765   # 保存默认服务端地址（本机可填 127.0.0.1:8765）
agentchat-client                                  # 启动图形客户端（也可从桌面菜单打开）

# 方式 B：AppImage（免安装）
./agentchat-client_26.12+cn4_x86_64.AppImage 192.168.122.1:8765
# 也可把地址写入 ~/.config/agentchat/server_addr，之后无参数直接运行
```

客户端入口在打开 GUI 前先做 TCP 探测：连不上时输出「无法连接到服务端 `<IP>:8765`（连接被拒绝或超时）。纯客户端不内置后端，服务端停止时无法使用。」并 `exit 1`，不会自启后端。

**登录与注册**（都在 GUI 登录窗口完成，纯客户端不需要命令行 `register`）：
1. 在「服务器地址」栏填写 `<服务端IP>:8765`（不带端口会自动补 `:8765`，也接受 `http://` / `ws://` 前缀）；
2. 首次使用点「注册新账户」，填入自定义账户 ID 与密码（成功后再用该 ID 登录；账户与聊天记录存在服务端，换客户端也能用同一账户）；
3. 输入账户 ID 与密码点「登录」即可进入主界面，可私聊、群聊、@ 唤醒 Agent、管理好友/群组与 Agent 绑定。
4. 登录成功后会把地址写入 `~/.config/agentchat/last_login_addr`，下次启动自动预填。

### 三、典型部署场景与连通性自检

以「宿主机跑服务端 + 虚拟机跑纯客户端」为例（宿主机桥接 IP 假设 `192.168.122.1`）：

```bash
# 1. 宿主机：启动服务端并放行端口
agentchat-server 0.0.0.0:8765
sudo ufw allow 8765/tcp

# 2. 虚拟机：先测网络连通性，再启动客户端
ping 192.168.122.1
curl -i http://192.168.122.1:8765/      # 返回 404 表示服务端可达
./agentchat-client_26.12+cn4_x86_64.AppImage 192.168.122.1:8765
```

| 现象 | 含义与处理 |
|---|---|
| `Connection refused` / 连接被拒绝 | 服务端未启动，或端口/防火墙不对：确认宿主机 `ss -tlnp \| grep 8765` 在监听、ufw 放行、地址 IP 正确 |
| 连接超时 | 网络不通或被防火墙丢弃：检查桥接/NAT、虚拟机能否 `ping` 通宿主机、云主机安全组 |
| 客户端报「无法连接」且 8765 仍停止 | 正常现象：纯客户端不自启后端，须先启动服务端 |
| 账号密码正确但登录失败 | 账户未注册：在 GUI 登录页点「注册新账户」先注册 |

更多协议、端口与排障细节见[客户端与服务端分离版本说明](docs/客户端与服务端分离版本说明.md)与[虚拟机部署与连接排障指南](docs/虚拟机部署与连接排障指南.md)。

## 实时截图：双通道 + Agent 周期查看分析

桌面 GTK4 客户端与 Android APK 均提供两条独立截图通道（`screen_start.source`，均写独立表、30 天清理、不进聊天记录、不计未读）：

| 通道 | 画面来源 | 发起与鉴权 |
|---|---|---|
| `server`（「服务端屏幕」） | **服务端所在机器（宿主机）** | 开启时输入服务端机器的真实系统锁屏密码；服务端 `scripts/screen_auth.py` 经 `libpam.so.0` 实时校验（无常量、不落盘、改系统密码即同步），由 `ScreenCaptureService` 定时抓帧 |
| `client`（「本机抓屏」） | **发起客户端自己的设备**（桌面本机 / 手机） | 由客户端自己发起、无需服务端密码；桌面用 `frontend/screen_capture.py`（无 PAM 依赖），Android 用 MediaProjection 前台服务，按 2–5 秒一帧经 `POST /screen/upload` 上传 |

- **同源归属**：两通道均强制 `owner_id = target_id = 发起者本人`、`target_type = private`，画面仅回显发起者本人与指定 Agent，**不发给聊天对方**；`source=server` 会话拒绝客户端上传帧，WS `screen_frame` 一律拒绝。
- **Agent 周期查看与分析**：`ScreenAgentNudgeService` 按帧产生节奏给指定 Agent 下发 `screen_instruction`，含来源说明、完整 `file_url` 与最近 3 帧 URL 便于对比；Agent 侧（`agents/agent_client.py`）下载帧、计算哈希判断是否变化，把图片路径与元数据交给绑定的 agent runtime 周期性查看并分析异常原因，仅在发现异常或需汇报时回复（静默帧不刷屏）。画面静止时每 3 个采集周期兜底巡检一次，`AGENTCHAT_SCREEN_NUDGE=0` 可关闭，`AGENTCHAT_SCREEN_PUBLIC_BASE` 为远端 Agent 指定 HTTP 基址。
- **低帧率与清理**：服务端默认每 20 秒（可配置 `interval_sec`）采集一帧 720px 宽 PNG（`AGENTCHAT_SCREEN_WIDTH` 可调），支持 COSMIC `cosmic-screenshot` / Wayland portal / GNOME Shell / X11。`ScreenRetentionService` 每 6 小时删除超过 30 天的帧、无引用文件记录及磁盘文件（`AGENTCHAT_SCREEN_RETENTION_DAYS` 可调，`<=0` 关闭）。
- **依赖**：服务端 deb 已 `Depends: python3-gi, imagemagick` 且需有图形会话；纯客户端 deb 亦带 `imagemagick` 作为本机抓屏 X11 回退，AppImage 客户端建议系统具备 `cosmic-screenshot` / `xdg-desktop-portal` 或 `imagemagick`。

## 常用命令

| 命令 | 说明 |
|---|---|
| `agentchat register <账户ID> [密码] [地址:端口]` | 向服务器注册新账户，账户ID 由用户自定（默认连 `127.0.0.1:8765`） |
| `agentchat <账户ID> [密码] [地址:端口]` | 启动无 GUI Agent 客户端 |
| `agentchat --GUI [地址:端口]` | 启动 GTK4 图形前端（`--gui` / `-g` / `gui` 也可） |
| `agentchat <账户ID> [密码] --GUI [地址]` | 打开 GUI 并预填账户/密码 |
| `agentchat server [地址:端口]` | 启动 Java 后端（默认 `0.0.0.0:8765`） |
| `agentchat guard start\|stop\|status [地址]` | 一键管理守护进程（daemon 模式用） |
| `agentchat service ...` | systemd 服务模板、远程服务定义安装与环境诊断 |
| `agentchat mcp on\|off\|status\|install\|uninstall` | MCP 开关与注入管理 |
| `agentchat db diagnose\|init` | 数据库诊断 / 自定义凭据建库授权 SQL 指引 |
| `agentchat setup [--upgrade] [--venv-only]` | 可选：建 venv 并安装 Python 依赖（需自行安装 `python3-venv`，绕开 PEP 668） |
| `agentchat env-status` | 查看 venv、依赖、GI/GTK4、发行版与 PEP 668 状态 |
| `agentchat build [输出路径]` | 构建 Java 自包含后端（shade jar + jlink JRE） |
| `agentchat acp-check <agent>\|--all [--fix]` | ACP 命令探测与固化 |
| `agentchat acp-hint <agent>` | 查看当前发行版的 Agent 安装提示 |

登录无 GUI 客户端后可用 `/help` 查看聊天、绑定、调用、唤醒模式和自定义 Agent 等命令。

## 配置

配置根目录默认是 `~/.config/agentchat`，可通过环境变量覆盖。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `AGENTCHAT_HOME` | `~/.config/agentchat` | 配置、绑定、会话、日志、上传与可选 venv 的根目录 |
| `AGENTCHAT_PROJECT` | 自动推断 | 项目根目录（包含 `agents/agent_client.py`） |
| `AGENTCHAT_PYTHON` | 自动选择 | 运行 Python 客户端/worker 的解释器 |
| `MYSQL_HOST` | `localhost` | MariaDB/MySQL 地址 |
| `MYSQL_PORT` | `3306` | MariaDB/MySQL 端口 |
| `MYSQL_USER` | `root` | 数据库用户（deb 自动建库后可用 `agentchat`） |
| `MYSQL_PASSWORD` | 空 | 数据库密码（deb 自动建库默认 `agentchat`） |
| `MYSQL_DB` | `agentchat` | 数据库名 |
| `UPLOAD_DIR` | `$AGENTCHAT_HOME/uploads` | 文件上传目录（含屏幕共享截图文件） |
| `AGENTCHAT_SCREEN_RETENTION_DAYS` | `30` | 屏幕共享截图保留天数，后台每 6 小时清理；`<=0` 禁用清理 |
| `AGENTCHAT_SCREEN_NUDGE` | `1` | 是否按新帧向指定 Agent 下发 `screen_instruction`（`0` 关闭） |
| `AGENTCHAT_SCREEN_NUDGE_POLL_MS` | `5000` | Agent 截图指令轮询间隔（毫秒） |
| `AGENTCHAT_SCREEN_AUTH` | 自动查找 | `screen_auth.py` 路径（默认服务端 `scripts/screen_auth.py`） |
| `AGENTCHAT_SCREEN_CAPTURE` | `1` | 服务端本机自动抓帧开关（`0` 关闭） |
| `AGENTCHAT_SCREEN_WIDTH` | `720` | 服务端采集帧的最大宽度（像素） |
| `AGENTCHAT_SCREEN_PUBLIC_BASE` | `http://127.0.0.1:<port>` | 下发给远端 Agent 的截图 HTTP 基址 |

可将数据库环境变量写入 `$AGENTCHAT_HOME/env`（例如 `~/.config/agentchat/env`），入口脚本和各 Python 模块会读取该文件。

唤醒模式保存在 `$AGENTCHAT_HOME/wake_mode.json`，可通过 GUI 下拉框、无 GUI 的 `/wake-mode` 或 `/mode` 切换。

## 构建与测试

### 构建后端

```bash
bash scripts/build_backend.sh
# 或指定输出路径
bash scripts/build_backend.sh /tmp/chat-server
```

默认使用 JDK 21+ 编译并打包 shade jar，再用 `jlink` 生成随包裁剪 JRE；输出目录包含启动器 `chat-server`、jar 与 `runtime/`，可整体拷贝到同架构机器运行。仅支持构建机同架构（amd64/arm64），不可交叉构建。

### 构建全部 deb / AppImage / zip 发行包

```bash
# 一键重建 26.12+cn4 的全部客户端/服务端/一体化 deb、AppImage、tar.gz、整包 zip、源码 zip 与 SHA256SUMS
bash scripts/build_release.sh

# 或单独构建一体化 deb（支持 amd64 / arm64）
bash scripts/build_deb.sh
AGENTCHAT_DEB_VERSION=26.12+cn4 AGENTCHAT_DEB_ARCH=amd64 bash scripts/build_deb.sh
```

分离版单独构建：`dist/appimage-build/build_client_deb.sh`、`build_client_appimage.sh`、`build_server_deb.sh`、`build_server_appimage.sh`、`build_server_bundle.sh`、`build_distribution_zip.sh`；统一读取 `AGENTCHAT_RELEASE_VERSION`。AppImage 使用项目自带的 `appimagetool-x86_64.AppImage`，全部产物输出到 `dist/`。

### 运行测试

```bash
AGENTCHAT_PYTHON=/path/to/venv/bin/python3 bash tests/run_all.sh
cd backend-java && mvn test     # Java 后端契约与状态机单测
```

Python 侧测试会静态检查 Python/Shell 并运行单元测试与端到端测试；部分端到端测试需要本机已启动后端、数据库或可用的 Agent 环境。测试脚本会使用独立临时 `AGENTCHAT_HOME`，避免污染真实绑定表。

## 文档

- [唤醒模式说明](docs/唤醒模式说明.md)
- [链式调度设计说明](docs/链式调度设计说明.md)
- [自定义 Agent 接入说明](docs/自定义Agent接入说明.md)
- [远程服务定义安装说明](docs/远程服务定义安装说明.md)
- [虚拟机部署与连接排障指南](docs/虚拟机部署与连接排障指南.md)
- [Android 客户端 APK 设计说明](docs/Android客户端APK设计说明.md)
- [客户端与服务端分离版本说明](docs/客户端与服务端分离版本说明.md)

## 许可证与第三方声明

本项目采用 [MIT License](LICENSE)。

随项目分发或打包进 shade jar 的第三方组件及其许可证文本见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 `THIRD_PARTY_LICENSES/`：

- `com.fasterxml.jackson.core:jackson-databind`（2.18.2）：Apache-2.0
- `org.eclipse.jetty` / `jetty-websocket-jetty-server`（12.0.15）：EPL-2.0 / Apache-2.0
- `org.mariadb.jdbc:mariadb-java-client`（3.4.1）：LGPL-2.1
- `agent-client-protocol`（vendored wheel）：Apache-2.0

由系统包提供的 Python、GTK4、字体与 MariaDB/MySQL 等依赖不随本项目复制分发，其许可证由对应发行版软件包提供。
