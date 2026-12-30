# Android 客户端（APK）设计说明

> 本文是交给下一次会话接手的开发设计文档。目标：**后端零改动**，仅新增一个 Android 前端，通过现有 WebSocket / HTTP 协议连接 AgentChat Java 后端，实现手机端即时通讯。

---

## 1. 目标与范围

### 1.1 核心原则

- **不修改后端任何代码**：后端已是 `Java 21 + Jetty 12 + MariaDB`，监听 `0.0.0.0:8765`，WebSocket 与 HTTP 同端口，协议稳定。
- **只新增 Android 前端**：按现有 JSON 协议对接，与桌面端 GTK4 客户端、VM 纯客户端处于同一地位，共享同一套数据库与账户。
- **复用协议而非代码**：`frontend/chat_gui.py`（3557 行 Python + GTK4）与 `agents/*.py`（本地 Agent/ACP/守护）无法在 Android 复用，UI 与网络层用 Kotlin 重写。

### 1.2 手机端要做的（MVP）

| 模块 | 功能 |
|------|------|
| 连接与登录 | 服务器地址输入（默认预填 + 可改）、注册、登录、登录态本地保存、断线重连 |
| 会话列表 | 好友列表、群列表、未读总数、按会话展示最近消息 |
| 私聊 | 一对一消息收发、历史记录拉取、未读清零 |
| 群聊 | 群消息收发、@提及、群成员查看 |
| 好友/群管理 | 搜索用户、加好友、处理好友申请、建群、入群、邀请、退群 |
| 文件 | 图片/文件上传、下载与预览 |
| 在线状态 | 在线列表、Agent 状态展示（只读） |

### 1.3 手机端明确不做（桌面端特权，勿移植）

本地 Hermes / opencode 的 ACP 绑定、agent 守护进程、systemd 服务安装、ondemand worker、MCP、链式协作调度、`agent_status` 广播的发起、`/custom-agent` 等。手机端是**纯聊天客户端**，不运行本地 Agent 运行时。

---

## 2. 总体架构

```
┌────────────────────────────┐        WebSocket ws://<server>:8765/ws
│  Android APK (Kotlin)      │ ─────────────────────────────────────────┐
│  UI: Jetpack Compose       │        HTTP  POST /upload  GET /file/{id} │
│  Net: OkHttp WebSocket     │ ◀────────────────────────────────────────┤
│  State: ViewModel+StateFlow│                                          │
│  Local: DataStore(地址/登录)│                                          │
└────────────────────────────┘                                          ▼
                                            ┌──────────────────────────────────┐
                                            │ Java 后端 0.0.0.0:8765 (不改)    │
                                            │  WsRouter / HttpRoutes           │
                                            │  MariaDB agentchat (10 张表)     │
                                            └──────────────────────────────────┘
                                                       ▲
                                            桌面 GTK4 / VM 纯客户端共用同一后端
```

**地址填写**：手机与后端在同一局域网时填宿主机局域网 IP（如 `192.168.1.10:8765`）；未写端口时前端自动补 `:8765`。后端默认监听 `0.0.0.0:8765`，无需端口转发。

---

## 3. 技术选型

| 层 | 选型 | 理由 |
|----|------|------|
| 语言 | Kotlin | Android 官方首选，协程处理 WS 异步 |
| UI | Jetpack Compose + Material 3 | 声明式，适合聊天列表/气泡 |
| 网络 | OkHttp（WebSocket + HTTP） | 成熟稳定，自带重连/超时 |
| 异步 | Kotlin Coroutines + Flow | WebSocket 接收、UI 状态刷新 |
| 架构 | MVVM（ViewModel + StateFlow） | 网络层与 UI 解耦 |
| 本地存储 | DataStore Preferences | 保存服务器地址、账户ID/密码、登录态 |
| 图片 | Coil | 加载 `/file/{id}` 图片消息 |
| 最低版本 | `minSdk 26`（Android 8.0） | 覆盖绝大多数在用设备 |

> 可选：Room 做本地消息缓存以提升离线体验，但 MVP 阶段可直接以服务端 `history_session` 为准，暂不引入。

---

## 4. 后端协议对接清单（**以源码为准，逐字段核对**）

协议源码位置：`backend-java/src/main/java/cn/agentchat/server/` 下 `WsMessage.java`（全协议载体）、`ChatMsg.java`（消息对象）、`WsRouter.java`（分发）、各 `*Handler.java`（业务）。

### 4.1 通用约定

