package cn.agentchat.server;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.logging.Logger;

/**
 * 屏幕共享期间，周期性给指定 Agent 下发「查看最新截图」指令。
 *
 * 指令以 WS screen_instruction 直发 agentClients（不入库、不计未读）；
 * 若该 Agent 离线但本机有绑定且处于 ondemand 模式，则拉起一次性 worker 处理。
 * 仅当会话产生新帧（last_frame_at > last_nudge_at）时才下发，避免空转刷屏。
 *
 * 环境变量：AGENTCHAT_SCREEN_NUDGE=0 关闭；AGENTCHAT_SCREEN_NUDGE_POLL_MS 默认 5000。
 */
public final class ScreenAgentNudgeService implements Runnable {

    private static final Logger LOG = Logger.getLogger("agentchat.screen.nudge");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final Config cfg;
    private final ScreenShareHandler screen;
    private final OnDemandService onDemand;
    private final ServerState state = ServerState.get();
    private final ScheduledExecutorService scheduler;
    private final long pollMs;

    public ScreenAgentNudgeService(Config cfg, ScreenShareHandler screen, OnDemandService onDemand) {
        this.cfg = cfg;
        this.screen = screen;
        this.onDemand = onDemand;
        this.pollMs = parsePositiveLong(Config.getEnv("AGENTCHAT_SCREEN_NUDGE_POLL_MS", "5000"), 5000L);
        this.scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "agentchat-screen-nudge");
            t.setDaemon(true);
            return t;
        });
    }

    public boolean enabled() {
        return !"0".equals(Config.getEnv("AGENTCHAT_SCREEN_NUDGE", "1"));
    }

    public void start() {
        if (!enabled()) {
            LOG.info("[截图指令] 已关闭（AGENTCHAT_SCREEN_NUDGE=0）");
            return;
        }
        scheduler.scheduleWithFixedDelay(this, 4, pollMs, TimeUnit.MILLISECONDS);
    }

    public void shutdown() {
        scheduler.shutdownNow();
    }

    @Override
    public void run() {
        if (!enabled()) return;
        try {
            for (ScreenShareHandler.Session s : screen.activeSessions()) {
                if (s.agentId == null || s.agentId.isEmpty() || s.lastFrameAt == null) continue;
                if (s.lastNudgeAt != null && !s.lastFrameAt.after(s.lastNudgeAt)) continue;
                // 超过 2 分钟没有新帧认为共享已停滞，不再下发
                long ageMs = System.currentTimeMillis() - s.lastFrameAt.getTime();
                if (ageMs > 120_000L) continue;
                ScreenShareHandler.Frame frame = screen.latestFrame(s.shareId);
                if (frame == null || frame.fileUrl.isEmpty()) continue;
                deliver(s, frame);
                screen.markNudged(s.shareId);
            }
        } catch (Exception e) {
            LOG.warning("[截图指令] 巡检异常: " + e.getMessage());
        }
    }

    private void deliver(ScreenShareHandler.Session s, ScreenShareHandler.Frame frame) {
        // 默认本地 Agent 走 127.0.0.1；远端 Agent 可通过 AGENTCHAT_SCREEN_PUBLIC_BASE 指定对外 HTTP 基址
        String httpBase = Config.getEnv("AGENTCHAT_SCREEN_PUBLIC_BASE", "http://127.0.0.1:" + cfg.port());
        String fullUrl = httpBase.replaceAll("/+$", "") + frame.fileUrl;
        String now = LocalDateTime.now().format(TIME_FMT);
        String content = "【实时截图·周期查看指令】客户端账户 " + s.ownerId + " 正在共享它自己设备的屏幕"
                + "（会话 " + s.shareId + "，第 " + frame.frameId + " 帧，" + frame.time + "）。"
                + "画面由该客户端上传，请勿在服务端本机抓屏或用其它来源替代；"
                + "请仅下载并查看最新截图：" + fullUrl
                + " 。结合当前任务判断画面内容；仅在需要推进任务或回答用户时回复，避免每帧刷屏。";

        WsMessage out = new WsMessage("screen_instruction");
        out.from = s.ownerId;
        out.to = s.agentId;
        out.shareId = s.shareId;
        out.fileId = frame.fileId;
        out.fileUrl = fullUrl;
        out.fileName = frame.fileName;
        out.content = content;
        out.time = now;

        WsEndpoint agentConn = state.agentClients.get(s.agentId);
        if (agentConn != null && agentConn.isOpen()) {
            agentConn.send(out);
            LOG.info("[截图指令] 已下发在线 Agent " + s.agentId + " view=" + frame.fileUrl);
            return;
        }
        if ("ondemand".equals(cfg.readWakeMode()) && cfg.hasLocalBinding(s.agentId) && onDemand != null) {
            onDemand.spawnPrivateWorker(s.agentId, s.ownerId, content, now);
            LOG.info("[截图指令] 已按需拉起 Agent " + s.agentId + " 查看 " + frame.fileUrl);
        }
    }

    private static long parsePositiveLong(String s, long def) {
        try {
            long v = Long.parseLong(s);
            return v > 0 ? v : def;
        } catch (Exception e) {
            return def;
        }
    }
}
