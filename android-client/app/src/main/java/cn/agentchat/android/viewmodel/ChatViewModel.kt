package cn.agentchat.android.viewmodel

import android.app.Application
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import cn.agentchat.android.AgentChatApp
import cn.agentchat.android.net.ChatSocket
import cn.agentchat.android.screen.ScreenShareController
import cn.agentchat.android.screen.ScreenShareService
import cn.agentchat.android.net.ConnState
import cn.agentchat.android.net.UploadInfo
import cn.agentchat.android.protocol.ChatMsg
import cn.agentchat.android.protocol.ConvKey
import cn.agentchat.android.protocol.Envelope
import cn.agentchat.android.protocol.PendingItem
import cn.agentchat.android.protocol.Req
import cn.agentchat.android.protocol.ws
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class UiState(
    val conn: ConnState = ConnState.DISCONNECTED,
    val connError: String = "",
    val lastResult: String = "",
    val loggedIn: Boolean = false,
    val server: String = "",
    val myId: String = "",
    val friends: List<String> = emptyList(),
    val groups: List<String> = emptyList(),
    val online: List<String> = emptyList(),
    val agents: List<String> = emptyList(),
    val pending: List<PendingItem> = emptyList(),
    val unreadTotal: Int = 0,
    val unread: Map<String, Int> = emptyMap(),
    val messages: Map<String, List<ChatMsg>> = emptyMap(),
    val currentKey: String = "",
    val searchResults: List<String> = emptyList(),
    val groupMembers: List<String> = emptyList(),
    val groupName: String = "",
    val groupOwner: String = "",
    val agentStatus: Map<String, String> = emptyMap(),
    val toast: String = "",
    val uploading: Boolean = false,
    val screenSharing: Boolean = false,
    val shareId: String = "",
    val screenSource: String = "server",
    val screenAgentId: String = "",
    val screenInterval: Int = 20,
    val screenFrameCount: Int = 0,
)

/** 集中处理服务端 type 分发与 UI 状态。后端零改动，全部按 WsRouter.dispatch 的协议对接。 */
class ChatViewModel(app: Application) : AndroidViewModel(app) {
    private val prefs = (app as AgentChatApp).prefs
    private val http = (app as AgentChatApp).httpApi

    private val _ui = MutableStateFlow(UiState())
    val ui = _ui.asStateFlow()

