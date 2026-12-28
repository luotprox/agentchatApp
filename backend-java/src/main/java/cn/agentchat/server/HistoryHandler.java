package cn.agentchat.server;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.logging.Logger;

/**
 * 对应 Go main.go:2773-2962 的查询链路：
 * handleUnreadCount / handleMarkRead / handleHistory / handleHistorySession。
 */
public final class HistoryHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.history");

    private static final String COLS =
            "from_agent, to_agent, content, DATE_FORMAT(timestamp, '%Y-%m-%d %H:%i:%s') AS timestamp, "
                    + "room, msg_type, file_id, file_name, file_size, file_type";

    private final Sql sql;

    public HistoryHandler(Sql sql) {
        this.sql = sql;
    }

    /** handleUnreadCount：只回 total（明细 unreadItem 在 Go 中收集但未输出，照抄）。 */
    public void unreadCount(WsEndpoint conn, WsMessage msg) {
        WsMessage resp = new WsMessage("unread_count_result");
        String userId = nn(msg.from);
        if (userId.isEmpty()) {
            resp.msg = "用户ID缺失";
            conn.send(resp);
            return;
        }
        try {
            List<Integer> counts = sql.query("SELECT count FROM unread_count WHERE user_id = ? AND count > 0",
                    rs -> rs.getInt(1), userId);
            int total = 0;
            for (int c : counts) {
                total += c;
            }
            resp.success = true;
            resp.unreadCount = total; // 0 时 omitempty 省略
            resp.msg = "共有 " + total + " 条未读消息";
        } catch (SQLException e) {
            resp.msg = "查询失败: " + e.getMessage();
        }
        conn.send(resp);
    }

    /** handleMarkRead：按 (user_id, from_id, room) 三元组清零。 */
    public void markRead(WsEndpoint conn, WsMessage msg) {
        WsMessage resp = new WsMessage("mark_read_result");
        String userId = nn(msg.from);
        if (userId.isEmpty()) {
            resp.msg = "用户ID缺失";
            conn.send(resp);
            return;
        }
        try {
            sql.exec("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
                    userId, nn(msg.to), nn(msg.room));
        } catch (SQLException e) {
            resp.msg = "标记失败: " + e.getMessage();
            conn.send(resp);
            return;
        }
        resp.success = true;
        resp.msg = "已标记为已读";
        conn.send(resp);
    }

    /** handleHistory：全局最新 limit 条（默认 100），查询失败静默返回（与 Go 一致）。 */
    public void history(WsEndpoint conn, WsMessage msg) {
        int limit = msg.limit > 0 ? msg.limit : 100;
        List<ChatMsg> msgs;
        try {
            msgs = sql.query("SELECT " + COLS + " FROM messages ORDER BY msg_id DESC LIMIT ?",
                    HistoryHandler::mapChatMsg, limit);
        } catch (SQLException e) {
            LOG.warning("查询历史失败: " + e.getMessage());
            return;
        }
        WsMessage resp = new WsMessage("history");
        resp.messages = msgs;
        conn.send(resp);
    }

    /** handleHistorySession：群聊查 group_messages，私聊双向查 messages。 */
    public void historySession(WsEndpoint conn, WsMessage msg) {
        String userId = nn(msg.from);
        String targetId = nn(msg.to);
        String room = nn(msg.room);
        int limit = msg.limit > 0 ? msg.limit : 100;

        String query;
        Object[] args;
        if (!room.isEmpty() && !"main".equals(room)) {
            // 群聊会话：群消息实际存 group_messages，to_agent 与 room 都用 group_id 填充
            query = "SELECT from_agent, group_id, content, "
                    + "DATE_FORMAT(timestamp, '%Y-%m-%d %H:%i:%s') AS timestamp, "
                    + "group_id, msg_type, file_id, file_name, file_size, file_type "
                    + "FROM group_messages WHERE group_id = ? ORDER BY msg_id DESC LIMIT ?";
            args = new Object[]{room, limit};
        } else if (!targetId.isEmpty()) {
            query = "SELECT " + COLS + " FROM messages "
                    + "WHERE (from_agent = ? AND to_agent = ?) OR (from_agent = ? AND to_agent = ?) "
                    + "ORDER BY msg_id DESC LIMIT ?";
            args = new Object[]{userId, targetId, targetId, userId, limit};
        } else {
            WsMessage resp = new WsMessage("history_session_result");
            resp.msg = "缺少会话目标";
            conn.send(resp);
            return;
        }

        List<ChatMsg> msgs;
        try {
            msgs = sql.query(query, HistoryHandler::mapChatMsg, args);
        } catch (SQLException e) {
            LOG.warning("查询会话历史失败: " + e.getMessage());
            WsMessage resp = new WsMessage("history_session_result");
            resp.msg = "查询失败: " + e.getMessage();
            conn.send(resp);
            return;
        }

        WsMessage resp = new WsMessage("history_session_result");
        resp.messages = msgs;
        resp.success = true;
        resp.msg = "共 " + msgs.size() + " 条记录";
        resp.room = room;     // 回带 room，供被@自动唤醒时异步匹配对应请求
        resp.to = targetId;
        conn.send(resp);
        LOG.info("会话历史查询: user=" + userId + " target=" + targetId + " room=" + room + " -> " + msgs.size() + " 条");
    }

    /** 对应 Go 的 sql.NullString / NullInt64 扫描与 file_url 拼接。 */
    private static ChatMsg mapChatMsg(ResultSet rs) throws SQLException {
        ChatMsg m = new ChatMsg();
        m.from = str(rs, 1);
        m.to = str(rs, 2);
        m.content = str(rs, 3);
        m.time = str(rs, 4);
        m.room = str(rs, 5);
        m.msgType = str(rs, 6);
        m.fileId = str(rs, 7);
        m.fileName = str(rs, 8);
        m.fileSize = lng(rs, 9);
        m.fileType = str(rs, 10);
        if (!m.fileId.isEmpty()) {
            m.fileUrl = "/file/" + m.fileId;
        }
        return m;
    }

    private static String str(ResultSet rs, int i) throws SQLException {
        String s = rs.getString(i);
        return rs.wasNull() ? "" : s;
    }

    private static long lng(ResultSet rs, int i) throws SQLException {
        long v = rs.getLong(i);
        return rs.wasNull() ? 0L : v;
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
