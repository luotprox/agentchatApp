package cn.agentchat.server;

import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.locks.ReentrantLock;

/**
 * 对应 Go main.go:28-63 全局状态。
 * clients = 真人 GUI 连接（计入在线列表）；agentClients = role=agent 守护（不计入在线列表但接收群消息）。
 */
public final class ServerState {

    private static final ServerState INSTANCE = new ServerState();

    public final ConcurrentHashMap<String, WsEndpoint> clients = new ConcurrentHashMap<>();
    public final ConcurrentHashMap<String, WsEndpoint> agentClients = new ConcurrentHashMap<>();
    /** 对应 Go 的 regMu（注册锁）。 */
    public final ReentrantLock regMu = new ReentrantLock();

    private ServerState() {
    }

    public static ServerState get() {
        return INSTANCE;
    }
}
