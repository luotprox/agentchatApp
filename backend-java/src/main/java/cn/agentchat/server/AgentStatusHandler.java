package cn.agentchat.server;

import java.sql.SQLException;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.logging.Logger;

/**
 * 对应 Go broadcastAgentStatus(main.go:2605-2671)：agent 工作状态（thinking/done/error）广播。
 * 纯运行时提示：不入库、不计未读、不触发任何唤醒，仅用于 GUI 展示"正在思考/已完成/失败"。
 * 群聊向该群成员的真人连接投递；私聊只向 msg.To 的真人连接投递。
 * 长对话看门狗通过 watchdogOnStatus 维护"谁在思考"。
 */
public final class AgentStatusHandler {

    private static final Logger LOG = Logger.getLogger("agentchat.agent_status");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final Sql sql;
    private final WatchdogService watchdog;
    private final ServerState state = ServerState.get();

    public AgentStatusHandler(Sql sql, WatchdogService watchdog) {
        this.sql = sql;
        this.watchdog = watchdog;
    }

    public void broadcastAgentStatus(WsMessage msg) {
        String groupId = nn(msg.groupId);
        String status = nn(msg.status);
        if (!"thinking".equals(status) && !"done".equals(status) && !"error".equals(status)) {
            return;
        }

        // 长对话看门狗：记录谁在思考，新的 thinking 会取消待续接倒计时。
        if (watchdog != null) {
            watchdog.onStatus(groupId, nn(msg.from), status);
        }

        WsMessage out = new WsMessage("agent_status");
        out.from = nn(msg.from);
        out.groupId = groupId;
        out.room = groupId;
        out.status = status;
        out.content = nn(msg.content);
        out.msgType = nn(msg.msgType);
        out.time = LocalDateTime.now().format(TIME_FMT);

        if (!groupId.isEmpty()) {
            // 群聊状态：向该群的成员投递（GUI 端按 agent 名去重）
            if (sql == null) {
                return;
            }
            List<String> memberIds;
            try {
                memberIds = sql.strings("SELECT user_id FROM group_members WHERE group_id = ?", groupId);
            } catch (SQLException e) {
                LOG.warning("agent_status 查询群成员失败: " + e.getMessage());
                return;
            }
            String json = out.toJson();
            for (String uid : memberIds) {
                WsEndpoint c = state.clients.get(uid);
                if (c != null) {
                    if (!c.isOpen()) {
                        c.close();
                    } else {
                        c.sendRaw(json);
                    }
                }
            }
            return;
        }

        // 私聊状态：无 group_id，用 To 指定私聊对方（真人），只投递给该连接。
        if (msg.to == null || msg.to.isEmpty()) {
            return;
        }
        out.to = msg.to;
        String json = out.toJson();
        WsEndpoint pc = state.clients.get(msg.to);
        if (pc != null) {
            if (!pc.isOpen()) {
                pc.close();
            } else {
                pc.sendRaw(json);
            }
        }
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
