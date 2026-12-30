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
