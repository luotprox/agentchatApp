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
 * 设计（双通道，均走独立表，绝不写 messages / group_messages、不累加 unread_count）：
 *  - source=server：服务端所在机器本机抓屏，开启前必须由客户端提交服务端机器系统锁屏密码，
 *    服务端经 PAM 实时校验；画面由 ScreenCaptureService 定时采集，客户端不得上传帧；
 *  - source=client：客户端自己设备本机抓屏（桌面本机 / Android MediaProjection），由客户端自己发起、
 *    无需服务端锁屏密码，按 interval_sec 通过 POST /screen/upload 上传帧；
 *  - 两通道的 owner_id 与 target_id 强制为同一账户（发起者本人），不指定聊天对方为接收者、
 *    不向聊天对方广播；仅回显发起者本人与其指定的 Agent；
 *  - Agent 周期查看指令由 ScreenAgentNudgeService 统一下发并附带画面来源说明。
 */
public final class ScreenShareHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.screen");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final Sql sql;
    private final String uploadDir;
    private final ServerState state = ServerState.get();
    private ScreenCaptureService capture;

    public ScreenShareHandler(Sql sql, String uploadDir) {
        this.sql = sql;
        this.uploadDir = uploadDir;
    }

    public void setCapture(ScreenCaptureService capture) {
        this.capture = capture;
    }

    public static final class Session {
        public final String shareId;
        public final String source;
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

        Session(String shareId, String source, String ownerId, String targetId, String targetType, String agentId,
                int intervalSec, boolean active, Timestamp startedAt, Timestamp endedAt,
                Timestamp lastFrameAt, Timestamp lastNudgeAt) {
            this.shareId = shareId;
            this.source = "client".equals(source) ? "client" : "server";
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
        public String source = "server";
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
        // source=server：服务端所在机器本机抓屏，必须输入服务端系统锁屏密码，经本机 PAM 实时校验
        // （无常量、不落盘、不写日志）；source=client：客户端抓自己设备的画面，自己发起、无需服务端密码。
        String source = "client".equals(msg.source) ? "client" : "server";
        if ("server".equals(source)) {
            if (capture == null) {
                conn.send(result("screen_start_result", false, "服务端屏幕采集服务不可用", null));
                return;
            }
            if (!capture.verifySystemPassword(msg.password)) {
                conn.send(result("screen_start_result", false, "服务端系统锁屏密码不正确或无图形会话权限", null));
                return;
            }
        }
        // 两通道的 owner_id 与 target_id 均为同一账户（发起者本人），
        // 忽略客户端旧字段里的 to / target_id / target_type，不向聊天对方广播。
        String target = owner;
        String targetType = "private";
        String agentId = nn(msg.agentId);
        int interval = msg.intervalSec > 0 ? Math.min(300, Math.max(2, msg.intervalSec)) : 20;
        String shareId = "scr_" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);

        try {
            sql.exec("INSERT INTO screen_sessions (share_id, source, owner_id, target_id, target_type, agent_id, interval_sec, active) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                    shareId, source, owner, target, targetType, agentId, interval);
        } catch (SQLException e) {
            conn.send(result("screen_start_result", false, "创建会话失败: " + e.getMessage(), null));
            return;
        }
        WsMessage ok = result("screen_start_result", true, "屏幕共享已开启", shareId);
        ok.shareId = shareId;
        ok.source = source;
        ok.intervalSec = interval;
        ok.agentId = agentId;
        ok.targetId = target;
        ok.targetType = targetType;
        conn.send(ok);
        String sourceLabel = "server".equals(source) ? "服务端所在机器屏幕" : "本客户端设备屏幕";
        notifySession(shareId, owner, target, targetType, "screen_session_notify",
                owner + " 开启了" + sourceLabel + "共享（仅回显本人与指定 Agent，独立截图通道、不计入聊天记录）");
        LOG.info("[屏幕共享] 开启 share=" + shareId + " source=" + source + " owner=target=" + owner
                + " agent=" + agentId + " interval=" + interval + "s");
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

    // ---------- WS: screen_frame（客户端帧一律经 HTTP /screen/upload 上传，WS 不接受伪帧） ----------

    public void frame(WsEndpoint conn, WsMessage msg) {
        conn.send(result("screen_frame_result", false, "屏幕帧请经 /screen/upload 上传，WS 不接收客户端帧", msg.shareId));
    }

    /** 服务端本机采集一帧：落 files + screen_frames 并仅广播给发起者本人与指定 Agent。 */
    public Frame storeFrame(Session s, byte[] png, String fileName, String mimeType, int width, int height)
            throws Exception {
        String fileID = HttpRoutes.genFileID();
        String storedName = fileID + ".png";
        java.nio.file.Path storedPath = java.nio.file.Paths.get(uploadDir, storedName);
        java.nio.file.Files.write(storedPath, png);
        try (java.sql.Connection c = sql.dataSource().getConnection();
             java.sql.PreparedStatement ps = c.prepareStatement(
                     "INSERT INTO files (file_id, original_name, stored_name, file_size, mime_type, file_type, uploader) "
                             + "VALUES (?, ?, ?, ?, ?, 'image', ?)")) {
            ps.setString(1, fileID);
            ps.setString(2, fileName);
            ps.setString(3, storedName);
            ps.setLong(4, png.length);
            ps.setString(5, mimeType == null ? "image/png" : mimeType);
            ps.setString(6, s.ownerId);
            ps.executeUpdate();
        } catch (Exception e) {
            try { java.nio.file.Files.deleteIfExists(storedPath); } catch (Exception ignored) { }
            throw e;
        }
        Frame f = new Frame();
        f.shareId = s.shareId;
        f.source = "server".equals(s.source) ? "server" : "client";
        f.ownerId = s.ownerId;
        f.targetId = s.targetId;
        f.targetType = s.targetType;
        f.fileId = fileID;
        f.fileUrl = "/file/" + fileID;
        f.fileName = fileName;
        f.fileSize = png.length;
        f.fileType = "image";
        f.width = width;
        f.height = height;
        registerFrame(f);
        return f;
    }

    /** 登记已上传帧：落 screen_frames 表并广播给目标与 Agent。 */
    public void registerFrame(Frame f) throws SQLException {
        long id = sql.insertAndGetId(
                "INSERT INTO screen_frames (share_id, source, owner_id, target_id, target_type, file_id, "
                        + "file_url, file_name, file_size, width, height) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                f.shareId, "client".equals(f.source) ? "client" : "server",
                f.ownerId, f.targetId, f.targetType, f.fileId,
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
        out.source = "client".equals(f.source) ? "client" : "server";
        out.frameId = (int) Math.min(Integer.MAX_VALUE, f.frameId);
        out.width = f.width;
        out.height = f.height;
        out.targetType = f.targetType;
        String json = out.toJson();
        for (WsEndpoint c : recipients(f.shareId, f.ownerId, f.targetId, f.targetType)) {
            c.sendRaw(json);
        }
    }

    /** 收集该共享会话的在线接收端：仅发起者本人（回显）+ 指定 Agent，绝不扩散给聊天对方或群成员。 */
    public List<WsEndpoint> recipients(String shareId, String ownerId, String targetId, String targetType) {
        Set<String> userIds = new LinkedHashSet<>();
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
        for (WsEndpoint c : recipients(shareId, owner, target, targetType)) c.sendRaw(json);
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
                            + "WHERE (?='' OR share_id=?) AND (owner_id=? OR target_id=?) "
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
                    "SELECT share_id, source, owner_id, target_id, target_type, agent_id, interval_sec, active, "
                            + "started_at, ended_at, last_frame_at, last_nudge_at FROM screen_sessions WHERE share_id=? AND active=1",
                    rs -> new Session(
                            rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getString(6), rs.getInt(7), rs.getInt(8) != 0,
                            rs.getTimestamp(9), rs.getTimestamp(10), rs.getTimestamp(11), rs.getTimestamp(12)),
                    shareId);
        } catch (SQLException e) {
            return null;
        }
    }

    public List<Session> activeSessions() {
        try {
            return sql.query(
                    "SELECT share_id, source, owner_id, target_id, target_type, agent_id, interval_sec, active, "
                            + "started_at, ended_at, last_frame_at, last_nudge_at FROM screen_sessions WHERE active=1",
                    rs -> new Session(
                            rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                            rs.getString(5), rs.getString(6), rs.getInt(7), rs.getInt(8) != 0,
                            rs.getTimestamp(9), rs.getTimestamp(10), rs.getTimestamp(11), rs.getTimestamp(12)));
        } catch (SQLException e) {
            return List.of();
        }
    }

    public Frame latestFrame(String shareId) {
        if (shareId == null || shareId.isEmpty()) return null;
        try {
            return sql.one(
                    "SELECT frame_id, share_id, source, owner_id, target_id, target_type, file_id, file_url, "
                            + "file_name, file_size, width, height, created_at FROM screen_frames "
                            + "WHERE share_id=? ORDER BY frame_id DESC LIMIT 1",
                    rs -> {
                        Frame f = new Frame();
                        f.frameId = rs.getLong(1);
                        f.shareId = nn(rs.getString(2));
                        f.source = "client".equals(rs.getString(3)) ? "client" : "server";
                        f.ownerId = nn(rs.getString(4));
                        f.targetId = nn(rs.getString(5));
                        f.targetType = nn(rs.getString(6));
                        f.fileId = nn(rs.getString(7));
                        f.fileUrl = nn(rs.getString(8));
                        f.fileName = nn(rs.getString(9));
                        f.fileSize = rs.getLong(10);
                        f.width = rs.getInt(11);
                        f.height = rs.getInt(12);
                        Timestamp ts = rs.getTimestamp(13);
                        f.time = ts == null ? "" : ts.toLocalDateTime().format(TIME_FMT);
                        return f;
                    },
                    shareId);
        } catch (SQLException e) {
            return null;
        }
    }

    /** 最近 N 帧的 URL（正序，供 Agent 对比连续画面、分析变化原因）。 */
    public List<String> recentFrameUrls(String shareId, int n) {
        if (shareId == null || shareId.isEmpty()) return List.of();
        try {
            return sql.query(
                    "SELECT file_url FROM (SELECT file_url, frame_id FROM screen_frames WHERE share_id=? "
                            + "ORDER BY frame_id DESC LIMIT ?) t ORDER BY frame_id ASC",
                    rs -> nn(rs.getString(1)),
                    shareId, Math.max(1, Math.min(10, n)));
        } catch (SQLException e) {
            return List.of();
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