- WebSocket 端点：`ws://<host>:8765/ws`，传输 **JSON 文本帧**。
- 每个消息必须有 `"type"` 字段（唯一不带 omitempty 的字段）。
- **omitempty 规则**（发送时）：值为 `false` / `0` / `""` / 空数组的字段会被省略，不要依赖它们存在；解析响应时对缺失字段给默认值。
- 例外：`ChatMsg` 的 `from / to / content / time / room` 五个字段**恒输出**（空值为 `""`），群聊时 `to` 或 `room` 用 `group_id` 填充。
- 未知类型或数据库未就绪会收到 `{"type":"error","msg":"..."}`。
- 时间格式：`yyyy-MM-dd HH:mm:ss`（后端 `TIME_FMT`）或 RFC3339Nano（历史查询 `DATE_FORMAT`），按界面需要格式化。

### 4.2 字段总表（`WsMessage` 的 JSON 名，snake_case）

```
type, id, password, new_password, old_password, from, to, content, time, room,
success, msg, users, messages[], limit, target_id, group_id, group_name, keyword,
request_id, status, unread_count, requests[], from_users[], friends[], group_ids[],
mentions[], msg_type, chain_limit, chain_path, role,
file_id, file_name, file_size, file_url, file_type
```

`ChatMsg`（位于 `messages[]`）：`from, to, content, time, room, msg_type, file_id, file_name, file_size, file_url, file_type`

### 4.3 客户端发起 → 服务端响应

#### 账户
| 请求 type | 请求字段 | 响应 type | 响应字段 |
|-----------|----------|-----------|----------|
| `register` | `id`, `password` | `register_result` | `success`, `msg` |
| `login` | `id`, `password` | `login_result` | `success`, `msg`；失败 `msg="账户不存在或密码错误"` / `"该账户已在线"` |
| `passwd` | `from`(账户ID), `old_password`, `new_password` | `passwd_result` | `success`, `msg` |
| `remove` | `id`, `password` | `remove_result` | `success`, `msg` |
| `search_user` | `from`, `keyword` | `search_result` | `success`, `msg`, `users[]` |

#### 好友
| 请求 type | 请求字段 | 响应 type |
|-----------|----------|-----------|
| `friend_list` | `from` | `friend_list_result`（`success`, `friends[]`） |
| `pending_items` | `from` | `pending_items_result`（`items[]`，含 `item_type`/`id`/`from_id`/`msg`/`time`） |
| `add_friend` | `from`, `to`（目标ID） | `add_friend_result` + 对方收到 `friend_request_notify` |
| `accept_friend` | `from`, `request_id` | `accept_friend_result` + 双方 `friend_accepted_notify` |
| `reject_friend` | `from`, `request_id` | `reject_friend_result` + `friend_rejected_notify` |
| `delete_friend` | `from`, `target_id` | `delete_friend_result` + `friend_deleted_notify` |

#### 群组
| 请求 type | 请求字段 | 响应 type |
|-----------|----------|-----------|
| `group_list` | `from` | `group_list_result`（`success`, `users[]` 即群ID列表） |
| `group_members` | `from`, `group_id` | `group_members_result`（`users[]`） |
| `create_group` | `from`, `group_name` | `create_group_result`（回带 `group_id`） |
| `join_group` | `from`, `group_id` | `join_group_result` |
| `leave_group` | `from`, `group_id` | `leave_group_result` |
| `group_invite` | `from`, `to`, `group_id` | `group_invite_result` + 对方 `group_invite_notify` |
| `accept_invite` | `from`, `request_id` | `accept_invite_result` + `group_invite_accepted_notify` |
| `kick_group_member` | `from`, `group_id`, `target_id` | `kick_group_member_result` + `group_member_kicked_notify` / `kicked_from_group_notify` |
| `remove_group` | `from`, `group_id` | `remove_group_result` + `group_dissolved_notify` |
| `check_group` | `from`, `group_id` | `check_group_result` |

