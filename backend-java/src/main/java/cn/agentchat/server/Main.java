package cn.agentchat.server;

import org.eclipse.jetty.server.HttpConfiguration;
import org.eclipse.jetty.server.HttpConnectionFactory;
import org.eclipse.jetty.server.Server;
import org.eclipse.jetty.server.ServerConnector;
import org.eclipse.jetty.server.handler.ContextHandler;
import org.eclipse.jetty.websocket.server.WebSocketUpgradeHandler;

import javax.sql.DataSource;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.time.Duration;
import java.util.logging.Logger;

/**
 * 对应 Go main()(main.go:3156)：解析路径配置 → initDB → 注册 3 条路由 → 监听。
 * 阶段 1 骨架：/ws 升级、GET /file/&lt;id&gt; 已可用；POST /upload 与 30 个 WS handler 待阶段 2/3。
 */
public final class Main {

    private static final Logger LOG = Logger.getLogger("agentchat");

    public static void main(String[] args) throws Exception {
        Config cfg = Config.fromEnv(args);
        DbInit dbInit = new DbInit(cfg);
        DataSource ds = dbInit.init(cfg);
        // 对应 Go initDB 末尾 os.MkdirAll(uploadDir, 0755)
        Files.createDirectories(Paths.get(cfg.uploadDir));

        Server server = new Server();
        // 显式构造连接器并关闭 Server 响应头（Go net/http 默认不发送 Server 头，逐字节对齐需一致）
        ServerConnector connector = new ServerConnector(server);
        connector.setHost(cfg.host());
        connector.setPort(cfg.port());
        HttpConfiguration httpConfig = connector.getConnectionFactory(HttpConnectionFactory.class)
                .getHttpConfiguration();
        httpConfig.setSendServerVersion(false);
        server.addConnector(connector);
        server.setStopAtShutdown(true);

        PresenceService presence = new PresenceService();
        WsRouter router = new WsRouter(cfg, ds, presence);

        ContextHandler context = new ContextHandler("/");
        server.setHandler(context);
        WebSocketUpgradeHandler ws = WebSocketUpgradeHandler.from(server, context,
                container -> {
                    // 对齐 Go gorilla/websocket：不设空闲超时。agent worker 走 ACP 推理
                    // 常超过 30s（Jetty 默认值），期间无 WS 帧收发会被服务端主动断开，
                    // 导致 worker 生成回复后发送失败（连接已关闭）。禁用空闲超时以保证慢回复可达。
                    container.setIdleTimeout(Duration.ZERO);
                    container.addMapping("/ws", (req, resp, cb) -> new WsEndpoint(router, presence));
                });
        ws.setHandler(new HttpRoutes(cfg, ds, router.screen()));
        context.setHandler(ws);

        server.start();
        LOG.info("AgentChat Java 后端已启动: " + cfg.listenAddr
                + " | 数据库: " + (ds == null ? "降级(未连接)" : dbInit.jdbcUrl())
                + " | 唤醒模式: " + cfg.readWakeMode()
                + " | 上传目录: " + cfg.uploadDir);
        server.join();
    }
}
