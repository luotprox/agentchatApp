package cn.agentchat.android.protocol

import org.json.JSONObject

/**
 * 对应后端 ChatMsg.java：from/to/content/time/room 恒输出，其余字段 omitempty。
 * [localId] 是客户端本地字段（自己发出的乐观消息去重用），不参与协议序列化。
 */
data class ChatMsg(
    val from: String = "",
    val to: String = "",
    val content: String = "",
    val time: String = "",
    val room: String = "",
    val msgType: String = "text",
    val fileId: String = "",
    val fileName: String = "",
    val fileSize: Long = 0L,
    val fileUrl: String = "",
    val fileType: String = "",
    val groupId: String = "",
    val mentions: List<String> = emptyList(),
    val localId: Long = System.nanoTime(),
) {
    val isFile: Boolean
        get() = fileUrl.isNotEmpty() || fileId.isNotEmpty() ||
                msgType in setOf("image", "video", "file")

    val displayName: String
        get() = fileName.ifEmpty { content.removePrefix("[文件]").trim().ifEmpty { "文件" } }

    companion object {
        fun from(o: JSONObject): ChatMsg = ChatMsg(
            from = o.str("from"),
            to = o.str("to"),
            content = o.str("content"),
            time = o.str("time"),
            room = o.str("room"),
            msgType = o.str("msg_type").ifEmpty { "text" },
            fileId = o.str("file_id"),
            fileName = o.str("file_name"),
            fileSize = o.optLong("file_size", 0L),
            fileUrl = o.str("file_url"),
            fileType = o.str("file_type"),
            groupId = o.str("group_id"),
            mentions = o.strList("mentions"),
        )
    }
}

/**
 * pending_items_result 的 content 是一段 **JSON 字符串**（不是 items[] 数组字段），
 * 由 FriendHandler.pendingItems 写入；空列表时是字面量 "null"。
 */
data class PendingItem(
    val itemType: String = "",
    val id: Int = 0,
    val fromId: String = "",
    val toId: String = "",
    val msg: String = "",
    val time: String = "",
    val status: String = "",
    val groupId: String = "",
    val groupName: String = "",
) {
    companion object {
        fun from(o: JSONObject): PendingItem = PendingItem(
            itemType = o.str("item_type"),
            id = o.optInt("id", 0),
            fromId = o.str("from_id"),
            toId = o.str("to_id"),
            msg = o.str("msg"),
            time = o.str("time"),
            status = o.str("status"),
            groupId = o.str("group_id"),
            groupName = o.str("group_name"),
        )
    }
}

/** 会话键：私聊 "p:<对方ID>"，群聊 "g:<群ID>"。 */
object ConvKey {
    fun private(peer: String) = "p:$peer"
    fun group(groupId: String) = "g:$groupId"
    fun isGroup(key: String) = key.startsWith("g:")
    fun peer(key: String) = key.removePrefix("g:").removePrefix("p:")
}