#### 消息与查询
| 请求 type | 请求字段 | 响应 / 广播 |
|-----------|----------|-------------|
| `say`（私聊） | `from`, `to`, `room="main"`, `content`, `msg_type="text"`，文件消息另带 `file_id/file_name/file_size/file_type/file_url` | 服务端向收发双方广播 `msg`（`from,to,content,time,room,msg_type,file_*`） |
| `group_msg`（群聊） | `from`, `group_id`, `content`, `msg_type="text"`, `mentions[]`（可选），文件字段同上 | 向所有群成员广播 `group_msg` |
| `history_session`（**会话历史，主用**） | `from`(自己), `to`(对方ID，群聊可空), `room`(群ID 或 `"main"`), `limit` | `history_session_result`（`success`, `messages[]`, `room`, `to`, `msg`） |
| `history`（全局历史，备用） | `limit` | `history`（`messages[]`） |
| `unread_count` | `from` | `unread_count_result`（`unread_count` 为总数） |
| `mark_read` | `from`, `to`, `room` | `mark_read_result` |

#### 在线/状态（只读）
| 请求 type | 响应 / 广播 |
|-----------|-------------|
| `online_list` | 广播 `online_list`（`users[]`） |
| `agent_list` | `agent_list_result` |
| （服务端推送） | `agent_status`（手机端仅展示，不发起） |

### 4.4 HTTP 接口

| 接口 | 说明 |
|------|------|
| `POST /upload?from=<账户ID>` | `multipart/form-data`，文件字段名 `file`。返回 JSON：`success`、`file_id`、`file_name`、`file_size`、`file_type`（`image`/`video`/`file`）、`file_url`（形如 `/file/<file_id>`） |
| `GET /file/<file_id>` | 下载文件，支持 `Range`（断点/分片） |

**发文件的完整流程**：先 `POST /upload` 拿到 `file_url` 等元信息 → 再发一条 `say`（私聊）或 `group_msg`（群聊），`content` 填 `[文件] <文件名>`，并带上 `file_id/file_name/file_size/file_type/file_url`、`msg_type` 取文件类型。展示时按 `file_url` 拼出完整地址 `http://<server>:8765` + `file_url`。

### 4.5 聊天记录存储位置（便于核对数据）

- 私聊：`messages` 表（`from_agent, to_agent, content, timestamp, room, msg_type, file_*`），双向查询。
- 群聊：`group_messages` 表（`group_id, from_agent, content, timestamp, msg_type, file_*`）。
- 未读：`unread_count` 表。
- 数据库：宿主机 MariaDB `agentchat`（默认 `/var/lib/mysql/`），Android 端**无需直接访问数据库**，全部经 WS/HTTP。

---

## 5. 关键时序

### 5.1 启动与登录

```
1. 读取 DataStore 保存的 server / accountId / password
2. 建立 ws://<server>/ws
3. 发送 {"type":"login","id":...,"password":...}
4. 收到 login_result：
   - success=true  → 进入主界面，依次发送初始化请求：
       friend_list, group_list, pending_items, unread_count, online_list
   - success=false → 显示 msg，停留登录页
5. 启动后台接收协程，按 type 分发到对应 StateFlow
```

### 5.2 发送私聊消息

```
用户点击发送 → 发 {"type":"say","from":myId,"to":targetId,"room":"main","content":...,"msg_type":"text"}
→ 服务端入库并广播 msg → 接收协程收到 msg → 追加到当前会话消息列表
→ 可发 mark_read 清零未读
```

### 5.3 发送群聊消息

```
发 {"type":"group_msg","from":myId,"group_id":gid,"content":...,"msg_type":"text","mentions":[...]}
→ 服务端广播 group_msg 给所有成员 → 接收端按 group_id 归入对应群会话
```

### 5.4 打开某个会话拉历史

```
发 {"type":"history_session","from":myId,"to":(私聊对方ID/群聊为空),"room":(群ID/"main"),"limit":100}
→ 收 history_session_result.messages[]（按 msg_id DESC，UI 需按时间正序展示）
→ 发 mark_read（from=myId, to, room）
```

### 5.5 断线重连

WebSocket 关闭/异常 → 指数退避重连（1s→2s→4s…上限 30s）→ 重连成功后自动重发 `login` 并重跑 5.1 的初始化请求，刷新会话与未读。

---

## 6. 页面与模块设计

| 页面 | 内容 |
|------|------|
| 登录/注册页 | 服务器地址、账户ID、密码；登录/注册切换；记住地址与账户 |
| 会话列表页（主页） | 好友与群聊两个 Tab 或混合列表；未读角标；下拉刷新 |
| 聊天页 | 消息气泡（自己/他人不同色、Sender 着色）、时间、文件/图片卡片、输入框、发送按钮、附件按钮 |
| 好友管理页 | 好友列表、搜索加好友、待处理申请（同意/拒绝）、删除好友 |
| 群组页 | 我的群、建群、群成员、邀请入群、退群/解散、处理群邀请 |
| 设置页 | 服务器地址修改、账户信息、修改密码、退出登录 |

