package cn.agentchat.server;

import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.logging.Logger;

/** 对应 Go 群组体系 10 个 handler（main.go:1455-1704 / 1753-1796 / 2020-2170 / 2173-2476）。 */
public final class GroupHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.group");

    private final Sql sql;
    private final ServerState state = ServerState.get();

    public GroupHandler(Sql sql) {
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

    /** 判断真人在线账户是否仍是群成员（Go 在遍历 clients 时逐人查库）。 */
    private boolean isMember(String groupId, String userId) {
        try {
            return sql.count("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupId, userId) > 0;
        } catch (SQLException e) {
            return false;
        }
    }

    private String memberRole(String groupId, String userId) {
        try {
            return sql.scalar("SELECT role FROM group_members WHERE group_id = ? AND user_id = ?", groupId, userId);
        } catch (SQLException e) {
            return null;
        }
    }

    /** handleGroupInvite：只能邀请好友；群不存在则创建，邀请人自动成为群主。 */
    public void groupInvite(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("group_invite_result");
        String from = nn(msg.from), to = nn(msg.to), groupId = nn(msg.groupId);
        if (from.isEmpty() || to.isEmpty() || groupId.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        if (from.equals(to)) {
            fail(conn, r, "不能邀请自己");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM friends WHERE status = 'accepted' AND "
                    + "((user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?))", from, to, to, from) == 0) {
                fail(conn, r, "只能邀请好友入群");
                return;
            }
            if (sql.count("SELECT COUNT(*) FROM groups WHERE group_id = ?", groupId) == 0) {
                sql.exec("INSERT INTO groups (group_id, group_name, owner_id) VALUES (?, ?, ?)", groupId, groupId, from);
                sql.exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'owner')", groupId, from);
                LOG.info("创建群组: " + groupId + " (群名=" + groupId + ") 由 " + from + " 创建");
            }
            if (sql.count("SELECT COUNT(*) FROM group_invitations WHERE from_id = ? AND to_id = ? AND group_id = ? AND status = 'pending'",
                    from, to, groupId) > 0) {
                fail(conn, r, "已发送群组邀请，等待对方确认");
                return;
            }
        } catch (SQLException e) {
            fail(conn, r, "数据库查询失败");
            return;
        }
        long newInviteId;
        try {
            newInviteId = sql.insertAndGetId("INSERT INTO group_invitations (from_id, to_id, group_id, status) VALUES (?, ?, ?, 'pending')",
                    from, to, groupId);
        } catch (SQLException e) {
            fail(conn, r, "发送邀请失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "群组邀请已发送";
        r.requestId = (int) newInviteId;
        conn.send(r);
        LOG.info("群组邀请: " + from + " -> " + to + " 群组:" + groupId);
        sql.execQuiet("INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1) "
                + "ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP", to, from, groupId);
        WsMessage n = new WsMessage("group_invite_notify");
        n.from = from;
        n.groupId = groupId;
        n.requestId = (int) newInviteId;
        n.msg = "用户 " + from + " 邀请你加入群聊 " + groupId;
        n.time = Json.nowStr();
        notify(to, n);
    }

    /** handleAcceptInvite：msg.status 为 "accept" 或 "reject"。 */
    public void acceptInvite(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("accept_invite_result");
        int inviteId = msg.requestId;
        String from = nn(msg.from);
        String accept = nn(msg.status);
        if (inviteId == 0) {
            fail(conn, r, "邀请ID缺失");
            return;
        }
        if (!"accept".equals(accept) && !"reject".equals(accept)) {
            fail(conn, r, "参数错误：需使用 accept 或 reject");
            return;
        }
        String[] inv;
        try {
            inv = sql.one("SELECT from_id, to_id, group_id, status FROM group_invitations WHERE invite_id = ?",
                    rs -> new String[]{rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4)}, inviteId);
        } catch (SQLException e) {
            inv = null;
        }
        if (inv == null) {
            fail(conn, r, "邀请不存在");
            return;
        }
        String reqFrom = inv[0], reqTo = inv[1], reqGroup = inv[2], reqStatus = inv[3];
        if (!reqTo.equals(from)) {
            fail(conn, r, "无权处理此邀请");
            return;
        }
        if (!"pending".equals(reqStatus)) {
            fail(conn, r, "邀请已处理");
            return;
        }
        if ("reject".equals(accept)) {
            try {
                sql.exec("DELETE FROM group_invitations WHERE invite_id = ?", inviteId);
            } catch (SQLException e) {
                fail(conn, r, "拒绝失败: " + e.getMessage());
                return;
            }
            sql.execQuiet("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
                    reqTo, reqFrom, reqGroup);
            r.success = true;
            r.msg = "已拒绝群组邀请";
            r.targetId = reqFrom;
            conn.send(r);
            LOG.info("拒绝群组邀请: " + reqTo + " <- " + reqFrom + " 群组:" + reqGroup);
            WsMessage n = new WsMessage("group_invite_rejected_notify");
            n.from = from;
            n.groupId = reqGroup;
            n.requestId = inviteId;
            n.msg = "用户 " + from + " 拒绝了你的群组邀请 " + reqGroup;
            n.time = Json.nowStr();
            notify(reqFrom, n);
            return;
        }
        try {
            sql.exec("DELETE FROM group_invitations WHERE invite_id = ?", inviteId);
        } catch (SQLException e) {
            fail(conn, r, "处理失败: " + e.getMessage());
            return;
        }
        sql.execQuiet("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
                reqTo, reqFrom, reqGroup);
        try {
            sql.exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'member')", reqGroup, from);
        } catch (SQLException e) {
            fail(conn, r, "加入群组失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "已接受群组邀请";
        r.groupId = reqGroup;
        r.targetId = reqFrom;
        conn.send(r);
        LOG.info("接受群组邀请: " + reqTo + " <- " + reqFrom + " 群组:" + reqGroup);
        WsMessage n = new WsMessage("group_invite_accepted_notify");
        n.from = from;
        n.groupId = reqGroup;
        n.requestId = inviteId;
        n.msg = "用户 " + from + " 接受了你的群组邀请 " + reqGroup;
        n.time = Json.nowStr();
        notify(reqFrom, n);
    }

    /** handleCreateGroup */
    public void createGroup(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("create_group_result");
        String groupId = nn(msg.groupId), groupName = nn(msg.groupName), owner = nn(msg.from);
        if (groupId.isEmpty() || groupName.isEmpty()) {
            fail(conn, r, "群组ID和群名称不能为空");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM groups WHERE group_id = ?", groupId) > 0) {
                fail(conn, r, "群组ID已存在");
                return;
            }
            sql.exec("INSERT INTO groups (group_id, group_name, owner_id) VALUES (?, ?, ?)", groupId, groupName, owner);
            sql.exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'owner')", groupId, owner);
        } catch (SQLException e) {
            fail(conn, r, "创建群组失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.groupId = groupId;
        r.groupName = groupName;
        r.msg = "群组创建成功";
        conn.send(r);
        LOG.info("创建群组: " + groupId + " (" + groupName + ") 由 " + owner + " 创建");
    }

    /** handleJoinGroup */
    public void joinGroup(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("join_group_result");
        String groupId = nn(msg.groupId), user = nn(msg.from);
        if (groupId.isEmpty()) {
            fail(conn, r, "群组ID不能为空");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM groups WHERE group_id = ?", groupId) == 0) {
                fail(conn, r, "群组不存在");
                return;
            }
            if (sql.count("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupId, user) > 0) {
                fail(conn, r, "已经是群成员");
                return;
            }
            sql.exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'member')", groupId, user);
        } catch (SQLException e) {
            fail(conn, r, "数据库查询失败");
            return;
        }
        r.success = true;
        r.groupId = groupId;
        r.msg = "成功加入群组";
        conn.send(r);
        LOG.info("用户 " + user + " 加入群组 " + groupId);
    }

    /** handleLeaveGroup */
    public void leaveGroup(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("leave_group_result");
        String user = nn(msg.from), groupId = nn(msg.groupId);
        if (user.isEmpty() || groupId.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        String role = memberRole(groupId, user);
        if (role == null) {
            fail(conn, r, "你不是该群成员");
            return;
        }
        if ("owner".equals(role)) {
            fail(conn, r, "群主不能退出群聊，请先转让群主或解散群聊");
            return;
        }
        try {
            sql.exec("DELETE FROM group_members WHERE group_id = ? AND user_id = ?", groupId, user);
        } catch (SQLException e) {
            fail(conn, r, "退出群聊失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "已退出群聊";
        r.groupId = groupId;
        conn.send(r);
        LOG.info("退出群聊: " + groupId + " <- " + user);
    }

    /** handleRemoveGroup：解散后仍按 Go 版逻辑逐人查成员关系再通知（删除后通常无人命中）。 */
    public void removeGroup(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("remove_group_result");
        String user = nn(msg.from), groupId = nn(msg.groupId);
        if (user.isEmpty() || groupId.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        String role = memberRole(groupId, user);
        if (role == null) {
            fail(conn, r, "你不是该群成员");
            return;
        }
        if (!"owner".equals(role)) {
            fail(conn, r, "只有群主可以解散群聊");
            return;
        }
        try {
            sql.exec("DELETE FROM group_members WHERE group_id = ?", groupId);
            sql.exec("DELETE FROM groups WHERE group_id = ?", groupId);
        } catch (SQLException e) {
            fail(conn, r, "解散群聊失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.msg = "群聊已解散";
        r.groupId = groupId;
        conn.send(r);
        LOG.info("群主解散群聊: " + groupId + " <- " + user);
        List<WsEndpoint> targets = new ArrayList<>();
        for (Map.Entry<String, WsEndpoint> e : state.clients.entrySet()) {
            if (e.getKey().equals(user)) {
                continue;
            }
            if (isMember(groupId, e.getKey())) {
                targets.add(e.getValue());
            }
        }
        WsMessage n = new WsMessage("group_dissolved_notify");
        n.from = user;
        n.groupId = groupId;
        n.msg = "群主 " + user + " 已解散群聊 " + groupId;
        n.time = Json.nowStr();
        for (WsEndpoint c : targets) {
            c.send(n);
        }
    }

    /** handleKickGroupMember */
    public void kickGroupMember(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("kick_group_member_result");
        String user = nn(msg.from), groupId = nn(msg.groupId), target = nn(msg.to);
        if (user.isEmpty() || groupId.isEmpty() || target.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        String role = memberRole(groupId, user);
        if (role == null) {
            fail(conn, r, "你不是该群成员");
            return;
        }
        if (!"owner".equals(role)) {
            fail(conn, r, "只有群主可以踢出群成员");
            return;
        }
        if (target.equals(user)) {
            fail(conn, r, "不能踢出自己");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupId, target) == 0) {
                fail(conn, r, "目标用户不是该群成员");
                return;
            }
            sql.exec("DELETE FROM group_members WHERE group_id = ? AND user_id = ?", groupId, target);
        } catch (SQLException e) {
            fail(conn, r, "数据库查询失败");
            return;
        }
        r.success = true;
        r.msg = "已踢出群成员";
        r.targetId = target;
        r.groupId = groupId;
        conn.send(r);
        LOG.info("群主踢出群成员: " + user + " <- " + target + " 群组:" + groupId);
        WsMessage kicked = new WsMessage("kicked_from_group_notify");
        kicked.from = user;
        kicked.groupId = groupId;
        kicked.msg = "群主 " + user + " 将你踢出了群聊 " + groupId;
        kicked.time = Json.nowStr();
        notify(target, kicked);

        List<WsEndpoint> notifyTargets = new ArrayList<>();
        for (Map.Entry<String, WsEndpoint> e : state.clients.entrySet()) {
            if (e.getKey().equals(user) || e.getKey().equals(target)) {
                continue;
            }
            if (isMember(groupId, e.getKey())) {
                notifyTargets.add(e.getValue());
            }
        }
        WsMessage n = new WsMessage("group_member_kicked_notify");
        n.from = user;
        n.groupId = groupId;
        n.targetId = target;
        n.msg = "群主 " + user + " 踢出了成员 " + target;
        n.time = Json.nowStr();
        for (WsEndpoint c : notifyTargets) {
            c.send(n);
        }
    }

    /** handleGroupMembers */
    public void groupMembers(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("group_members_result");
        String user = nn(msg.from), groupId = nn(msg.groupId);
        if (user.isEmpty() || groupId.isEmpty()) {
            fail(conn, r, "参数缺失");
            return;
        }
        try {
            if (sql.count("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupId, user) == 0) {
                fail(conn, r, "你不是该群成员");
                return;
            }
        } catch (SQLException e) {
            fail(conn, r, "数据库查询失败");
            return;
        }
        String[] group;
        try {
            group = sql.one("SELECT group_name, owner_id FROM groups WHERE group_id = ?",
                    rs -> new String[]{rs.getString(1), rs.getString(2)}, groupId);
        } catch (SQLException e) {
            group = null;
        }
        if (group == null) {
            fail(conn, r, "群组信息不存在");
            return;
        }
        List<String> members;
        try {
            members = sql.strings("SELECT user_id FROM group_members WHERE group_id = ?", groupId);
        } catch (SQLException e) {
            fail(conn, r, "查询群组成员失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.users = members;
        r.groupId = groupId;
        r.id = user;
        r.groupName = group[0];
        r.targetId = group[1];
        r.msg = "共有 " + members.size() + " 个群成员";
        conn.send(r);
        LOG.info("群组成员查询: " + user + " -> " + groupId + " -> " + members.size() + " 个成员");
    }

    /** handleGroupList */
    public void groupList(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("group_list_result");
        String user = nn(msg.from);
        if (user.isEmpty()) {
            fail(conn, r, "用户ID缺失");
            return;
        }
        List<String> groups;
        try {
            groups = sql.strings("SELECT group_id FROM group_members WHERE user_id = ?", user);
        } catch (SQLException e) {
            fail(conn, r, "查询群组列表失败: " + e.getMessage());
            return;
        }
        r.success = true;
        r.users = groups;
        r.id = user;
        r.msg = groups.isEmpty() ? "暂未加入任何群组" : "共有 " + groups.size() + " 个群组";
        conn.send(r);
        LOG.info("群组列表查询: " + user + " -> " + groups.size() + " 个群组");
    }

    /** handleCheckGroup：先按 group_name 查，再按 group_id 查。 */
    public void checkGroup(WsEndpoint conn, WsMessage msg) {
        WsMessage r = result("check_group_result");
        String keyword = nn(msg.groupId);
        if (keyword.isEmpty()) {
            fail(conn, r, "群组名称不能为空");
            return;
        }
        String[] group = null;
        try {
            group = sql.one("SELECT group_id, group_name, owner_id FROM groups WHERE group_name = ?",
                    rs -> new String[]{rs.getString(1), rs.getString(2), rs.getString(3)}, keyword);
        } catch (SQLException ignored) {
            // fall through to group_id lookup
        }
        if (group == null) {
            try {
                group = sql.one("SELECT group_id, group_name, owner_id FROM groups WHERE group_id = ?",
                        rs -> new String[]{rs.getString(1), rs.getString(2), rs.getString(3)}, keyword);
            } catch (SQLException ignored) {
                // Go 版 err != nil 走「群组不存在」
            }
        }
        if (group == null) {
            fail(conn, r, "群组不存在");
            return;
        }
        r.success = true;
        r.groupId = group[0];
        r.groupName = group[1];
        r.targetId = group[2];
        r.msg = "群组：" + group[1] + " (ID：" + group[0] + ", 群主：" + group[2] + ")";
        conn.send(r);
        LOG.info("查询群组: " + nn(msg.from) + " -> " + group[0] + " (群主:" + group[2] + ")");
    }
}
