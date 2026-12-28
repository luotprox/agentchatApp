package cn.agentchat.server;

import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.logging.Logger;

/**
 * 对应 Go handleGroupMsg(main.go:2480-2603)：群消息入库、成员未读累加、广播与链式字段透传，
 * 末尾调用 ondemand 群聊 worker 与长对话看门狗。
 */
public final class GroupMsgHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.group_msg");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final Sql sql;
    private final Config cfg;
    private final OnDemandService onDemand;
    private final WatchdogService watchdog;
    private final ServerState state = ServerState.get();

    public GroupMsgHandler(Sql sql, Config cfg, OnDemandService onDemand, WatchdogService watchdog) {
        this.sql = sql;
        this.cfg = cfg;
        this.onDemand = onDemand;
        this.watchdog = watchdog;
    }

    public void groupMsg(WsMessage msg) {
        LocalDateTime now = LocalDateTime.now();
        String groupId = nn(msg.groupId);
        String fromId = nn(msg.from);
        String msgType = (msg.msgType == null || msg.msgType.isEmpty()) ? "text" : msg.msgType;

        try {
            sql.exec("INSERT INTO group_messages "
                            + "(group_id, from_agent, content, timestamp, msg_type, file_id, file_name, file_size, file_type) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    groupId, fromId, nn(msg.content), Timestamp.valueOf(now), msgType,
                    nn(msg.fileId), nn(msg.fileName), msg.fileSize, nn(msg.fileType));
        } catch (SQLException e) {
            LOG.warning("群消息持久化失败: " + e.getMessage());
            return;
        }

        List<String> memberIds;
        try {
            memberIds = sql.strings("SELECT user_id FROM group_members WHERE group_id = ? AND user_id != ?",
                    groupId, fromId);
        } catch (SQLException e) {
            LOG.warning("查询群成员失败: " + e.getMessage());
            return;
        }

        for (String uid : memberIds) {
            sql.execQuiet("INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1) "
                            + "ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP",
                    uid, fromId, groupId);
        }

        // mentions / chain_limit / chain_path 原样透传，供客户端 @ 唤醒与链式编排使用
        WsMessage out = new WsMessage("group_msg");
        out.from = fromId;
        out.to = groupId;
        out.content = nn(msg.content);
        out.time = now.format(TIME_FMT);
        out.room = groupId;
        out.groupId = groupId;
        out.mentions = msg.mentions;
        out.msgType = msgType;
        out.chainLimit = msg.chainLimit;
        out.chainPath = nn(msg.chainPath);
        out.fileId = nn(msg.fileId);
        out.fileName = nn(msg.fileName);
        out.fileSize = msg.fileSize;
        out.fileType = nn(msg.fileType);
        out.fileUrl = nn(msg.fileUrl);
        String json = out.toJson();

        // 真人与 agent 守护连接都可接收群消息；同一账户两类连接并存则都投递
        for (String uid : memberIds) {
            WsEndpoint c = state.clients.get(uid);
            if (c != null) {
                if (!c.isOpen()) {
                    LOG.warning("群消息发送失败 [" + uid + "]: 连接已关闭");
                    c.close();
                } else {
                    c.sendRaw(json);
                }
            }
            WsEndpoint ac = state.agentClients.get(uid);
            if (ac != null) {
                if (!ac.isOpen()) {
                    LOG.warning("群消息发送失败 [" + uid + "(agent)]: 连接已关闭");
                    ac.close();
                } else {
                    ac.sendRaw(json);
                }
            }
        }

        // B 模式（服务端按需拉起）：对被 @ 但当前离线、且本机有绑定的账户，
        // 拉起一次性 worker 调用 agent。daemon 模式下由常驻守护处理，这里跳过。
        maybeSpawnOnDemand(msg, groupId, fromId, msgType, out.time);

        // 长对话看门狗：维护本群状态机（人类停轮 / agent 未@且无人思考则 10s 后续接）。
        // 放在入库与广播之后，不影响本条消息的即时投递。
        if (watchdog != null) {
            watchdog.onGroupMessage(msg, fromId);
        }
    }

    /** 对应 Go handleGroupMsg 末尾的 ondemand 分支，包可见便于单测。 */
    void maybeSpawnOnDemand(WsMessage msg, String groupId, String fromId, String msgType, String outTime) {
        if (cfg == null || onDemand == null || !"ondemand".equals(cfg.readWakeMode())) {
            return;
        }
        Set<String> mentioned = new LinkedHashSet<>(MentionParser.mentionedAccounts(nn(msg.content)));
        if (msg.mentions != null) {
            for (String uid : msg.mentions) {
                if (uid != null && !uid.isEmpty()) {
                    mentioned.add(uid);
                }
            }
        }
        if (mentioned.isEmpty()) {
            return;
        }
        int chainDepth = MentionParser.parseChainDepth(msgType);
        for (String uid : mentioned) {
            if (uid.isEmpty() || uid.equals(fromId)) {
                continue;
            }
            // 在线（真人/守护）则交给客户端唤醒，避免双响
            if (state.clients.containsKey(uid) || state.agentClients.containsKey(uid)) {
                continue;
            }
            // 防环（编排感知）：允许「执行者回报协调者」和「协调者重新派活」
            if (!MentionParser.chainRevisitAllowed(uid, nn(msg.chainPath), fromId)) {
                continue;
            }
            if (!cfg.hasLocalBinding(uid)) {
                continue;
            }
            onDemand.spawnGroupWorker(uid, groupId, fromId, nn(msg.content),
                    nn(msg.chainPath), chainDepth, msg.chainLimit, outTime);
        }
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