**会话判定规则**（与后端 `HistoryHandler.historySession` 一致）：`room` 非空且不等于 `"main"` → 群聊会话（查 `group_messages`，按 `group_id`）；否则为私聊（查 `messages`，双向）。

---

## 7. 建议工程结构

```
android-client/                      # 新建独立目录，不动现有源码
├── settings.gradle.kts
├── build.gradle.kts
├── app/
│   ├── build.gradle.kts             # minSdk 26, Compose, OkHttp, Coil
│   └── src/main/
│       ├── AndroidManifest.xml      # INTERNET 权限
│       ├── res/xml/network_security_config.xml  # 允许局域网明文 HTTP/WS
│       └── java/cn/agentchat/android/
│           ├── AgentChatApp.kt      # Application
│           ├── protocol/
│           │   ├── WsMessage.kt     # 数据类 + JSON 序列化（字段对齐 WsMessage.java）
│           │   └── ChatMsg.kt
│           ├── net/
│           │   ├── ChatSocket.kt    # OkHttp WebSocket 单例、收发、重连
│           │   └── HttpApi.kt       # /upload、/file/{id}
│           ├── store/
│           │   └── Prefs.kt         # DataStore：server / 账户 / 登录态
│           ├── ui/
│           │   ├── LoginScreen.kt
│           │   ├── ConversationListScreen.kt
│           │   ├── ChatScreen.kt
│           │   ├── FriendsScreen.kt
│           │   ├── GroupsScreen.kt
│           │   └── SettingsScreen.kt
│           └── viewmodel/
│               └── ChatViewModel.kt # 集中处理 type 分发与状态
```

**Android 明文网络注意**：Android 9+ 默认阻止明文 HTTP/WebSocket，必须在 `network_security_config.xml` 中允许 `cleartextTrafficPermitted="true"`，并在 Manifest 的 `<application>` 引用；否则连 `ws://192.168.x.x:8765` 会被系统拦截。

---

## 8. 开发阶段与验收标准

| 阶段 | 内容 | 验收 |
|------|------|------|
| P0 | 工程骨架 + 协议数据类 + WebSocket 连接 | 能连 `ws://<server>:8765/ws`，登录成功拿到 `login_result` |
| P1 | 会话列表 + 私聊收发 + 历史 | 两账户间收发消息、拉历史、未读变化正常 |
| P2 | 群聊 + 好友/群管理 | 建群、群消息、加好友/处理申请全流程通 |
| P3 | 文件上传下载 + 图片预览 | 发图片/文件另一端可下载打开 |
| P4 | 断线重连 + 登录态保持 + 细节打磨 | 杀后端再起能自动重连；重启 APP 免重登 |

**对照验证**：每一步都用现有桌面 GTK4 客户端或 VM 纯客户端连同一后端做交叉验证——同一账户、同一会话，两端消息一致即协议对接正确。

---

## 9. 交接要点（给下一次会话）

1. **先读本文第 4 节协议清单**，字段以 `backend-java/src/main/java/cn/agentchat/server/WsMessage.java` 和各 `*Handler.java` 为准，本文已据源码核对。
2. **后端不要改**；如需本地联调，按 `docs/虚拟机部署与连接排障指南.md` 启动 `bash ~/start-appserver.sh`（`0.0.0.0:8765`）。
3. 服务器地址默认可预填宿主机局域网 IP，端口 `:8765`；手机与后端需同一局域网且后端监听 `0.0.0.0`。
4. 别忘了 Android 明文网络配置（见第 7 节），否则 WS 连不上。
5. MVP 聚焦聊天主链路，本地 Agent/ACP/守护等桌面能力一律不移植。
6. 完成后可将 `android-client/` 作为独立模块纳入本仓库，并在此文档补充构建与签名说明。

---

## 10. 一句话总结

> 后端零改动，协议现成（约 30 种 WS 消息 + 2 个 HTTP 接口）；用 Kotlin + Compose + OkHttp 重写一个手机聊天前端，按本文第 4 节逐字段对接即可。核心难点是 UI 重写与断线重连，不涉及任何后端或数据库改造。

---

## 11. 实现落地记录（P0–P4 已实现）

工程位于仓库 `android-client/`，独立 Gradle 模块，未改动任何后端源码。技术选型与第 3、7 节一致（Kotlin 2.0.21、Compose BOM 2024.12.01、OkHttp 4.12.0、DataStore、Coil、minSdk 26 / compileSdk 35、AGP 8.7.3 + Gradle 8.11.1）。

