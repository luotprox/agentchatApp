package cn.agentchat.server;

import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.logging.Logger;

/** 对应 Go handleSay(main.go:2687-2769)：私聊消息入库、未读数累加、双投递与按需唤醒。 */
public final class SayHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.say");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final Sql sql;
    private final Config cfg;
    private final OnDemandService onDemand;
    private final ServerState state = ServerState.get();

    public SayHandler(Sql sql, Config cfg, OnDemandService onDemand) {
        this.sql = sql;
        this.cfg = cfg;
        this.onDemand = onDemand;
    }

    public void say(WsMessage msg) {
        LocalDateTime now = LocalDateTime.now();
        String from = nn(msg.from);
        String to = nn(msg.to);

        if (to.isEmpty() || "all".equals(to)) {
            LOG.warning("拒绝非法消息目标: from=" + from + " to=" + to);
            return;
        }

        String msgType = (msg.msgType == null || msg.msgType.isEmpty()) ? "text" : msg.msgType;
        try {
            // 与 Go 一致：10 列（文件元信息列由 DbInit.ensureColumn 增量补齐）
            sql.exec("INSERT INTO messages "
                            + "(from_agent, to_agent, content, timestamp, room, msg_type, file_id, file_name, file_size, file_type) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    from, to, nn(msg.content), Timestamp.valueOf(now), nn(msg.room), msgType,
                    nn(msg.fileId), nn(msg.fileName), msg.fileSize, nn(msg.fileType));
        } catch (SQLException e) {
            LOG.warning("消息持久化失败: " + e.getMessage());
            return;
        }

        // Go 用 db.Exec 且忽略返回值：ON DUPLICATE KEY 时累加计数；注意 room 参数正是 msg.To
        sql.execQuiet("INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1) "
                        + "ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP",
                to, from, to);

        WsMessage out = new WsMessage("msg");
        out.from = from;
        out.to = to;
        out.content = nn(msg.content);
        out.time = now.format(TIME_FMT);
        out.room = nn(msg.room);
        out.msgType = msgType;
        out.fileId = nn(msg.fileId);
        out.fileName = nn(msg.fileName);
        out.fileSize = msg.fileSize;
        out.fileType = nn(msg.fileType);
        out.fileUrl = nn(msg.fileUrl);

        // 真人连接与 agent 守护连接并存时都投递（C/daemon 模式）
        WsEndpoint c = state.clients.get(to);
        WsEndpoint ac = state.agentClients.get(to);
        boolean cOK = c != null;
        boolean acOK = ac != null;

        if (cOK) {
            if (!c.isOpen()) {
                LOG.warning("私聊发送失败 [" + to + "]: 连接已关闭");
                c.close();
                state.clients.remove(to, c);
            } else {
                c.send(out);
            }
        }
        if (acOK) {
            if (!ac.isOpen()) {
                LOG.warning("私聊发送失败(agent) [" + to + "]: 连接已关闭");
                ac.close();
                state.agentClients.remove(to, ac);
            } else {
                ac.send(out);
            }
        }
        if (!cOK && !acOK) {
            LOG.info("目标用户不在线: " + to);
        }

        // 防自环：agent 自己发出的回复不再触发唤醒
        if ("agent_private_reply".equals(msg.msgType)) {
            return;
        }

        // B 模式（ondemand）：目标离线、本机有绑定、且非自发自收时拉起一次性私聊 worker
        if (!cOK && !acOK && "ondemand".equals(cfg.readWakeMode())
                && !to.isEmpty() && !from.equals(to) && cfg.hasLocalBinding(to)) {
            onDemand.spawnPrivateWorker(to, from, nn(msg.content), out.time);
        }
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
