package cn.agentchat.server;

import org.eclipse.jetty.websocket.api.Callback;
import org.eclipse.jetty.websocket.api.Session;

import java.nio.channels.ClosedChannelException;
import java.util.logging.Logger;

/** 对应 Go handleWS(main.go:824)：Upgrade → 读循环 → switch(type) 路由 → 断线清理。 */
public class WsEndpoint implements Session.Listener {

    private static final Logger LOG = Logger.getLogger("agentchat.ws");

    private final WsRouter router;
    private final PresenceService presence;
    private Session session;
    /** 对应 Go handleWS 的 currentID / currentRole；登录失败返回 ("","") 不可覆盖已登录身份。 */
    private String currentId = "";
    private String currentRole = "";

    public WsEndpoint(WsRouter router, PresenceService presence) {
        this.router = router;
        this.presence = presence;
    }

    @Override
    public void onWebSocketOpen(Session session) {
        this.session = session;
        session.demand();
    }

    @Override
    public void onWebSocketText(String message) {
        try {
            WsMessage msg = Json.readMessage(message);
            if (msg.type == null) {
                msg.type = "";
            }
            router.dispatch(this, msg);
        } catch (Exception e) {
            LOG.warning("WebSocket 消息处理失败: " + e.getMessage());
        } finally {
            if (session != null && session.isOpen()) {
                session.demand();
            }
        }
    }

    @Override
    public void onWebSocketClose(int statusCode, String reason) {
        if (!currentId.isEmpty()) {
            if ("agent".equals(currentRole)) {
                ServerState.get().agentClients.remove(currentId, this);
            } else {
                ServerState.get().clients.remove(currentId, this);
                presence.broadcastOnlineList();
            }
        }
    }

    @Override
    public void onWebSocketError(Throwable cause) {
        // 客户端正常断开会触发 ClosedChannelException，不算错误，避免日志噪声干扰协议对比
        if (cause instanceof ClosedChannelException) {
            return;
        }
        LOG.warning("WebSocket 错误: " + cause);
    }

    /** 供各 handler 调用，保证输出走 Go 兼容的 JSON 序列化。 */
    public void send(WsMessage msg) {
        sendRaw(msg.toJson());
    }

    public void sendRaw(String json) {
        if (session != null && session.isOpen()) {
            // gorilla/websocket 的 WriteJSON 内部用 json.NewEncoder(w).Encode(v)，
            // 会在 JSON 后追加 '\n'；双跑抓包实测 Go 版每条响应末尾都带换行，必须复刻。
            session.sendText(json.endsWith("\n") ? json : json + "\n", Callback.NOOP);
        }
    }

    public boolean isOpen() {
        return session != null && session.isOpen();
    }

    public void close() {
        if (session != null && session.isOpen()) {
            session.close();
        }
    }

    public void setIdentity(String id, String role) {
        this.currentId = id;
        this.currentRole = role;
    }

    public String currentId() {
        return currentId;
    }

    public String currentRole() {
        return currentRole;
    }
}