### 11.1 第 4 节协议清单勘误（**以源码为准，实测验证**）

第 4 节表格有 9 处与 `backend-java` 源码不一致，实现按下表右列处理，并用 `android-client/tools/protocol_smoke_test.py` 对运行中的 `8765` 后端做了 36 项冒烟验证（36/36 通过）：

| 请求 / 响应 | 第 4 节写法 | 源码实际 |
| --- | --- | --- |
| `add_friend` | `from`, `to` | `from`, **`target_id`**（`FriendHandler.addFriend`） |
| `delete_friend` | `from`, `target_id` | `from`, **`to`**（`FriendHandler.deleteFriend`） |
| `kick_group_member` | `target_id` | **`to`**（`GroupHandler.kickGroupMember`） |
| `passwd` | `from` 作账户ID | **`id`**（`AccountHandler.passwd`） |
| `create_group` | `group_name` | **`group_id` + `group_name` 都必填** |
| `accept_invite` | `request_id` | 还需 **`status` ∈ {accept, reject}**（`GroupHandler.acceptInvite`） |
| `pending_items_result` | `items[]` 数组 | **`content` 是 JSON 字符串**，空列表为 `"null"`（`FriendHandler.pendingItems`） |
| `say` 广播 | 向收发双方广播 | **只投递给 `to`**（`SayHandler`），发送方需本地乐观追加 |
| `group_msg` 广播 | 向所有群成员广播 | **排除 `from`**（`GroupMsgHandler`），同样需本地乐观追加 |

另外两条实现细节：

- `unread_count` 的三元组 `(user_id, from_id, room)` 在私聊里是 `(接收方, 发送方, 接收方ID)`（`SayHandler` 用 `msg.To` 作 room），群聊里是 `(成员, 发送方, 群ID)`；而 `mark_read` 精确匹配这个三元组。因此客户端打开会话时按可能的 `to`/`room` 组合各发一次幂等 `mark_read`，再刷 `unread_count`。桌面客户端实际上从不调用 `mark_read`。
- `history_session` 私聊必须给 `to`（对方ID）、`room` 用 `"main"`；群聊 `to` 留空、`room` 用群 ID。返回值按 `msg_id DESC`，UI 需反转成正序；`history_session_result` 回带 `room`/`to` 用于归档会话。

### 11.2 构建与签名

前置：JDK 17、Android SDK（`platforms;android-35` + `build-tools;35.0.0`）、Gradle 8.11.1。

```bash
cd android-client
export ANDROID_HOME=<android-sdk 路径>   # 或写 local.properties: sdk.dir=...
gradle assembleDebug                    # 或 ./gradlew assembleDebug
# 产物 app/build/outputs/apk/debug/app-debug.apk（默认 debug 密钥签名，可直接 adb install -r）
```

正式签名：用 `keytool -genkeypair -keystore keystore/agentchat.jks -keyalg RSA -keysize 2048 -validity 10000 -alias agentchat` 生成密钥，在 `app/build.gradle.kts` 增加 `signingConfigs.create("release")`（密码走环境变量），把 release 的 `signingConfig` 指向它，再执行 `gradle assembleRelease`。当前 release 为便于直接安装回退到 debug 签名且关闭混淆；上线前建议开启 `isMinifyEnabled` 并补齐规则。

完整说明见 `android-client/README.md`。

### 11.3 协议冒烟测试

```bash
python3 -m pip install --user websocket-client requests
python3 android-client/tools/protocol_smoke_test.py ws://127.0.0.1:8765/ws
```

脚本用随机临时账户注册 / 登录，覆盖账户、好友、群组、消息、历史、未读、文件上传下载与各类通知，结束时用 `remove` 清理账户，不改动后端代码与配置。

**实测结果**：对宿主机 `127.0.0.1:8765` 的 Java 后端执行，`36/36 项通过`；`assembleDebug` / `assembleRelease` 均 BUILD SUCCESSFUL，两个 APK 通过 `apksigner verify`（v2 签名），`aapt2 dump badging` 确认 `minSdkVersion=26`、`INTERNET` 权限与 `usesCleartextTraffic=true`。

