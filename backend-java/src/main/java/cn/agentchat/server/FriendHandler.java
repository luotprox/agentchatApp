package cn.agentchat.server;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.logging.Logger;

/** 对应 Go 好友体系 6 个 handler（main.go:1255-1251 / 1368-1451 / 1708-1749 / 1800-1946 / 1950-2016）。 */
public final class FriendHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.friend");

    private final Sql sql;
    private final ServerState state = ServerState.get();

    public FriendHandler(Sql sql) {
        this.sql = sql;
    }

    private static WsMessage result(String type) {
        return new WsMessage(type);
    }

    private static void fail(WsEndpoint conn, WsMessage r, String text) {
        r.msg = text;
        conn.send(r);
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }

    private static void notify(String accountId, WsMessage msg) {
        WsEndpoint target = ServerState.get().clients.get(accountId);
        if (target != null) {
            target.send(msg);
        }
    }

    /** handleAddFriend */
    public void addFriend(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("add_friend_result");
        String from = nn(msg.from);
        String to = nn(msg.targetId);
        if (from.isEmpty() || to.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        if (from.equals(to)) {
            fail(conn, r, "不能添加自己为好友");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM accounts WHERE id = ?", to) == 0) {
                fail(conn, r, "目标用户不存在");
                return;
            }
            if (sql.count("SELECT COUNT(*) FROM friends WHERE user_id = ? AND friend_id = ?", from, to) > 0) {
                fail(conn, r, "已经是好友");
                return;
            }
            if (sql.count("SELECT COUNT(*) FROM friend_requests WHERE from_id = ? AND to_id = ? AND status = 'pending'", from, to) > 0) {
                fail(conn, r, "好友申请已发送，等待对方确认");
                return;
            }
        } catch (SQLException e) {
            fail(conn, r, "数据库查询失败");
            return;
        }
        long newRequestId;
        try {
            newRequestId = sql.insertAndGetId("INSERT INTO friend_requests (from_id, to_id, status) VALUES (?, ?, 'pending')", from, to);
        } catch (SQLException e) {
            fail(conn, r, "发送申请失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "好友申请已发送";
        conn.send(r);
        LOG.info("好友申请: " + from + " -> " + to);

        sql.execQuiet("INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1) "
                        + "ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP",
                to, from, to);
        WsMessage n = new WsMessage("friend_request_notify");
        n.from = from;
        n.to = to;
        n.msg = "用户 " + from + " 发送好友申请";
        n.time = Json.nowStr();
        n.requestId = (int) newRequestId;
        notify(to, n);
    }

    /** handleAcceptFriend */
    public void acceptFriend(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("accept_friend_result");
        if (msg.requestId == 0) {
            fail(conn, r, "申请ID缺失");
            return;
        }
        String[] req;
        try {
            req = sql.one("SELECT from_id, to_id, status FROM friend_requests WHERE request_id = ?",
                    rs -> new String[]{rs.getString(1), rs.getString(2), rs.getString(3)}, msg.requestId);
        } catch (SQLException e) {
            req = null;
        }
        if (req == null) {
            fail(conn, r, "申请不存在");
            return;
        }
        String reqFrom = req[0], reqTo = req[1], reqStatus = req[2];
        if (!reqTo.equals(nn(msg.from))) {
            fail(conn, r, "无权处理此申请");
            return;
        }
        if (!"pending".equals(reqStatus)) {
            fail(conn, r, "申请已处理");
            return;
        }
        try {
            sql.exec("UPDATE friend_requests SET status = 'accepted' WHERE request_id = ?", msg.requestId);
            sql.exec("INSERT IGNORE INTO friends (user_id, friend_id, status) VALUES (?, ?, 'accepted')", reqFrom, reqTo);
            sql.exec("INSERT IGNORE INTO friends (user_id, friend_id, status) VALUES (?, ?, 'accepted')", reqTo, reqFrom);
        } catch (SQLException e) {
            fail(conn, r, "建立好友关系失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "已接受好友申请";
        r.targetId = reqFrom;
        conn.send(r);
        LOG.info("接受好友: " + reqTo + " <- " + reqFrom);
        sql.execQuiet("DELETE FROM friend_requests WHERE request_id = ?", msg.requestId);
        sql.execQuiet("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
                reqTo, reqFrom, reqTo);
        WsMessage n = new WsMessage("friend_accepted_notify");
        n.from = nn(msg.from);
        n.to = reqFrom;
        n.msg = "用户 " + nn(msg.from) + " 接受了你的好友申请";
        n.time = Json.nowStr();
        notify(reqFrom, n);
    }

    /** handleRejectFriend */
    public void rejectFriend(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("reject_friend_result");
        if (msg.requestId == 0) {
            fail(conn, r, "申请ID缺失");
            return;
        }
        String[] req;
        try {
            req = sql.one("SELECT from_id, to_id, status FROM friend_requests WHERE request_id = ?",
                    rs -> new String[]{rs.getString(1), rs.getString(2), rs.getString(3)}, msg.requestId);
        } catch (SQLException e) {
            req = null;
        }
        if (req == null) {
            fail(conn, r, "申请不存在");
            return;
        }
        String reqFrom = req[0], reqTo = req[1], reqStatus = req[2];
        if (!reqTo.equals(nn(msg.from))) {
            fail(conn, r, "无权处理此申请");
            return;
        }
        if (!"pending".equals(reqStatus)) {
            fail(conn, r, "申请已处理");
            return;
        }
        try {
            sql.exec("DELETE FROM friend_requests WHERE request_id = ?", msg.requestId);
        } catch (SQLException e) {
            fail(conn, r, "拒绝失败: " + e.getMessage());
            return;
        }
        sql.execQuiet("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
                nn(msg.from), reqFrom, nn(msg.from));
        r.success = true;
        r.msg = "已拒绝好友申请";
        conn.send(r);
        LOG.info("拒绝好友申请: " + reqTo + " <- " + reqFrom + " (requestID=" + msg.requestId + ")");
        WsMessage n = new WsMessage("friend_rejected_notify");
        n.from = nn(msg.from);
        n.to = reqFrom;
        n.msg = "用户 " + nn(msg.from) + " 拒绝了你的好友申请";
        n.time = Json.nowStr();
        notify(reqFrom, n);
    }

    /** handleDeleteFriend */
    public void deleteFriend(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("delete_friend_result");
        String user = nn(msg.from);
        String friend = nn(msg.to);
        if (user.isEmpty() || friend.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        try {
            sql.exec("DELETE FROM friends WHERE (user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?)",
                    user, friend, friend, user);
        } catch (SQLException e) {
            fail(conn, r, "删除好友失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "已删除好友";
        r.targetId = friend;
        conn.send(r);
        LOG.info("删除好友: " + user + " <-> " + friend);
        WsMessage n = new WsMessage("friend_deleted_notify");
        n.from = user;
        n.to = friend;
        n.msg = "用户 " + user + " 删除了你的好友关系";
        n.time = Json.nowStr();
        notify(friend, n);
    }

    /** handleFriendList：双向关系去重保序。 */
    public void friendList(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("friend_list_result");
        String user = nn(msg.from);
        if (user.isEmpty()) {
            fail(conn, r, "用户ID缺失");
            return;
        }
        List<String> friends = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        try {
            sql.query("SELECT user_id, friend_id FROM friends WHERE status = 'accepted' AND (user_id = ? OR friend_id = ?)",
                    rs -> {
                        String uid = rs.getString(1), fid = rs.getString(2);
                        seen.add(uid.equals(user) ? fid : uid);
                        return null;
                    }, user, user);
            friends.addAll(seen);
        } catch (SQLException e) {
            fail(conn, r, "查询好友列表失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.friends = friends;
        r.id = user;
        r.msg = friends.isEmpty() ? "暂无好友" : "共有 " + friends.size() + " 位好友";
        conn.send(r);
        LOG.info("好友列表查询: " + user + " -> " + friends.size() + " 位好友");
    }

    /** handlePendingItems：items 序列化成 JSON 字符串放进 Content；nil slice 对应 "null"。 */
    public void pendingItems(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("pending_items_result");
        String user = nn(msg.from);
        if (user.isEmpty()) {
            fail(conn, r, "用户ID缺失");
            return;
        }
        List<Map<String, Object>> items = new ArrayList<>();
        try {
            sql.query("SELECT request_id, from_id, created_at, status FROM friend_requests WHERE to_id = ? AND status = 'pending'",
                    rs -> {
                        String fid = rs.getString(2);
                        Map<String, Object> item = new LinkedHashMap<>();
                        item.put("item_type", "friend");
                        item.put("id", rs.getInt(1));
                        item.put("from_id", fid);
                        item.put("to_id", user);
                        item.put("msg", "用户 " + fid + " 发送好友申请");
                        item.put("time", GoTime.rfc3339Nano(rs.getTimestamp(3)));
                        item.put("status", rs.getString(4));
                        items.add(item);
                        return null;
                    }, user);
        } catch (SQLException ignored) {
            // Go 版 err != nil 时跳过该部分
        }
        try {
            sql.query("SELECT invite_id, from_id, group_id, created_at, status FROM group_invitations WHERE to_id = ? AND status = 'pending'",
                    rs -> {
                        String fid = rs.getString(2), gid = rs.getString(3);
                        String gname = "";
                        try {
                            String v = sql.scalar("SELECT group_name FROM groups WHERE group_id = ?", gid);
                            if (v != null) {
                                gname = v;
                            }
                        } catch (SQLException ignored) {
                            // Go 版忽略 Scan 错误，gname 保持 ""
                        }
                        Map<String, Object> item = new LinkedHashMap<>();
                        item.put("item_type", "group_invite");
                        item.put("id", rs.getInt(1));
                        item.put("from_id", fid);
                        item.put("to_id", user);
                        Json.putIfPresent(item, "group_id", gid);
                        Json.putIfPresent(item, "group_name", gname);
                        item.put("msg", "用户 " + fid + " 邀请你加入群聊 " + gid);
                        item.put("time", GoTime.rfc3339Nano(rs.getTimestamp(4)));
                        item.put("status", rs.getString(5));
                        items.add(item);
                        return null;
                    }, user);
        } catch (SQLException ignored) {
            // Go 版 err != nil 时跳过该部分
        }
        r.success = true;
        r.msg = "共有 " + items.size() + " 条待处理项";
        r.content = items.isEmpty() ? "null" : Json.write(items);
        conn.send(r);
        LOG.info("待处理项查询: " + user + " -> " + items.size() + " 项");
    }
}
