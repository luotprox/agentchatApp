# AgentChat Android 客户端

后端零改动，按 `docs/Android客户端APK设计说明.md` 第 4 节协议对接的手机端纯聊天客户端。
Kotlin + Jetpack Compose + OkHttp，最低 Android 8.0（minSdk 26）。

## 版本

- **1.0.6**（对应后端 `26.12+cn4`）：双通道实时截图 + Agent 周期查看分析：
  - 「服务端屏幕」（`source=server`）：输入**服务端所在机器**的系统锁屏密码，由服务端 PAM 实时校验并采集服务端本机画面；
  - 「本机抓屏」（`source=client`）：由客户端自己发起，MediaProjection 系统授权后按 2–5 秒一帧经 `POST /screen/upload` 上传本机画面，无需服务端密码；
  - 两条通道均 `owner_id = target_id = 发起者本人`，仅回显本人与指定 Agent，不发给聊天对方，独立表 30 天清理、不写聊天记录/不计未读；
  - Agent 按帧周期收到 `screen_instruction`，下载图片并对比连续帧，周期性分析画面异常原因（静默帧不刷屏）。
- **1.0.5**（对应后端 `26.12+cn3`）：修正语义为服务端本机采集画面 + 服务端系统锁屏密码 PAM 实时校验，移除客户端 Keyguard 与 MediaProjection 权限；`owner_id = target_id = 发起者本人`，拒绝客户端上传帧。
- **1.0.4**：实时屏幕共享升级为独立通道 + 系统锁屏口令鉴权（**本版起后端新增 2 张表与 4 类协议，不再是后端零改动**）：
  - 开启前必须通过**系统锁屏凭证**（Android `KeyguardManager.createConfirmDeviceCredentialIntent` / 桌面端 PAM `libpam`），口令不写成常量、不落盘，随系统锁屏密码修改而同步变化；
  - 截图写入独立 `screen_frames` 表（会话状态 `screen_sessions`），走 `POST /screen/upload` + `screen_frame` 广播，**不再污染 `messages`/`group_messages`、不计未读**；
  - 后台每 6 小时自动清理 **30 天以上** 的截图（含 `files` 记录与磁盘文件），可用 `AGENTCHAT_SCREEN_RETENTION_DAYS` 调整；
  - 开启时可选「周期查看截图的 Agent」与间隔（默认 20s），服务端按 `last_frame_at` 向该 Agent 下发 `screen_instruction` 查看最新帧。
- **1.0.3**：新增低帧率屏幕连拍共享（`screen/ScreenShareService.kt` 前台服务 + MediaProjection，约 0.7 fps，帧经现有 `/upload` 以图片消息发到当前会话），后端零改动；`HttpApi` 增加内存字节上传，文件消息发送逻辑抽成统一入口。
- **1.0.2**：默认服务器地址随宿主机换网更新为 `192.168.108.126:8765`（手机热点网段）。
- **1.0.1**：修复登录/注册页缺少 `SnackbarHost` 导致后端结果与连接错误不显示（表现为「点按钮没反应」）；登录页现在直接显示连接失败原因、最后一次请求结果和连接中转圈状态，并复用已有连接避免重复点击重置。
- 1.0.0：首个可安装版本。

## 功能

- 服务器地址输入（不写端口自动补 `:8765`）、注册 / 登录、登录态本地保存、指数退避断线重连（1s→30s）并自动重登
- 会话列表（私聊 / 群聊混合、最近消息、未读角标、在线状态）、下拉由顶栏刷新按钮触发
- 私聊 / 群聊收发、`history_session` 历史、打开会话 `mark_read` 清零未读、群聊 `@提及` 与成员查看
- 好友搜索 / 加好友 / 好友申请处理 / 删好友；建群 / 入群 / 邀请 / 处理群邀请 / 成员踢出 / 退群 / 解散
- 文件、图片上传（`POST /upload`）、图片预览（Coil）、文件下载到 app 私有目录并交给系统应用打开
- 在线列表、Agent 守护列表与 `agent_status` 只读展示
- 双通道实时截图（1.0.6）：聊天页顶栏「屏幕共享」→ 选择画面来源、Agent 与周期：
  - 「服务端机器画面」：输入**服务端所在机器的系统锁屏密码**（服务端 PAM 实时校验，不保存常量），由服务端本机定时抓屏并广播 `screen_frame`；
  - 「本机手机画面」：Android MediaProjection 系统授权 → 前台服务按 2–5 秒一帧抓屏、缩到 720 宽 JPEG，经 `POST /screen/upload` 写入独立 `screen_frames` 表并广播 `screen_frame`（不入聊天记录、不计未读，30 天后自动清理）。
  - 两通道均仅回显本人与指定 Agent；Agent 周期收到 `screen_instruction` 查看并分析画面。Android 14+ 要求的 `mediaProjection` 前台服务类型与权限已声明。

> **安全边界**：`source=server` 属高危操作，须由人类输入**服务端机器的真实系统锁屏密码**（服务端 Linux PAM 实时校验，不设常量、不落盘）；`source=client` 须经 Android 系统录屏授权，由本人发起。两通道均强制 `owner_id = target_id = 发起者本人`，仅本人与指定 Agent 可见、不发给聊天对方；截图独立存表并 30 天自动清理，服务端只接受由 `screen_start` 签发、且归属发起者的 `share_id`。
>
> **不是实时视频流**：约 0.5–0.7 fps 的截图连拍；真·实时视频需要后端新增流媒体/WebRTC 信令通道。
>
> **关于「不能传图片/视频」**：后端与 Android 端均已验证支持（实测 5 MB 图片、20 MB 视频上传下载完整，协议冒烟 36/36 含文件消息）。若收到 opencode 等 Agent 回复「当前聊天窗口不支持二进制文件传输」，那是**聊天对象（ACP Agent 侧）的能力限制**，需改其 bridge 把图片作为多模态内容传入，不属于本客户端或后端协议问题。