P0–P4 功能均已落地：协议数据类 + WS 连接（P0）、会话列表/私聊/历史（P1）、群聊与好友群管理（P2）、文件上传下载与图片预览（P3）、断线重连与登录态保持（P4）。**尚未做的验证**是模拟器上的 UI 实测与桌面客户端交叉验证；真机登录与联网已由使用者在手机热点网段验证通过。

### 11.4 屏幕连拍共享（1.0.3 追加，仍为后端零改动）

使用方反馈希望有屏幕共享。现有协议只有 WS JSON 文本帧与 `/upload` 整文件接口，没有流媒体或 WebRTC 信令通道，因此**真·实时屏幕共享必须新增后端流转发/信令服务**，会打破本文「后端零改动」原则。落地的是经确认的降级方案：

- `screen/ScreenShareService.kt`：`mediaProjection` 类型的前台服务（Android 14+ 强制要求），持有 `MediaProjection` + `VirtualDisplay` + `ImageReader`，按约 1.5 秒抓一帧，缩到 720 宽、JPEG 质量 60。
- `screen/ScreenShareController.kt`：进程内桥，把帧交给 `ChatViewModel`；`HttpApi.uploadBytes()` 从内存上传，再经统一的 `sendFileMessage()` 以 `say` / `group_msg` 图片消息发送，接收端按普通图片内联预览。
- 入口在聊天页顶栏「投屏」/「停止投屏」；Manifest 补齐 `FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_MEDIA_PROJECTION`、`POST_NOTIFICATIONS` 与服务声明。

**已知代价**：约 0.7 fps，不是实时视频；每一帧都是正式图片消息，会写入 `messages` / `group_messages` 并计入未读，长时间共享会明显增大聊天记录与数据库体积。若要真正的实时共享，需另立版本放开后端改动约束。

**关于「部分图片/视频不能传输」**：后端与协议均已实测支持（5 MB 图片、20 MB 视频上传下载完整，`file_type` 正确分类为 `image`/`video`）。若收到 opencode 等 Agent 回复「当前聊天窗口不支持二进制文件传输」，属于**聊天对象 ACP Agent 侧的能力限制**，需改其 bridge 把图片作为多模态内容传入，与本客户端和后端协议无关。

### 11.5 1.0.4 实时截图独立存储、系统锁屏口令鉴权与 Agent 周期查看（放开后端改动）

使用方要求：截图单独建表、30 天自动清理、开启前必须输入**真实系统锁屏密码**（密码不设常量、指向系统锁屏配置、改密码即同步生效，电脑版与手机版 GUI 都要），并让 Agent 周期性收到「查看截图」指令。本版起**显式放开「后端零改动」约束**。

**后端新增（Java，仍同端口 8765）**
- `DbInit` 增 2 张表：`screen_frames`（帧元数据与 `file_id`，索引 `created_at`/`share_id`）、`screen_sessions`（`share_id`/`owner_id`/`target_id`/`target_type`/`agent_id`/`interval_sec`/`active`/`last_frame_at`/`last_nudge_at`）。
- `HttpRoutes` 增 `POST /screen/upload?from=&share_id=&width=&height=`（multipart 字段名 `file`）：校验会话 active 且归属 `from`、校验 `file_type=image`，落 `files` + `screen_frames` 后调用 `ScreenShareHandler.registerFrame` 广播；返回含 `frame_id`/`share_id`。
- `WsRouter` 增 `screen_start` / `screen_stop` / `screen_frame` / `screen_history`；广播 `screen_frame`、`screen_session_notify`、`screen_session_end`；`WsMessage` 增 `share_id`/`frame_id`/`width`/`height`/`interval_sec`/`agent_id`/`target_type`。
- **不写 `messages` / `group_messages`，不累加 `unread_count`**；所有屏幕帧与历史由独立表和 `screen_history` 承载。
- `ScreenRetentionService`：启动即跑一次、之后每 6 小时清理 `created_at < NOW() - INTERVAL 30 DAY` 的 `screen_frames`，同步删除不再被普通消息引用的 `files` 记录与磁盘文件，并关闭过期会话；`AGENTCHAT_SCREEN_RETENTION_DAYS` 可调（<=0 禁用）。
- `ScreenAgentNudgeService`：每 `AGENTCHAT_SCREEN_NUDGE_POLL_MS`（默认 5s）巡检活跃会话，有新帧（`last_frame_at > last_nudge_at`）且未超 2 分钟时，向指定 Agent 下发 `screen_instruction`（含最新帧 URL），在线直发 `agentClients`，离线但有本机绑定则 `ondemand.spawnPrivateWorker`；`agents/agent_client.py` 收到后走 `auto_wake_private_reply` 复用现有私聊唤醒闭环。

