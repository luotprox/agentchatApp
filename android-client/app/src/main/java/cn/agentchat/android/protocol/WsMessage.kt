package cn.agentchat.android.protocol

import org.json.JSONArray
import org.json.JSONObject

/**
 * 与 backend-java/.../WsMessage.java 的 snake_case JSON 字段一一对应。
 *
 * 服务端输出使用 Go 的 omitempty 语义：false / 0 / "" / 空数组会被省略。
 * 因此解析一律用带默认值的 opt*（见 [Envelope]），发送时按同样规则裁剪。
 */
class WsMessage(type: String) {
    private val fields = LinkedHashMap<String, Any?>()

    init {
        fields["type"] = type
    }

    fun put(key: String, value: Any?): WsMessage = apply { fields[key] = value }

    fun toJson(): String {
        val o = JSONObject()
        for ((k, v) in fields) {
            when {
                v == null -> Unit
                k == "type" -> o.put(k, v.toString())
                v is Boolean -> if (v) o.put(k, true)
                v is Int -> if (v != 0) o.put(k, v)
                v is Long -> if (v != 0L) o.put(k, v)
                v is String -> if (v.isNotEmpty()) o.put(k, v)
                v is Collection<*> -> if (v.isNotEmpty()) o.put(k, JSONArray(v))
                v is JSONObject -> o.put(k, v)
                else -> o.put(k, v)
            }
        }
        return o.toString()
    }
}

/** 便捷构造：ws("say", "from" to me, "to" to peer, ...)。 */
fun ws(type: String, vararg fields: Pair<String, Any?>): String {
    val m = WsMessage(type)
    fields.forEach { m.put(it.first, it.second) }
    return m.toJson()
}

/**
 * 服务端响应的宽松包装。任何字段都可能因 omitempty 缺失，全部走默认值。
 */
class Envelope(val raw: JSONObject) {
    val type: String get() = raw.str("type")
    val id: String get() = raw.str("id")
    val password: String get() = raw.str("password")
    val from: String get() = raw.str("from")
    val to: String get() = raw.str("to")
    val content: String get() = raw.str("content")
    val time: String get() = raw.str("time")
    val room: String get() = raw.str("room")
    val success: Boolean get() = raw.optBoolean("success", false)
    val msg: String get() = raw.str("msg")
    val users: List<String> get() = raw.strList("users")
    val friends: List<String> get() = raw.strList("friends")
    val mentions: List<String> get() = raw.strList("mentions")
    val requests: List<Int> get() = raw.intList("requests")
    val fromUsers: List<String> get() = raw.strList("from_users")
    val groupIds: List<String> get() = raw.strList("group_ids")
    val messages: List<ChatMsg>
        get() {
            val arr = raw.optJSONArray("messages") ?: return emptyList()
            return (0 until arr.length()).mapNotNull { i ->
                arr.optJSONObject(i)?.let { ChatMsg.from(it) }
            }
        }
    val limit: Int get() = raw.optInt("limit", 0)
    val targetId: String get() = raw.str("target_id")
    val groupId: String get() = raw.str("group_id")
    val groupName: String get() = raw.str("group_name")
    val keyword: String get() = raw.str("keyword")
    val requestId: Int get() = raw.optInt("request_id", 0)
    val status: String get() = raw.str("status")
    val unreadCount: Int get() = raw.optInt("unread_count", 0)
    val msgType: String get() = raw.str("msg_type")
    val role: String get() = raw.str("role")
    val fileId: String get() = raw.str("file_id")
    val fileName: String get() = raw.str("file_name")
    val fileSize: Long get() = raw.optLong("file_size", 0L)
    val fileUrl: String get() = raw.str("file_url")
    val fileType: String get() = raw.str("file_type")
    val shareId: String get() = raw.str("share_id")
    val frameId: Int get() = raw.optInt("frame_id", 0)
    val width: Int get() = raw.optInt("width", 0)
    val height: Int get() = raw.optInt("height", 0)
    val intervalSec: Int get() = raw.optInt("interval_sec", 0)
    val agentId: String get() = raw.str("agent_id")
    val targetType: String get() = raw.str("target_type")
    val source: String get() = raw.str("source")

    companion object {
        fun parse(text: String): Envelope? = try {
            Envelope(JSONObject(text.trim()))
        } catch (e: Exception) {
            null
        }
    }
}

fun JSONObject.str(key: String): String = optString(key, "").let { if (it == "null") "" else it }

fun JSONObject.strList(key: String): List<String> {
    val arr = optJSONArray(key) ?: return emptyList()
    return (0 until arr.length()).mapNotNull { i ->
        val s = arr.optString(i, "")
        s.takeIf { it.isNotEmpty() && it != "null" }
    }
}

fun JSONObject.intList(key: String): List<Int> {
    val arr = optJSONArray(key) ?: return emptyList()
    return (0 until arr.length()).map { arr.optInt(it, 0) }
}

/** 客户端 -> 服务端的所有 type 常量（后端 WsRouter.dispatch 的 switch 分支）。 */
object Req {
    const val REGISTER = "register"
    const val LOGIN = "login"
    const val PASSWD = "passwd"
    const val REMOVE = "remove"
    const val SEARCH_USER = "search_user"
    const val FRIEND_LIST = "friend_list"
    const val PENDING_ITEMS = "pending_items"
    const val ADD_FRIEND = "add_friend"
    const val ACCEPT_FRIEND = "accept_friend"
    const val REJECT_FRIEND = "reject_friend"
    const val DELETE_FRIEND = "delete_friend"
    const val GROUP_LIST = "group_list"
    const val GROUP_MEMBERS = "group_members"
    const val CREATE_GROUP = "create_group"
    const val JOIN_GROUP = "join_group"
    const val LEAVE_GROUP = "leave_group"
    const val GROUP_INVITE = "group_invite"
    const val ACCEPT_INVITE = "accept_invite"
    const val KICK_GROUP_MEMBER = "kick_group_member"
    const val REMOVE_GROUP = "remove_group"
    const val CHECK_GROUP = "check_group"
    const val SAY = "say"
    const val GROUP_MSG = "group_msg"
    const val HISTORY_SESSION = "history_session"
    const val HISTORY = "history"
    const val UNREAD_COUNT = "unread_count"
    const val MARK_READ = "mark_read"
    const val ONLINE_LIST = "online_list"
    const val AGENT_LIST = "agent_list"
    const val SCREEN_START = "screen_start"
    const val SCREEN_STOP = "screen_stop"
    const val SCREEN_FRAME = "screen_frame"
    const val SCREEN_HISTORY = "screen_history"
}
