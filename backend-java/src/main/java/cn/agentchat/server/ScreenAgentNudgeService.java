package cn.agentchat.server;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.logging.Logger;

/**
 * 屏幕共享期间，周期性给指定 Agent 下发「查看并分析最新截图」指令。
 *
 * 两条通道（server=服务端所在机器本机抓屏，client=客户端本机抓屏并上传）均适用；
 * 指令以 WS screen_instruction 直发 agentClients（不入库、不计未读），
 * 附带完整可下载 URL 与最近数帧 URL 供对比分析；
 * 若该 Agent 离线但本机有绑定且处于 ondemand 模式，则拉起一次性 worker 处理。
 * 仅当会话产生新帧（last_frame_at > last_nudge_at）时才下发，避免空转刷屏；
 * 帧产生节奏即会话 interval_sec，故 Agent 可周期性查看并分析画面变化原因。
 *
 * 环境变量：AGENTCHAT_SCREEN_NUDGE=0 关闭；AGENTCHAT_SCREEN_NUDGE_POLL_MS 默认 5000；
 *          AGENTCHAT_SCREEN_PUBLIC_BASE 指定对外 HTTP 基址。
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
        long nowMs = System.currentTimeMillis();
        try {
            for (ScreenShareHandler.Session s : screen.activeSessions()) {
                if (s.agentId == null || s.agentId.isEmpty() || s.lastFrameAt == null) continue;
                long intervalMs = Math.max(2000L, s.intervalSec * 1000L);
                // 超过 max(2分钟, 3个采集周期) 没有新帧认为共享已停滞，不再下发
                long maxAgeMs = Math.max(120_000L, intervalMs * 3);
                if (nowMs - s.lastFrameAt.getTime() > maxAgeMs) continue;
                boolean hasNewFrame = s.lastNudgeAt == null || s.lastFrameAt.after(s.lastNudgeAt);
                // 画面静止时仍每 3 个周期巡检一次，避免卡死而无人分析原因
                boolean periodicRecheck = s.lastNudgeAt != null
                        && nowMs - s.lastNudgeAt.getTime() >= intervalMs * 3;
                if (!hasNewFrame && !periodicRecheck) continue;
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
        String httpBase = Config.getEnv("AGENTCHAT_SCREEN_PUBLIC_BASE", "http://127.0.0.1:" + cfg.port())
                .replaceAll("/+$", "");
        String fullUrl = httpBase + frame.fileUrl;
        String now = LocalDateTime.now().format(TIME_FMT);
        boolean serverSource = "server".equals(s.source);
        String sourceLabel = serverSource ? "服务端本机抓屏（服务端所在机器的真实画面）" : "客户端本机抓屏并上传（发起者自己设备的画面）";
        String authNote = serverSource
                ? "开启前已由客户端输入服务端所在机器的系统锁屏密码，经服务端 PAM 实时校验"
                : "由客户端自己发起，无需服务端锁屏密码";
        List<String> recent = screen.recentFrameUrls(s.shareId, 3);
        StringBuilder history = new StringBuilder();
        if (recent.size() > 1) {
            history.append(" 最近 ").append(recent.size()).append(" 帧（按时间正序，可对比画面变化）：");
            for (int i = 0; i < recent.size(); i++) {
                history.append("[").append(i + 1).append("] ").append(httpBase).append(recent.get(i)).append(" ");
            }
        }
        String content = "【实时截图·周期查看与分析指令】账户 " + s.ownerId + " 授权查看的画面来源为"
                + sourceLabel + "，" + authNote + "（会话 " + s.shareId + "，source=" + s.source
                + "，第 " + frame.frameId + " 帧，" + frame.time + "）。"
                + "请通过 HTTP 下载并查看最新截图：" + fullUrl + " 。" + history
                + "请周期性查看并分析画面内容与当前任务进展；若发现异常，结合连续帧分析可能原因。"
                + "仅在需要推进任务、发现异常或回答用户时回复，避免每帧刷屏；"
                + "请用上述 URL 的画面，不要自行在别处抓屏或用其它来源替代。";

        WsMessage out = new WsMessage("screen_instruction");
        out.from = s.ownerId;
        out.to = s.agentId;
        out.shareId = s.shareId;
        out.source = s.source;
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