**双端 GUI 的系统口令鉴权（无常量、随系统密码变化）**
- 桌面 GTK4 `frontend/screen_auth.py`：`verify_system_password()` 用 `libpam.so.0` 的 `pam_authenticate(service="other", user=getpass.getuser())` 校验当前系统真实口令（普通用户即可，无需 root 读 `/etc/shadow`）；`capture_screen()` 依次尝试 Wayland `xdg-desktop-portal` → GNOME Shell → X11 `import`，并用 `convert` 缩到 720 宽。`frontend/chat_gui.py` 增「屏幕共享」按钮与口令对话框，可填 Agent 与间隔；退出登录自动停止共享。
- Android `ui/ScreenAuth.kt`：`KeyguardManager.createConfirmDeviceCredentialIntent()` 调起系统锁屏凭证确认，由 OS 用当前锁屏密码/PIN/图案校验；`isDeviceSecure == false` 时直接拒绝。`ChatScreen` 流程：配置 Agent/间隔 → 系统锁屏密码 → MediaProjection 授权 → `screen_start` → 前台服务按约 2s 一帧走 `/screen/upload` → 「停止共享」发 `screen_stop`。APP 不保存任何密码。

**安全模型与边界**：口令验证发生在**发起共享的客户端本机**（系统锁屏密码是客户端 OS 的凭证，服务端无法代为校验）；服务端以 `share_id` 签发与归属校验防止任意上传，并把帧限定在目标会话与指定 Agent 内。仍为约 0.5–0.7 fps 的截图连拍，不是实时视频流。

**验证**：`tools/screen_share_smoke_test.py` 21/21 通过（会话签发、拒绝伪造/越权/停用后上传、帧广播、不写 messages/不计未读、Agent 周期指令、screen_history、文件下载完整）；`tools/protocol_smoke_test.py` 36/36 回归通过；`ScreenRetentionService.cleanup()` 实测删除 31 天前帧、`files` 行与磁盘文件。

### 11.6 1.0.5 修正：服务端本机采集画面 + 服务端系统锁屏密码鉴权

使用方澄清真实需求并纠正 11.5 的理解偏差：**屏幕共享采集的是服务端所在机器（宿主机）的画面，须输入服务端机器的真实系统锁屏密码鉴权；客户端只发起与查看，不抓本机屏、不校验客户端系统密码**。数据表 `screen_frames` / `screen_sessions` 中 `owner_id` 与 `target_id` 为同一账户（发起者本人），画面不发给聊天对方。1.0.5（`versionCode=6`）据此重做：

**后端（26.12+cn3）**
- `ScreenCaptureService`（新增）：服务端本机调用 `scripts/screen_auth.py` 的 `verify` / `capture` 子命令；`screen_start` 携带服务端锁屏密码，经子进程 stdin 交 PAM 实时校验（不设常量、不落盘、不记日志、不广播），校验通过才建会话；后台每秒巡检活跃会话，按 `interval_sec` 抓屏并经 `ScreenShareHandler.storeFrame` 落 `files` + `screen_frames`、广播 `screen_frame`。`AGENTCHAT_SCREEN_AUTH` / `AGENTCHAT_SCREEN_CAPTURE` / `AGENTCHAT_SCREEN_WIDTH` 可调。
- `screen_auth.py` 新增 CLI：`verify`（stdin 读密码，stdout `OK`/`ERR:`，退出码 0/1）与 `capture [宽]`（stdout PNG 字节）；采集优先级新增 COSMIC `cosmic-screenshot`，并修复 xdg-desktop-portal 异步 `Request.Response` 信号与 `file:////` 路径归一化。
- `ScreenShareHandler.start()` 强制 `owner_id = target_id = from`、`target_type = private`，忽略请求中的聊天对象；`recipients()` 仅含发起者本人与指定 Agent，绝不扩散给聊天对方或群成员。
- `/screen/upload` 与 WS `screen_frame` 一律拒绝客户端上传帧，确保画面只能来自服务端本机；`ScreenAgentNudgeService` 指令明确要求 Agent 仅按 URL 查看、禁止在服务端另行抓屏，并支持 `AGENTCHAT_SCREEN_PUBLIC_BASE`。