    private var pendingRegister: Pair<String, String>? = null
    private var loginRetry = 0
    private val timeFmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault())

    private val socket = ChatSocket(
        onText = { text -> Envelope.parse(text)?.let { dispatch(it) } },
        onState = { st -> _ui.update { it.copy(conn = st, connError = if (st == ConnState.CONNECTED) "" else it.connError) } },
        onOpened = ::onSocketOpened,
        onError = { err -> _ui.update { it.copy(connError = err) } },
    )

    init {
        viewModelScope.launch {
            val c = prefs.snapshot()
            passwordCache = c.password
            _ui.update { it.copy(server = c.server, myId = c.accountId) }
            if (c.loggedIn && c.accountId.isNotEmpty() && c.server.isNotEmpty()) {
                socket.connect(c.server)
            }
        }
    }

    // ---------------- 连接与登录 ----------------

    private fun onSocketOpened() {
        val st = _ui.value
        val reg = pendingRegister
        when {
            reg != null -> send(ws(Req.REGISTER, "id" to reg.first, "password" to reg.second))
            st.myId.isNotEmpty() -> send(ws(Req.LOGIN, "id" to st.myId, "password" to currentPassword()))
        }
    }

    private var passwordCache: String = ""

    private fun currentPassword(): String = passwordCache

    fun login(server: String, id: String, password: String) {
        passwordCache = password
        pendingRegister = null
        loginRetry = 0
        val host = ChatSocket.normalizeHost(server)
        _ui.update { it.copy(server = host, myId = id, connError = "", lastResult = "正在登录…") }
        viewModelScope.launch { prefs.save(host, id, password, true) }
        // 已有可用连接时直接发请求，避免重复点击把连接重置掉。
        if (socket.isConnected && socket.host == host) {
            send(ws(Req.LOGIN, "id" to id, "password" to password))
        } else {
            socket.connect(host)
        }
    }

    fun register(server: String, id: String, password: String) {
        passwordCache = password
        pendingRegister = id to password
        val host = ChatSocket.normalizeHost(server)
        _ui.update { it.copy(server = host, myId = id, lastResult = "正在注册…") }
        viewModelScope.launch { prefs.save(host, id, password, false) }
        if (socket.isConnected && socket.host == host) {
            send(ws(Req.REGISTER, "id" to id, "password" to password))
        } else {
            socket.connect(host)
        }
    }

    fun logout() {
        stopScreenShare()
        socket.stop()
        pendingRegister = null
        passwordCache = ""
        viewModelScope.launch { prefs.setLoggedIn(false) }
        _ui.update {
            it.copy(
                loggedIn = false, conn = ConnState.DISCONNECTED, messages = emptyMap(),
                unread = emptyMap(), unreadTotal = 0, currentKey = "", pending = emptyList(),
            )
        }
    }

    fun reconnect() {
        val s = _ui.value.server
        if (s.isNotEmpty()) socket.connect(s)
    }

    fun changeServer(server: String) {
        val host = ChatSocket.normalizeHost(server)
        _ui.update { it.copy(server = host) }
        viewModelScope.launch {
            val c = prefs.snapshot()
            prefs.save(host, c.accountId, c.password, c.loggedIn)
        }
        if (_ui.value.loggedIn) socket.connect(host)
    }

    fun changePassword(oldPw: String, newPw: String) {
        // 后端 AccountHandler.passwd 按 msg.id 取账户
        send(ws(Req.PASSWD, "id" to _ui.value.myId, "old_password" to oldPw, "new_password" to newPw))
    }

    /** 修改密码成功后同步本地登录态，保证断线重连能自动重登。 */
    fun syncPassword(newPw: String) {
        passwordCache = newPw
        viewModelScope.launch {
            val c = prefs.snapshot()
            prefs.save(c.server, c.accountId, newPw, c.loggedIn)
        }
    }

    private fun send(json: String) {
        if (!socket.send(json)) toast("连接已断开，正在重连…")
    }

    // ---------------- 初始化 / 刷新 ----------------

    fun refreshAll() {
        val me = _ui.value.myId
        if (me.isEmpty()) return
        send(ws(Req.FRIEND_LIST, "from" to me))
        send(ws(Req.GROUP_LIST, "from" to me))
        send(ws(Req.PENDING_ITEMS, "from" to me))
        send(ws(Req.UNREAD_COUNT, "from" to me))
        send(ws(Req.ONLINE_LIST))
        send(ws(Req.AGENT_LIST))
        if (_ui.value.currentKey.isNotEmpty()) openConversation(_ui.value.currentKey)
    }

    fun requestGroupMembers(groupId: String) {
        send(ws(Req.GROUP_MEMBERS, "from" to _ui.value.myId, "group_id" to groupId))
    }

    // ---------------- 会话与消息 ----------------

    fun openConversation(key: String) {
        val me = _ui.value.myId
        val group = ConvKey.isGroup(key)
        val peer = ConvKey.peer(key)
        _ui.update { it.copy(currentKey = key, unread = it.unread + (key to 0), groupName = "", groupMembers = emptyList()) }
        send(
            ws(
                Req.HISTORY_SESSION,
                "from" to me,
                "to" to if (group) "" else peer,
                "room" to if (group) peer else "main",
                "limit" to 100,
            )
        )
        if (group) requestGroupMembers(peer)
        markRead(key)
    }

    fun closeConversation() {
        _ui.update { it.copy(currentKey = "") }
    }

    /** 后端 unread_count 的三元组是 (user_id, from_id, room)，各 handler 写入的 room 不完全一致，
     *  这里对可能的组合都发一次幂等 UPDATE，确保打开会话后未读清零。 */
    private fun markRead(key: String) {
        val st = _ui.value
        val me = st.myId
        val group = ConvKey.isGroup(key)
        val peer = ConvKey.peer(key)
        val targets = LinkedHashSet<String>()
        if (group) {
            (st.messages[key] ?: emptyList()).mapTo(targets) { it.from }
            targets.add(peer)
        } else {
            targets.add(peer)
        }
        val rooms = if (group) listOf(peer) else listOf(peer, me, "main")
        var sent = 0
        for (t in targets.take(12)) {
            for (r in rooms) {
                if (t.isEmpty() || r.isEmpty() || sent >= 36) continue
                send(ws(Req.MARK_READ, "from" to me, "to" to t, "room" to r))
                sent++
            }
        }
        send(ws(Req.UNREAD_COUNT, "from" to me))
    }

    fun sendText(key: String, text: String) {
        val content = text.trim()
        if (content.isEmpty()) return
        val st = _ui.value
        val group = ConvKey.isGroup(key)
        val peer = ConvKey.peer(key)
        if (group) {
            val mentions = Regex("@([^\\s@，,。]+)").findAll(content).map { it.groupValues[1] }.toList()
            send(
                ws(
                    Req.GROUP_MSG,
                    "from" to st.myId,
                    "to" to peer,
                    "group_id" to peer,
                    "room" to peer,
                    "content" to content,
                    "msg_type" to "text",
                    "mentions" to mentions,
                )
            )
        } else {
            send(ws(Req.SAY, "from" to st.myId, "to" to peer, "room" to "main", "content" to content, "msg_type" to "text"))
        }
        // 后端只投递给接收方（SayHandler/GroupMsgHandler 排除发送者），本地乐观追加自己的消息。
        appendMessage(
            key,
            ChatMsg(
                from = st.myId, to = peer, content = content, time = timeFmt.format(Date()),
                room = if (group) peer else "main", groupId = if (group) peer else "",
            ),
        )
    }

    fun sendFile(key: String, uri: Uri) {
        val st = _ui.value
        val name = queryFileName(uri)
        val mime = getApplication<Application>().contentResolver.getType(uri).orEmpty()
        viewModelScope.launch {
            _ui.update { it.copy(uploading = true) }
            val result = http.upload(st.server, st.myId, uri, name, mime)
            result.fold(
                onSuccess = { info -> sendFileMessage(st, key, info) },
                onFailure = { toast("上传失败：${it.message}") },
            )
            _ui.update { it.copy(uploading = false) }
        }
    }

    /** 文件消息统一发送口：普通附件与屏幕连拍帧共用。 */
    private fun sendFileMessage(
        st: UiState, key: String, info: UploadInfo, content: String = "[文件] ${info.fileName}",
    ) {
        val group = ConvKey.isGroup(key)
        val peer = ConvKey.peer(key)
        val fields = arrayOf(
            "from" to st.myId,
            "to" to peer,
            "room" to if (group) peer else "main",
            "content" to content,
            "msg_type" to info.fileType,
            "file_id" to info.fileId,
            "file_name" to info.fileName,
            "file_size" to info.fileSize,
            "file_type" to info.fileType,
            "file_url" to info.fileUrl,
        )
        if (group) send(ws(Req.GROUP_MSG, *fields, "group_id" to peer)) else send(ws(Req.SAY, *fields))
        appendMessage(
            key,
            ChatMsg(
                from = st.myId, to = peer, content = content, time = timeFmt.format(Date()),
                room = if (group) peer else "main", msgType = info.fileType,
                fileId = info.fileId, fileName = info.fileName, fileSize = info.fileSize,
                fileUrl = info.fileUrl, fileType = info.fileType,
                groupId = if (group) peer else "",
            ),
        )
    }

    // ---------------- 双通道实时截图（server=服务端本机 / client=客户端本机，独立 screen_frames 表） ----------------

    private var pendingCapture: Pair<Int, Intent?>? = null
    private var pendingCaptureIntervalMs = 2000L

    /** 通道 A：输入服务端所在机器的系统锁屏密码，由服务端本机 PAM 校验并采集服务端画面。 */
    fun startScreenShare(agentId: String, intervalSec: Int, password: String) {
        val st = _ui.value
        if (!st.loggedIn || st.myId.isEmpty()) {
            toast("请先登录")
            return
        }
        if (password.isEmpty()) {
            toast("请输入服务端机器的系统锁屏密码")
            return
        }
        pendingCapture = null
        // owner_id = target_id = 本人，画面来自服务端机器，不采集手机屏幕
        _ui.update { it.copy(screenAgentId = agentId, screenInterval = intervalSec, screenFrameCount = 0) }
        send(
            ws(
                Req.SCREEN_START,
                "from" to st.myId,
                "to" to st.myId,
                "target_id" to st.myId,
                "target_type" to "private",
                "source" to "server",
                "agent_id" to agentId,
                "interval_sec" to intervalSec,
                "password" to password,
            ),
        )
    }

    /** 通道 B：已获得 Android MediaProjection 授权，客户端自己发起本机画面抓屏（无需服务端密码）。 */
    fun onLocalCaptureGranted(resultCode: Int, data: Intent?, agentId: String, intervalSec: Int) {
        val st = _ui.value
        if (data == null || resultCode == 0) {
            toast("未获得系统录屏授权，已取消本机抓屏")
            return
        }
        if (!st.loggedIn || st.myId.isEmpty()) {
            toast("请先登录")
            return
        }
        pendingCapture = resultCode to data
        pendingCaptureIntervalMs = intervalSec.coerceIn(2, 5) * 1000L
        _ui.update { it.copy(screenAgentId = agentId, screenInterval = intervalSec, screenFrameCount = 0) }
        send(
            ws(
                Req.SCREEN_START,
                "from" to st.myId,
                "to" to st.myId,
                "target_id" to st.myId,
                "target_type" to "private",
                "source" to "client",
                "agent_id" to agentId,
                "interval_sec" to intervalSec,
            ),
        )
    }

    /** 收到 screen_start_result.success 且 source=client 后，启动前台本机抓帧服务。 */
    private fun startCaptureService(shareId: String) {
        val pending = pendingCapture ?: return
        pendingCapture = null
        val (resultCode, data) = pending
        val app = getApplication<Application>()
        ScreenShareController.onFrame = { bytes, w, h ->
            viewModelScope.launch {
                val st = _ui.value
                http.uploadScreenFrame(st.server, st.myId, shareId, bytes, w, h)
                    .onFailure { toast("本机截图上传失败：${it.message ?: "网络错误"}") }
            }
        }
        ScreenShareController.onStopped = {
            _ui.update { it.copy(screenSharing = false, shareId = "") }
        }
        val intent = Intent(app, ScreenShareService::class.java).apply {
            action = ScreenShareController.ACTION_START
            putExtra(ScreenShareController.EXTRA_RESULT_CODE, resultCode)
            putExtra(ScreenShareController.EXTRA_RESULT_DATA, data)
            putExtra(ScreenShareController.EXTRA_INTERVAL_MS, pendingCaptureIntervalMs)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) app.startForegroundService(intent)
        else app.startService(intent)
    }

    fun stopScreenShare() {
        val st = _ui.value
        if (st.shareId.isNotEmpty()) {
            send(ws(Req.SCREEN_STOP, "from" to st.myId, "share_id" to st.shareId))
        }
        pendingCapture = null
        val app = getApplication<Application>()
        runCatching {
            app.startService(Intent(app, ScreenShareService::class.java).apply {
                action = ScreenShareController.ACTION_STOP
            })
        }
        ScreenShareController.sharing = false
        _ui.update { it.copy(screenSharing = false, shareId = "") }
    }

    fun downloadAndOpen(m: ChatMsg) {
        viewModelScope.launch {
            val result = http.download(_ui.value.server, m)
            result.fold(
                onSuccess = { file ->
                    val mime = when (m.fileType) {
                        "image" -> "image/*"
                        "video" -> "video/*"
                        else -> "*/*"
                    }
                    http.openFile(file, mime)
                    toast("已下载：${file.absolutePath}")
                },
                onFailure = { toast("下载失败：${it.message}") },
            )
        }
    }

    private fun appendMessage(key: String, m: ChatMsg) {
        _ui.update { st ->
            val list = (st.messages[key] ?: emptyList()) + m
            val inc = if (key == st.currentKey) 0 else 1
            st.copy(
                messages = st.messages + (key to list),
                unread = if (inc == 1) st.unread + (key to (st.unread[key] ?: 0) + 1) else st.unread,
                unreadTotal = st.unreadTotal + inc,
            )
        }
    }

    // ---------------- 好友 / 群组操作 ----------------

    fun searchUser(keyword: String) {
        send(ws(Req.SEARCH_USER, "from" to _ui.value.myId, "keyword" to keyword))
    }

    fun clearSearch() = _ui.update { it.copy(searchResults = emptyList()) }

    fun addFriend(target: String) {
        // FriendHandler.addFriend 读 target_id
        send(ws(Req.ADD_FRIEND, "from" to _ui.value.myId, "target_id" to target))
    }

    fun deleteFriend(target: String) {
        // FriendHandler.deleteFriend 读 to
        send(ws(Req.DELETE_FRIEND, "from" to _ui.value.myId, "to" to target))
    }

    fun acceptFriend(requestId: Int) = send(ws(Req.ACCEPT_FRIEND, "from" to _ui.value.myId, "request_id" to requestId))

    fun rejectFriend(requestId: Int) = send(ws(Req.REJECT_FRIEND, "from" to _ui.value.myId, "request_id" to requestId))

    fun createGroup(groupId: String, groupName: String) {
        send(ws(Req.CREATE_GROUP, "from" to _ui.value.myId, "group_id" to groupId, "group_name" to groupName))
    }

    fun joinGroup(groupId: String) = send(ws(Req.JOIN_GROUP, "from" to _ui.value.myId, "group_id" to groupId))

    fun leaveGroup(groupId: String) = send(ws(Req.LEAVE_GROUP, "from" to _ui.value.myId, "group_id" to groupId))

    fun removeGroup(groupId: String) = send(ws(Req.REMOVE_GROUP, "from" to _ui.value.myId, "group_id" to groupId))

    fun groupInvite(to: String, groupId: String) {
        send(ws(Req.GROUP_INVITE, "from" to _ui.value.myId, "to" to to, "group_id" to groupId))
    }

    /** status 必须是 "accept" 或 "reject"（GroupHandler.acceptInvite）。 */
    fun acceptInvite(requestId: Int, status: String) {
        send(ws(Req.ACCEPT_INVITE, "from" to _ui.value.myId, "request_id" to requestId, "status" to status))
    }

    fun kickMember(groupId: String, member: String) {
        // GroupHandler.kickGroupMember 读 to
        send(ws(Req.KICK_GROUP_MEMBER, "from" to _ui.value.myId, "group_id" to groupId, "to" to member))
    }

    fun checkGroup(keyword: String) = send(ws(Req.CHECK_GROUP, "from" to _ui.value.myId, "group_id" to keyword))

    // ---------------- 服务端消息分发 ----------------

    private fun dispatch(e: Envelope) {
        when (e.type) {
            "login_result" -> {
                if (e.success) {
                    loginRetry = 0
                    _ui.update { it.copy(loggedIn = true, lastResult = "") }
                    viewModelScope.launch { prefs.setLoggedIn(true) }
                    refreshAll()
                } else {
                    val err = e.msg.ifEmpty { "登录失败" }
                    _ui.update { it.copy(loggedIn = false, lastResult = err) }
                    toast(err)
                    // 后端可能仍持有刚断开的僵尸连接，短暂延时后重试一次。
                    if (e.msg.contains("已在线") && loginRetry++ < 2) {
                        viewModelScope.launch {
                            delay(1600)
                            send(ws(Req.LOGIN, "id" to _ui.value.myId, "password" to passwordCache))
                        }
                    }
                }
            }

            "register_result" -> {
                _ui.update { it.copy(lastResult = e.msg) }
                toast(e.msg)
                if (e.success) {
                    pendingRegister = null
                    send(ws(Req.LOGIN, "id" to _ui.value.myId, "password" to passwordCache))
                }
            }

            "friend_list_result" -> if (e.success) _ui.update { it.copy(friends = e.friends) } else toast(e.msg)
            "group_list_result" -> if (e.success) _ui.update { it.copy(groups = e.users) } else toast(e.msg)
            "agent_list_result" -> _ui.update { it.copy(agents = e.users) }
            "online_list" -> _ui.update { it.copy(online = e.users) }
            "unread_count_result" -> _ui.update { it.copy(unreadTotal = e.unreadCount) }
            "search_result" -> _ui.update { it.copy(searchResults = e.users) }.also { toast(e.msg) }

            "pending_items_result" -> {
                val items = parsePendingItems(e.content)
                _ui.update { it.copy(pending = items) }
            }

            "group_members_result" -> if (e.success) {
                _ui.update { it.copy(groupMembers = e.users, groupName = e.groupName, groupOwner = e.targetId) }
            } else toast(e.msg)

            "history_session_result" -> {
                if (e.success) {
                    val key = if (e.room.isNotEmpty() && e.room != "main") ConvKey.group(e.room)
                    else ConvKey.private(e.to)
                    // 后端按 msg_id DESC 返回，UI 按时间正序展示
                    _ui.update { it.copy(messages = it.messages + (key to e.messages.asReversed())) }
                } else toast(e.msg)
            }

            "msg" -> {
                val st = _ui.value
                val peer = if (e.from == st.myId) e.to else e.from
                if (peer.isNotEmpty()) appendMessage(ConvKey.private(peer), ChatMsg.from(e.raw))
            }

            "group_msg" -> {
                val gid = e.groupId.ifEmpty { e.room.ifEmpty { e.to } }
                if (gid.isNotEmpty()) appendMessage(ConvKey.group(gid), ChatMsg.from(e.raw))
            }

            "agent_status" -> {
                val key = e.groupId.ifEmpty { e.from }
                if (key.isNotEmpty()) _ui.update { it.copy(agentStatus = it.agentStatus + (key to e.status)) }
            }

            "screen_start_result" -> {
                if (e.success && e.shareId.isNotEmpty()) {
                    val src = if (e.source == "client") "client" else "server"
                    _ui.update {
                        it.copy(
                            screenSharing = true, shareId = e.shareId,
                            screenSource = src, screenFrameCount = 0,
                        )
                    }
                    if (src == "client") {
                        startCaptureService(e.shareId)
                        toast("本机画面抓屏已开启：仅回显本人与指定 Agent，30 天后自动清理")
                    } else {
                        toast("服务端屏幕共享已开启：帧存独立表，30 天后自动清理")
                    }
                } else {
                    pendingCapture = null
                    toast(e.msg.ifEmpty { "开启屏幕共享失败" })
                }
            }

            "screen_stop_result" -> {
                _ui.update { it.copy(screenSharing = false, shareId = "") }
            }

            "screen_session_notify", "screen_session_end" -> toast(e.msg.ifEmpty { e.content })

            "screen_frame" -> {
                // 帧只存独立 screen_frames 表，不写入任何聊天会话、不计未读；
                // 仅在共享状态条累加帧数，避免把本人画面误表现为发给聊天对方。
                _ui.update { it.copy(screenFrameCount = it.screenFrameCount + 1) }
            }

            "error" -> {
                _ui.update { it.copy(lastResult = e.msg) }
                toast(e.msg)
            }

            "pending_requests", "pending_invites", "friend_request_notify", "friend_accepted_notify",
            "friend_rejected_notify", "friend_deleted_notify", "group_invite_notify",
            "group_invite_accepted_notify", "group_invite_rejected_notify",
            "group_member_kicked_notify" -> {
                toast(e.msg)
                refreshQuiet()
            }

            "kicked_from_group_notify", "group_dissolved_notify" -> {
                toast(e.msg)
                _ui.update { it.copy(groups = it.groups - e.groupId) }
                refreshQuiet()
            }

            "add_friend_result", "accept_friend_result", "reject_friend_result", "delete_friend_result",
            "create_group_result", "join_group_result", "leave_group_result", "remove_group_result",
            "group_invite_result", "accept_invite_result", "kick_group_member_result",
            "check_group_result", "passwd_result", "remove_result" -> {
                toast(e.msg)
                if (e.success) refreshQuiet()
            }

            "mark_read_result", "history" -> Unit
        }
    }

    private fun refreshQuiet() {
        val me = _ui.value.myId
        send(ws(Req.FRIEND_LIST, "from" to me))
        send(ws(Req.GROUP_LIST, "from" to me))
        send(ws(Req.PENDING_ITEMS, "from" to me))
        send(ws(Req.UNREAD_COUNT, "from" to me))
    }

    private fun parsePendingItems(content: String): List<PendingItem> = try {
        when {
            content.isEmpty() || content == "null" -> emptyList()
            else -> {
                val arr = JSONArray(content)
                (0 until arr.length()).mapNotNull { i -> arr.optJSONObject(i)?.let { PendingItem.from(it) } }
            }
        }
    } catch (ex: Exception) {
        emptyList()
    }

    private fun queryFileName(uri: Uri): String {
        val resolver = getApplication<Application>().contentResolver
        resolver.query(uri, null, null, null, null)?.use { c ->
            val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0 && c.moveToFirst()) return c.getString(idx) ?: "file"
        }
        return uri.lastPathSegment?.substringAfterLast('/') ?: "file"
    }

    fun toast(text: String) {
        if (text.isNotEmpty()) _ui.update { it.copy(toast = text) }
    }

    fun consumeToast() = _ui.update { it.copy(toast = "") }

    fun connError(): String = socket.lastError

    override fun onCleared() {
        stopScreenShare()
        socket.stop()
        super.onCleared()
    }
}
