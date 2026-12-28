package cn.agentchat.server;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.logging.Logger;

/** 对应 Go broadcastOnlineList(main.go:2966) 与 sendAgentList(:2992)。 */
public final class PresenceService {

    private static final Logger LOG = Logger.getLogger("agentchat.presence");

    private final ServerState state = ServerState.get();

    /** 只统计 clients（真人），广播给所有真人连接；agentClients 不计入在线列表。 */
    public void broadcastOnlineList() {
        List<String> users = new ArrayList<>(state.clients.keySet());
        List<WsEndpoint> targets = new ArrayList<>(state.clients.values());
        WsMessage resp = new WsMessage("online_list");
        resp.users = users;
        String json = resp.toJson();
        for (WsEndpoint c : targets) {
            c.sendRaw(json);
        }
    }

    /** 只回给请求方，按账户 ID 排序，与 Go sort.Strings 一致。 */
    public void sendAgentList(WsEndpoint conn) {
        List<String> agents = new ArrayList<>(state.agentClients.keySet());
        Collections.sort(agents);
        WsMessage resp = new WsMessage("agent_list_result");
        resp.users = agents;
        resp.msg = "当前有 " + agents.size() + " 个 agent 守护进程在线";
        conn.send(resp);
    }
}