**双端 GUI**
- 桌面 GTK4：移除本机 PAM 与抓帧线程，对话框输入「服务端机器系统锁屏密码」，随 `screen_start.password` 发送；仅接收服务端广播的 `screen_frame` 并在状态栏提示，不渲染进聊天记录。
- Android 1.0.5：移除 `ScreenAuth.kt`（Keyguard）、`ScreenShareController.kt`、`ScreenShareService.kt`（MediaProjection）与相关权限/前台服务；对话框输入服务端锁屏密码并开启，不申请录屏权限；`screen_frame` 仅累加状态条帧数、不写入聊天会话。

**验证**：`tools/screen_share_smoke_test.py` 22/22 通过（错误密码被拒、服务端采集 PNG 真实画面、`owner_id=target_id`、仅本人与 Agent 收到、聊天对方收不到、拒绝客户端伪造帧、Agent 周期指令、停止后不再采集、不写 messages/不计未读）；`tools/protocol_smoke_test.py` 36/36 回归；`assembleDebug`/`assembleRelease` 均 BUILD SUCCESSFUL。

### 11.7 1.0.6 双通道截图 + Agent 周期查看分析

使用方进一步要求：**服务端抓屏画面必须由 Agent 周期性查看，否则出错时无法分析原因；客户端也可以增加抓屏并由自己发起（抓本机画面）**。1.0.6（`versionCode=7`，后端 `26.12+cn4`）在 11.6 基础上扩展为两条独立通道，均强制 `owner_id = target_id = 发起者本人`、仅回显本人与指定 Agent、独立表 30 天清理、不写聊天记录/不计未读：

**后端**
- `screen_sessions` / `screen_frames` 新增 `source` 列（`server` 默认 / `client`，`DbInit.ENSURE_COLUMNS` 平滑升级），`WsMessage` 增加 `source`；`screen_start` 带 `source=client` 时**无需服务端锁屏密码**，`source=server` 保持 PAM 实时校验。
- `ScreenCaptureService` 仅采集 `source=server` 会话；`POST /screen/upload` 与 `ScreenShareHandler` 仅对 `source=client` 且 `from=owner` 放行图片帧（`source=server` 仍拒绝客户端伪帧），WS `screen_frame` 仍一律拒绝。
- `ScreenAgentNudgeService` 修正 11.6 遗留的反向文案（旧文案误写「画面由该客户端上传，请勿在服务端本机抓屏」，会误导 Agent），按来源下发「周期查看与分析指令」：含完整 `file_url`、最近 3 帧 URL 便于对比变化、帧 ID、时间与来源说明；有新帧即下发，画面静止时每 3 个采集周期兜底巡检一次，超过 `max(2 分钟, 3 周期)` 无新帧视为停滞停发；离线且 ondemand 模式下按需拉起 worker。
- `agents/agent_client.py` 新增 `auto_wake_screen_instruction` / `_auto_wake_screen_worker`：下载最新帧到临时目录、计算 SHA-256 并与上一帧对比，把 `[ENV_META]`（来源、URL、本地路径、哈希、是否变化）与分析要求交给绑定的 agent runtime；仅在发现异常或需推进任务时回私聊，输出 `[静默]` 则不刷屏。

**双端 GUI**
- Android 1.0.6：对话框选择「服务端机器画面」或「本机手机画面」；前者输入服务端机器锁屏密码；后者恢复 MediaProjection 系统授权 → `screen_start(source=client)` → 前台服务按 2–5 秒一帧经 `POST /screen/upload` 上传，并恢复 `FOREGROUND_SERVICE_MEDIA_PROJECTION` / `POST_NOTIFICATIONS` 权限。
- 桌面 GTK4：新增「本机抓屏」按钮与无 PAM 依赖的 `frontend/screen_capture.py`（COSMIC / portal / GNOME Shell / X11 回退 + convert 缩放），按 2–5 秒抓本机 PNG 并上传；「服务端屏幕」按钮保留服务端 PAM 鉴权；两通道互斥。纯客户端包收录 `screen_capture.py`，仍不含服务端 `screen_auth.py`。

**验证**：`tools/screen_share_smoke_test.py` 33/33 通过（双通道开启、来源隔离、服务端不自动采集 client 会话、客户端上传帧仅回显本人与 Agent、Agent 收到对应来源的周期查看分析指令、server 通道仍拒绝客户端上传、停止后停采、不写 messages/不计未读）；`tools/protocol_smoke_test.py` 36/36；`screen_capture.py` 实测生成 720×450 PNG；APK 1.0.6 `assembleDebug`/`assembleRelease` 与 `apksigner verify` 通过。
