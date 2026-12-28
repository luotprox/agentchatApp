package cn.agentchat.server;

import java.sql.SQLException;
import java.sql.Timestamp;
import java.util.ArrayList;
import java.util.List;
import java.util.logging.Logger;

/** 对应 Go handleRegister/Remove/Passwd/Login/SearchUser（main.go:942-1251）。 */
public final class AccountHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.account");

    private final Sql sql;
    private final PresenceService presence;
    private final ServerState state = ServerState.get();

    public AccountHandler(Sql sql, PresenceService presence) {
        this.sql = sql;
        this.presence = presence;
    }

    public Sql sql() {
        return sql;
    }

    private static WsMessage result(String type) {
        return new WsMessage(type);
    }

    private static void fail(WsEndpoint conn, WsMessage r, String text) {
        r.msg = text;
        conn.send(r);
    }

    private static void ok(WsEndpoint conn, WsMessage r) {
        r.success = true;
        conn.send(r);
    }

    /** handleRegister：密码存 password_hash 列、明文比对，照抄 Go，不改成哈希。 */
    public void register(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("register_result");
        if (msg.id == null || msg.id.isEmpty()) {
            fail(conn, r, "账户ID不能为空");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM accounts WHERE id = ?", msg.id) > 0) {
                fail(conn, r, "账户ID已存在，请使用其他ID");
                return;
            }
            Timestamp now = new Timestamp(System.currentTimeMillis());
            sql.exec("INSERT INTO accounts (id, password_hash, created_at, last_login) VALUES (?, ?, ?, ?)",
                    msg.id, msg.password == null ? "" : msg.password, now, now);
        } catch (SQLException e) {
            fail(conn, r, "写入数据库失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.id = msg.id;
        r.msg = "账户注册成功";
        conn.send(r);
        LOG.info("新账户注册: " + msg.id);
    }

    /** handleRemove：同时清理真人与 agent 连接，避免已删除账户仍被当作可 @ 目标。 */
    public void remove(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("remove_result");
        String stored;
        try {
            stored = sql.scalar("SELECT password_hash FROM accounts WHERE id = ?", nn(msg.id));
        } catch (SQLException e) {
            stored = null;
        }
        if (stored == null) {
            fail(conn, r, "账户不存在");
            return;
        }
        if (!stored.isEmpty() && !stored.equals(nn(msg.password))) {
            fail(conn, r, "密码错误，无法删除账户");
            return;
        }
        try {
            sql.exec("DELETE FROM accounts WHERE id = ?", msg.id);
        } catch (SQLException e) {
            fail(conn, r, "删除账户失败: " + e.getMessage());
            return;
        }
        WsEndpoint c = state.clients.remove(msg.id);
        if (c != null) {
            c.close();
        }
        WsEndpoint ac = state.agentClients.remove(msg.id);
        if (ac != null) {
            ac.close();
        }
        r.success = true;
        r.id = msg.id;
        r.msg = "账户删除成功";
        conn.send(r);
        LOG.info("账户删除: " + msg.id);
        presence.broadcastOnlineList();
    }

    /** handlePasswd */
    public void passwd(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("passwd_result");
        String stored;
        try {
            stored = sql.scalar("SELECT password_hash FROM accounts WHERE id = ?", nn(msg.id));
        } catch (SQLException e) {
            stored = null;
        }
        if (stored == null) {
            fail(conn, r, "账户不存在");
            return;
        }
        if (!stored.isEmpty() && !stored.equals(nn(msg.oldPassword))) {
            fail(conn, r, "旧密码错误");
            return;
        }
        try {
            sql.exec("UPDATE accounts SET password_hash = ? WHERE id = ?", nn(msg.newPassword), msg.id);
        } catch (SQLException e) {
            fail(conn, r, "修改密码失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.id = msg.id;
        r.msg = "密码修改成功";
        conn.send(r);
        LOG.info("密码修改: " + msg.id);
    }

    /**
     * handleLogin：返回 {id, role}；失败返回 null（对应 Go 的 ("","")）。
     * 含 agent 僵尸连接顶替、真人重复登录拒绝、pending_requests / pending_invites 推送。
     */
    public String[] login(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("login_result");
        String stored;
        try {
            stored = sql.scalar("SELECT password_hash FROM accounts WHERE id = ?", nn(msg.id));
        } catch (SQLException e) {
            stored = null;
        }
        if (stored == null || (!stored.isEmpty() && !stored.equals(nn(msg.password)))) {
            fail(conn, r, "账户不存在或密码错误");
            return null;
        }
        String role = "agent".equals(msg.role) ? "agent" : "";
        sql.execQuiet("UPDATE accounts SET last_login = ? WHERE id = ?",
                new Timestamp(System.currentTimeMillis()), msg.id);

        // 同一角色不能重复登录；真人与 agent 守护可并存。
        boolean alreadyOnline;
        WsEndpoint staleAgent = null;
        if ("agent".equals(role)) {
            staleAgent = state.agentClients.get(msg.id);
            alreadyOnline = staleAgent != null;
        } else {
            alreadyOnline = state.clients.containsKey(msg.id);
        }
        if (alreadyOnline) {
            if ("agent".equals(role) && staleAgent != null) {
                LOG.info("agent " + msg.id + " 重新登录：顶替旧的连接（可能为僵尸连接）");
                state.agentClients.remove(msg.id, staleAgent);
                staleAgent.close();
            } else {
                fail(conn, r, "该账户已在线");
                return null;
            }
        }
        if ("agent".equals(role)) {
            state.agentClients.put(msg.id, conn);
        } else {
            state.clients.put(msg.id, conn);
        }
        r.success = true;
        r.id = msg.id;
        r.msg = "登录成功";
        conn.send(r);
        LOG.info("账户登录: " + msg.id + " (role=" + role + ")");
        if (!"agent".equals(role)) {
            presence.broadcastOnlineList();
        }
        sendPendingRequests(conn, msg.id);
        sendPendingInvites(conn, msg.id);
        return new String[]{msg.id, role};
    }

    private void sendPendingRequests(WsEndpoint conn, String id) {
        try {
            List<Integer> reqIds = new ArrayList<>();
            List<String> fromIds = new ArrayList<>();
            sql.query("SELECT request_id, from_id FROM friend_requests WHERE to_id = ? AND status = 'pending'",
                    rs -> {
                        reqIds.add(rs.getInt(1));
                        fromIds.add(rs.getString(2));
                        return null;
                    }, id);
            if (!reqIds.isEmpty()) {
                WsMessage m = new WsMessage("pending_requests");
                m.from = id;
                m.requests = reqIds;
                m.fromUsers = fromIds;
                m.msg = "你有 " + reqIds.size() + " 条待处理好友申请";
                m.time = Json.nowStr();
                conn.send(m);
            }
        } catch (SQLException ignored) {
            // Go 版 err != nil 时静默跳过
        }
    }

    private void sendPendingInvites(WsEndpoint conn, String id) {
        try {
            List<Integer> inviteIds = new ArrayList<>();
            List<String> fromIds = new ArrayList<>();
            List<String> groupIds = new ArrayList<>();
            sql.query("SELECT invite_id, from_id, group_id FROM group_invitations WHERE to_id = ? AND status = 'pending'",
                    rs -> {
                        inviteIds.add(rs.getInt(1));
                        fromIds.add(rs.getString(2));
                        groupIds.add(rs.getString(3));
                        return null;
                    }, id);
            if (!inviteIds.isEmpty()) {
                WsMessage m = new WsMessage("pending_invites");
                m.from = id;
                m.requests = inviteIds;
                m.fromUsers = fromIds;
                m.groupIds = groupIds;
                m.msg = "你有 " + inviteIds.size() + " 条待处理群组邀请";
                m.time = Json.nowStr();
                conn.send(m);
            }
        } catch (SQLException ignored) {
            // Go 版 err != nil 时静默跳过
        }
    }

    /** handleSearchUser */
    public void searchUser(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("search_result");
        if (msg.keyword == null || msg.keyword.isEmpty()) {
            fail(conn, r, "搜索关键词不能为空");
            return;
        }
        List<String> users;
        try {
            users = sql.strings("SELECT id FROM accounts WHERE id LIKE ? AND id != ? LIMIT 20",
                    "%" + msg.keyword + "%", nn(msg.from));
        } catch (SQLException e) {
            fail(conn, r, "搜索失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.users = users;
        r.msg = "找到 " + users.size() + " 个用户";
        conn.send(r);
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
