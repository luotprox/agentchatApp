package cn.agentchat.server;

import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.logging.Logger;

/**
 * 实时屏幕快照（screen_frames / screen_sessions）业务处理。
 *
 * 设计：
 *  - 帧只写入独立的 screen_frames 表，绝不写 messages / group_messages，也不累加 unread_count；
 *  - 帧由 POST /screen/upload 或 WS screen_frame 登记，随后以 screen_frame 广播给目标与指定 Agent；
 *  - 系统锁屏口令鉴权在客户端本机完成（桌面端 PAM / Android Keyguard），服务端只校验 share_id 归属。
 */
public final class ScreenShareHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.screen");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final Sql sql;
    private final ServerState state = ServerState.get();

    public ScreenShareHandler(Sql sql) {
        this.sql = sql;
    }

    public static final class Session {
        public final String shareId;
        public final String ownerId;
        public final String targetId;
        public final String targetType;
        public final String agentId;
        public final int intervalSec;
        public final boolean active;
        public final Timestamp startedAt;
        public final Timestamp endedAt;
        public final Timestamp lastFrameAt;
        public final Timestamp lastNudgeAt;

        Session(String shareId, String ownerId, String targetId, String targetType, String agentId,
                int intervalSec, boolean active, Timestamp startedAt, Timestamp endedAt,
                Timestamp lastFrameAt, Timestamp lastNudgeAt) {
            this.shareId = shareId;
            this.ownerId = ownerId;
            this.targetId = targetId;
            this.targetType = targetType;
            this.agentId = agentId;
            this.intervalSec = intervalSec;
            this.active = active;
            this.startedAt = startedAt;
            this.endedAt = endedAt;
            this.lastFrameAt = lastFrameAt;
            this.lastNudgeAt = lastNudgeAt;
        }
    }

    public static final class Frame {
        public long frameId;
        public String shareId = "";
        public String ownerId = "";
        public String targetId = "";
        public String targetType = "private";
        public String fileId = "";
        public String fileUrl = "";
        public String fileName = "";
        public String fileType = "image";
        public long fileSize;
        public int width;
        public int height;
        public String time = "";
    }

    // ---------- WS: screen_start ----------

    public void start(WsEndpoint conn, WsMessage msg) {
        String owner = nn(msg.from);
        if (owner.isEmpty()) {
            conn.send(result("screen_start_result", false, "缺少 from", null));
            return;
        }
        String target = nn(msg.targetId.isEmpty() ? msg.to : msg.targetId);
        String targetType = "group".equals(msg.targetType) ? "group" : "private";
        String agentId = nn(msg.agentId);
        int interval = msg.intervalSec > 0 ? Math.min(300, Math.max(2, msg.intervalSec)) : 20;
        String shareId = "scr_" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);

        try {
            sql.exec("INSERT INTO screen_sessions (share_id, owner_id, target_id, target_type, agent_id, interval_sec, active) "
                            + "VALUES (?, ?, ?, ?, ?, ?, 1)",
                    shareId, owner, target, targetType, agentId, interval);
        } catch (SQLException e) {
            conn.send(result("screen_start_result", false, "创建会话失败: " + e.getMessage(), null));
            return;
        }
        WsMessage ok = result("screen_start_result", true, "屏幕共享已开启", shareId);
        ok.shareId = shareId;
        ok.intervalSec = interval;
        ok.agentId = agentId;
        conn.send(ok);
        notifySession(shareId, owner, target, targetType, "screen_session_notify",
                owner + " 开启了屏幕共享（将通过独立截图通道传输，不计入聊天记录）");
        LOG.info("[屏幕共享] 开启 share=" + shareId + " owner=" + owner
                + " target=" + target + "(" + targetType + ") agent=" + agentId + " interval=" + interval + "s");
    }

    // ---------- WS: screen_stop ----------

    public void stop(WsEndpoint conn, WsMessage msg) {
        String owner = nn(msg.from);
        String shareId = nn(msg.shareId);
        Session s = shareId.isEmpty() ? null : activeSession(shareId);
        if (s == null || (!owner.isEmpty() && !owner.equals(s.ownerId))) {
            conn.send(result("screen_stop_result", false, "会话不存在或不属于该账户", shareId));
            return;
        }
        sql.execQuiet("UPDATE screen_sessions SET active=0, ended_at=NOW() WHERE share_id=?", shareId);
        conn.send(result("screen_stop_result", true, "屏幕共享已结束", shareId));
        notifySession(shareId, s.ownerId, s.targetId, s.targetType, "screen_session_end",
                s.ownerId + " 结束了屏幕共享");
        LOG.info("[屏幕共享] 结束 share=" + shareId + " owner=" + s.ownerId);
    }

    // ---------- WS: screen_frame（兼容直连登记，HTTP /screen/upload 走 registerFrame） ----------

    public void frame(WsEndpoint conn, WsMessage msg) {
        Session s = activeSession(nn(msg.shareId));
        if (s == null) {
            conn.send(result("screen_frame_result", false, "共享会话不存在或已结束", msg.shareId));
            return;
        }
        if (!s.ownerId.equals(nn(msg.from))) {
            conn.send(result("screen_frame_result", false, "仅共享发起者可发送帧", msg.shareId));
            return;
        }
        Frame f = new Frame();
        f.shareId = s.shareId;
        f.ownerId = s.ownerId;
        f.targetId = s.targetId;
        f.targetType = s.targetType;
        f.fileId = nn(msg.fileId);
        f.fileUrl = nn(msg.fileUrl);
        f.fileName = nn(msg.fileName);
        f.fileType = nn(msg.fileType.isEmpty() ? "image" : msg.fileType);
        f.fileSize = msg.fileSize;
        f.width = msg.width;
        f.height = msg.height;
        f.time = LocalDateTime.now().format(TIME_FMT);
        try {
            registerFrame(f);
        } catch (SQLException e) {
            conn.send(result("screen_frame_result", false, "登记帧失败: " + e.getMessage(), s.shareId));
            return;
        }
        conn.send(result("screen_frame_result", true, "", s.shareId));
    }

    /** HTTP /screen/upload 成功后调用：落 screen_frames 表并广播给目标与 Agent。 */
    public void registerFrame(Frame f) throws SQLException {
        long id = sql.insertAndGetId(
                "INSERT INTO screen_frames (share_id, owner_id, target_id, target_type, file_id, "
                        + "file_url, file_name, file_size, width, height) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                f.shareId, f.ownerId, f.targetId, f.targetType, f.fileId,
                f.fileUrl, f.fileName, f.fileSize, f.width, f.height);
        f.frameId = id;
        if (f.time.isEmpty()) {
            f.time = LocalDateTime.now().format(TIME_FMT);
        }
        sql.execQuiet("UPDATE screen_sessions SET last_frame_at=NOW() WHERE share_id=?", f.shareId);
        broadcastFrame(f);
    }

    /** 广播 screen_frame（不入 messages、不计未读）。 */
    public void broadcastFrame(Frame f) {
        WsMessage out = new WsMessage("screen_frame");
        out.from = f.ownerId;
        out.to = f.targetId;
        out.room = f.targetType.equals("group") ? f.targetId : "main";
        out.content = "[实时截图] " + f.fileName;
        out.time = f.time;
        out.msgType = "screen_frame";
        out.fileId = f.fileId;
        out.fileName = f.fileName;
        out.fileSize = f.fileSize;
        out.fileType = f.fileType;
        out.fileUrl = f.fileUrl;
        out.shareId = f.shareId;
        out.frameId = (int) Math.min(Integer.MAX_VALUE, f.frameId);
        out.width = f.width;
        out.height = f.height;
        out.targetType = f.targetType;
        String json = out.toJson();
        for (WsEndpoint c : recipients(f.shareId, f.ownerId, f.targetId, f.targetType)) {
            c.sendRaw(json);
        }
    }

    /** 收集该共享会话的在线接收端：目标会话成员 + 指定 Agent + 发起者（用于回显确认）。 */
    public List<WsEndpoint> recipients(String shareId, String ownerId, String targetId, String targetType) {
        Set<String> userIds = new LinkedHashSet<>();
        if ("group".equals(targetType) && !targetId.isEmpty()) {
            try {
                userIds.addAll(sql.strings("SELECT user_id FROM group_members WHERE group_id=?", targetId));
            } catch (SQLException ignored) {
                // 群组查询失败时仍保证指定 agent 可达
            }
        } else if (!targetId.isEmpty()) {
            userIds.add(targetId);
        }
        userIds.add(ownerId);
        Session s = activeSession(shareId);
        if (s != null && !s.agentId.isEmpty()) {
            userIds.add(s.agentId);
        }

        Set<WsEndpoint> out = new LinkedHashSet<>();
        for (String uid : userIds) {
            WsEndpoint human = state.clients.get(uid);
            if (human != null && human.isOpen()) out.add(human);
            WsEndpoint agent = state.agentClients.get(uid);
            if (agent != null && agent.isOpen()) out.add(agent);
        }
        return new ArrayList<>(out);
    }

    private void notifySession(String shareId, String owner, String target, String targetType,
                               String type, String content) {
        WsMessage out = new WsMessage(type);
        out.from = owner;
        out.to = target;
        out.shareId = shareId;
        out.targetType = targetType;
        out.content = content;
        out.time = LocalDateTime.now().format(TIME_FMT);
        String json = out.toJson();
        Set<WsEndpoint> targets = new LinkedHashSet<>(recipients(shareId, owner, target, targetType));
        if (!target.isEmpty() && "private".equals(targetType)) {
            WsEndpoint ac = state.agentClients.get(target);
            if (ac != null && ac.isOpen()) targets.add(ac);
        }
        for (WsEndpoint c : targets) c.sendRaw(json);
    }

    // ---------- WS: screen_history ----------

    public void history(WsEndpoint conn, WsMessage msg) {
        String requester = nn(msg.from);
        String shareId = nn(msg.shareId);
        int limit = msg.limit > 0 ? Math.min(200, msg.limit) : 30;
        List<ChatMsg> frames;
        try {
            frames = sql.query(
                    "SELECT share_id, owner_id, target_id, target_type, file_id, file_url, file_name, "
                            + "file_size, width, height, created_at FROM screen_frames "
                            + "WHERE (?='' OR share_id=?) AND (owner_id=? OR target_id=? OR target_type='group') "
                            + "ORDER BY frame_id DESC LIMIT ?",
                    rs -> {
                        ChatMsg c = new ChatMsg();
                        c.from = nn(rs.getString("owner_id"));
                        c.to = nn(rs.getString("target_id"));
                        c.content = "[实时截图] " + nn(rs.getString("file_name"));
                        Timestamp ts = rs.getTimestamp("created_at");
                        c.time = ts == null ? "" : ts.toLocalDateTime().format(TIME_FMT);
                        c.room = "group".equals(nn(rs.getString("target_type")))
                                ? nn(rs.getString("target_id")) : "main";
                        c.msgType = "screen_frame";
                        c.fileId = nn(rs.getString("file_id"));
                        c.fileName = nn(rs.getString("file_name"));
                        c.fileSize = rs.getLong("file_size");
                        c.fileUrl = "/file/" + nn(rs.getString("file_id"));
                        c.fileType = "image";
                        return c;
                    },
                    shareId, shareId, requester, requester, limit);
        } catch (SQLException e) {
            conn.send(result("screen_history_result", false, "查询失败: " + e.getMessage(), shareId));
            return;
        }
        // 与 history_session_result 一致：按 frame_id DESC 返回，UI 反转正序显示
        WsMessage out = result("screen_history_result", true, "", shareId);
        out.messages = frames;
        conn.send(out);
    }

    // ---------- 查询辅助 ----------

    public Session activeSession(String shareId) {
        if (shareId == null || shareId.isEmpty()) return null;
        try {
            return sql.one(
                    "SELECT share_id, owner_id, target_id, target_type, agent_id, interval_sec, active, "
                            + "started_at, ended_at, last_frame_at, last_nudge_at FROM screen_sessions WHERE share_id=? AND active=1",
                    rs -> new Session(
                            rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getInt(6), rs.getInt(7) != 0,
                            rs.getTimestamp(8), rs.getTimestamp(9), rs.getTimestamp(10), rs.getTimestamp(11)),
                    shareId);
        } catch (SQLException e) {
            return null;
        }
    }

    public List<Session> activeSessions() {
        try {
            return sql.query(
                    "SELECT share_id, owner_id, target_id, target_type, agent_id, interval_sec, active, "
                            + "started_at, ended_at, last_frame_at, last_nudge_at FROM screen_sessions WHERE active=1",
                    rs -> new Session(
                            rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getInt(6), rs.getInt(7) != 0,
                            rs.getTimestamp(8), rs.getTimestamp(9), rs.getTimestamp(10), rs.getTimestamp(11)));
        } catch (SQLException e) {
            return List.of();
        }
    }

    public Frame latestFrame(String shareId) {
        if (shareId == null || shareId.isEmpty()) return null;
        try {
            return sql.one(
                    "SELECT frame_id, share_id, owner_id, target_id, target_type, file_id, file_url, "
                            + "file_name, file_size, width, height, created_at FROM screen_frames "
                            + "WHERE share_id=? ORDER BY frame_id DESC LIMIT 1",
                    rs -> {
                        Frame f = new Frame();
                        f.frameId = rs.getLong(1);
                        f.shareId = nn(rs.getString(2));
                        f.ownerId = nn(rs.getString(3));
                        f.targetId = nn(rs.getString(4));
                        f.targetType = nn(rs.getString(5));
                        f.fileId = nn(rs.getString(6));
                        f.fileUrl = nn(rs.getString(7));
                        f.fileName = nn(rs.getString(8));
                        f.fileSize = rs.getLong(9);
                        f.width = rs.getInt(10);
                        f.height = rs.getInt(11);
                        Timestamp ts = rs.getTimestamp(12);
                        f.time = ts == null ? "" : ts.toLocalDateTime().format(TIME_FMT);
                        return f;
                    },
                    shareId);
        } catch (SQLException e) {
            return null;
        }
    }

    public void markNudged(String shareId) {
        sql.execQuiet("UPDATE screen_sessions SET last_nudge_at=NOW() WHERE share_id=?", shareId);
    }

    private WsMessage result(String type, boolean success, String msg, String shareId) {
        WsMessage m = new WsMessage(type);
        m.success = success;
        m.msg = msg;
        m.shareId = shareId;
        return m;
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