## 目录

```
app/src/main/java/cn/agentchat/android/
├── protocol/   WsMessage.kt（构造 + Envelope 宽松解析 + Req 常量）、ChatMsg.kt（含 PendingItem/ConvKey）
├── net/        ChatSocket.kt（OkHttp WS + 重连）、HttpApi.kt（/upload、/file/{id}）
├── store/      Prefs.kt（DataStore）
├── viewmodel/  ChatViewModel.kt（type 分发、状态、全部业务动作）
└── ui/         Login / ConversationList / Chat / Friends / Groups / Settings
tools/protocol_smoke_test.py   直连后端做协议冒烟测试（不修改后端）
```

## 构建

前置：JDK 17、Android SDK（platform 35 + build-tools 35.0.0）、Gradle 8.11.1。

```bash
export ANDROID_HOME=/path/to/android-sdk   # 或写 local.properties: sdk.dir=...
cd android-client
./gradlew assembleDebug       # 或 gradle assembleDebug
./gradlew assembleRelease
# 产物：app/build/outputs/apk/debug/app-debug.apk（约 11 MB）
#       app/build/outputs/apk/release/app-release.apk（约 7.3 MB）
```

两个 APK 均已通过 `apksigner verify`（v2 签名），可直接 `adb install -r` 安装。
`minSdk 26 / targetSdk 35`，Manifest 已声明 `INTERNET` 与 `usesCleartextTraffic=true`。

> 受限环境提示：若宿主机的安全沙箱禁止 `futimes`（设置文件时间戳），AGP 的
> `packageDebugResources` 会因 `FileUtils.copyFile` 请求 `COPY_ATTRIBUTES` 报
> “不允许的操作”。此时可在本机 Gradle 缓存里把 `com.android.tools:common` 的
> `FileUtils.copyFile(Path,Path)` 改为只用 `REPLACE_EXISTING`（不影响产物内容），
> 或改用不受限的构建机。本仓库源码与构建脚本不依赖该补丁。

### 正式签名

在 `app/build.gradle.kts` 里把 release 的 `signingConfig` 从 debug 换成自定义配置：

```kotlin
signingConfigs {
    create("release") {
        storeFile = file("../keystore/agentchat.jks")
        storePassword = System.getenv("KEYSTORE_PASSWORD")
        keyAlias = System.getenv("KEY_ALIAS")
        keyPassword = System.getenv("KEY_PASSWORD")
    }
}
```

生成密钥：`keytool -genkeypair -v -keystore keystore/agentchat.jks -keyalg RSA -keysize 2048 -validity 10000 -alias agentchat`
然后 `gradle assembleRelease`，产物 `app/build/outputs/apk/release/app-release.apk`。
发布前建议开启 `isMinifyEnabled` 并补齐 ProGuard 规则（当前 release 关闭混淆，回退 debug 签名以便直接安装）。

## 连接与联调

- 后端监听 `0.0.0.0:8765`，手机与宿主机需可互访。登录页默认预填 `192.168.108.126:8765`（`res/values/strings.xml` 的 `default_server`，即构建时宿主机热点网段 IP）。**宿主机换网后 IP 会变**：用 `hostname -I` 查新地址，在登录页直接改或改这里的资源后重新构建。企业级 Wi-Fi 常开客户端隔离（同 Wi-Fi 但互不可达），此时改用手机热点让宿主机连接。
- **同一账户不能重复登录**：后端 `AccountHandler` 对同角色重复登录返回「该账户已在线」。做桌面端/手机端交叉验证时请用两个不同账户分别登录，再互发消息。
- Android 9+ 默认禁止明文 HTTP/WS，已通过 `res/xml/network_security_config.xml` + `usesCleartextTraffic` 放开。
- 协议冒烟测试（先启动后端）：

```bash
python3 -m pip install --user websocket-client requests
python3 tools/protocol_smoke_test.py ws://127.0.0.1:8765/ws
```

- 交叉验证：用桌面 GTK4 客户端或 VM 纯客户端连同一后端、同一账户，两端消息一致即对接正确。

## 重要协议勘误（对照 `backend-java` 源码核实）

设计文档第 4 节有若干与源码不一致之处，实现已按源码处理：

| 项 | 文档写法 | 实际（源码） |
| --- | --- | --- |
| `add_friend` | `to` | `target_id`（FriendHandler.addFriend） |
| `delete_friend` | `target_id` | `to`（FriendHandler.deleteFriend） |
| `kick_group_member` | `target_id` | `to`（GroupHandler.kickGroupMember） |
| `passwd` | `from` 作账户ID | `id`（AccountHandler.passwd） |
| `create_group` | 仅 `group_name` | 必须 `group_id` + `group_name` |
| `accept_invite` | 仅 `request_id` | 还需 `status` = `accept` / `reject` |
| `pending_items_result` | `items[]` 数组 | `content` 里的 **JSON 字符串**（空为 `"null"`） |
| `say` / `group_msg` | 向收发双方广播 | 只投递给接收方 / 除发送者外的成员，发送方需本地乐观追加 |
| `unread_count` 三元组 | — | 私聊 `(收方, 发方, 收方)`，群聊 `(成员, 发方, 群ID)`；故 `mark_read` 需按可能的 `to`/`room` 组合各发一次 |
