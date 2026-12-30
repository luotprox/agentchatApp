package cn.agentchat.server;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.logging.Logger;

/**
 * 服务端所在机器（宿主机）的屏幕采集与系统锁屏口令校验。
 *
 * 设计要点：
 *  - 画面来源永远是服务端机器的屏幕，由服务端进程本机调用 frontend/screen_auth.py 采集；
 *  - 开启共享前必须由客户端提交服务端机器的系统锁屏密码，服务端经 libpam 校验当前系统真实口令，
 *    不设常量、不落盘、不写日志，系统锁屏密码一改即同步生效；
 *  - 密码通过子进程 stdin 传入，不出现在命令行参数（ps 可见）或 WebSocket 广播中；
 *  - 定时按会话 interval_sec 抓帧，落 screen_frames 并仅广播给发起者本人与指定 Agent。
 *
 * 环境变量：
 *  - AGENTCHAT_SCREEN_AUTH       screen_auth.py 绝对路径（默认自动查找）
 *  - AGENTCHAT_SCREEN_CAPTURE=0  关闭服务端自动抓帧（仅保留口令校验）
 *  - AGENTCHAT_SCREEN_WIDTH      抓帧最大宽度（默认 720）
 */
public final class ScreenCaptureService implements Runnable {

    private static final Logger LOG = Logger.getLogger("agentchat.screen.capture");
    private static final int MAX_FRAME_BYTES = 8 * 1024 * 1024;

    private final Config cfg;
    private final ScreenShareHandler screen;
    private final String script;
    private final String python;
    private final int maxWidth;
    private final boolean enabled;
    private final ScheduledExecutorService scheduler;
    private final AtomicBoolean busy = new AtomicBoolean(false);

    public ScreenCaptureService(Config cfg, ScreenShareHandler screen) {
        this.cfg = cfg;
        this.screen = screen;
        this.script = locateScript(cfg);
        this.python = choosePython(cfg.agentPython);
        this.maxWidth = parseIntClamped(Config.getEnv("AGENTCHAT_SCREEN_WIDTH", "720"), 320, 720, 2560);
        this.enabled = !"0".equals(Config.getEnv("AGENTCHAT_SCREEN_CAPTURE", "1"));
        this.scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "agentchat-screen-capture");
            t.setDaemon(true);
            return t;
        });
    }

    public void start() {
        if (!enabled) {
            LOG.info("[屏幕采集] 已关闭（AGENTCHAT_SCREEN_CAPTURE=0）");
            return;
        }
        scheduler.scheduleWithFixedDelay(this, 2, 1000, TimeUnit.MILLISECONDS);
        LOG.info("[屏幕采集] 服务端本机采集已启动 script=" + script + " python=" + python + " maxWidth=" + maxWidth);
    }

    public void shutdown() {
        scheduler.shutdownNow();
    }

    /** 校验服务端机器当前系统锁屏口令（PAM，永不记日志、不入库、不回显）。 */
    public boolean verifySystemPassword(String password) {
        if (password == null || password.isEmpty()) return false;
        if (script.isEmpty()) {
            LOG.warning("[屏幕采集] 未找到 screen_auth.py，无法校验服务端系统锁屏密码");
            return false;
        }
        ProcessBuilder pb = new ProcessBuilder(python, script, "verify");
        pb.redirectErrorStream(true);
        Process p = null;
        try {
            p = pb.start();
            try (OutputStream os = p.getOutputStream()) {
                os.write(password.getBytes(StandardCharsets.UTF_8));
            }
            String out = readLimited(p.getInputStream(), 4096).toString(StandardCharsets.UTF_8).trim();
            if (!p.waitFor(20, TimeUnit.SECONDS)) {
                p.destroyForcibly();
                return false;
            }
            return p.exitValue() == 0 && out.startsWith("OK");
        } catch (Exception e) {
            LOG.warning("[屏幕采集] 系统锁屏口令校验异常: " + e.getClass().getSimpleName());
            return false;
        } finally {
            if (p != null) p.destroy();
        }
    }

    @Override
    public void run() {
        if (!enabled || !busy.compareAndSet(false, true)) return;
        try {
            for (ScreenShareHandler.Session s : screen.activeSessions()) {
                if (!"server".equals(s.source)) continue; // 客户端自己抓屏的会话由客户端上传帧
                long now = System.currentTimeMillis();
                long intervalMs = Math.max(2000L, s.intervalSec * 1000L);
                if (s.lastFrameAt != null && now - s.lastFrameAt.getTime() < intervalMs) continue;
                byte[] png = captureFrame();
                if (png == null || png.length < 64) continue;
                int[] dim = pngDimensions(png);
                if (dim == null) continue;
                String name = "screen_" + now + ".png";
                try {
                    screen.storeFrame(s, png, name, "image/png", dim[0], dim[1]);
                } catch (Exception e) {
                    LOG.warning("[屏幕采集] 登记帧失败 share=" + s.shareId + ": " + e.getMessage());
                }
            }
        } catch (Exception e) {
            LOG.warning("[屏幕采集] 巡检异常: " + e.getMessage());
        } finally {
            busy.set(false);
        }
    }

    /** 调用本机 screen_auth.py capture 抓取服务端屏幕，返回 PNG 字节；失败返回 null。 */
    private byte[] captureFrame() {
        if (script.isEmpty()) return null;
        ProcessBuilder pb = new ProcessBuilder(python, script, "capture", String.valueOf(maxWidth));
        Process p = null;
        try {
            p = pb.start();
            byte[] png = readLimited(p.getInputStream(), MAX_FRAME_BYTES).toByteArray();
            String err = readLimited(p.getErrorStream(), 4096).toString(StandardCharsets.UTF_8).trim();
            if (!p.waitFor(35, TimeUnit.SECONDS)) {
                p.destroyForcibly();
                return null;
            }
            if (p.exitValue() != 0) {
                LOG.warning("[屏幕采集] 采集失败（需服务端图形会话 X11/Wayland）: " + err);
                return null;
            }
            return png;
        } catch (Exception e) {
            LOG.warning("[屏幕采集] 采集异常: " + e.getClass().getSimpleName());
            return null;
        } finally {
            if (p != null) p.destroy();
        }
    }

    private static ByteArrayOutputStream readLimited(InputStream in, int limit) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) != -1) {
            if (out.size() + n > limit) {
                throw new IllegalStateException("输出超过上限 " + limit + " 字节");
            }
            out.write(buf, 0, n);
        }
        return out;
    }

    /** PNG IHDR 宽高（偏移 16/20，大端），非 PNG 返回 null。 */
    private static int[] pngDimensions(byte[] b) {
        if (b.length < 24) return null;
        if ((b[0] & 0xFF) != 0x89 || b[1] != 'P' || b[2] != 'N' || b[3] != 'G') return null;
        int w = ((b[16] & 0xFF) << 24) | ((b[17] & 0xFF) << 16) | ((b[18] & 0xFF) << 8) | (b[19] & 0xFF);
        int h = ((b[20] & 0xFF) << 24) | ((b[21] & 0xFF) << 16) | ((b[22] & 0xFF) << 8) | (b[23] & 0xFF);
        if (w <= 0 || h <= 0 || w > 16384 || h > 16384) return null;
        return new int[]{w, h};
    }

    /** 优先选用带 PyGObject(gi) 的系统 python3，以便 portal/GNOME 截图回退可用。 */
    private static String choosePython(String configured) {
        if (hasGi(configured)) return configured;
        String sysPy = "/usr/bin/python3";
        if (Files.isExecutable(Paths.get(sysPy)) && hasGi(sysPy)) return sysPy;
        return configured;
    }

    private static boolean hasGi(String py) {
        try {
            Process p = new ProcessBuilder(py, "-c", "import gi").start();
            return p.waitFor(5, TimeUnit.SECONDS) && p.exitValue() == 0;
        } catch (Exception e) {
            return false;
        }
    }

    private static String locateScript(Config cfg) {
        String override = Config.getEnvAllowEmpty("AGENTCHAT_SCREEN_AUTH", "");
        if (!override.isEmpty() && Files.isRegularFile(Paths.get(override))) return override;
        String[] candidates = {
                cfg.agentProject == null ? "" : cfg.agentProject + "/frontend/screen_auth.py",
                cfg.agentProject == null ? "" : cfg.agentProject + "/scripts/screen_auth.py",
                cfg.agentHome == null ? "" : cfg.agentHome + "/scripts/screen_auth.py",
                "frontend/screen_auth.py",
                "/usr/share/agentchat-server/scripts/screen_auth.py",
                "/usr/share/agentchat/frontend/screen_auth.py",
        };
        for (String c : candidates) {
            if (c != null && !c.isEmpty() && Files.isRegularFile(Paths.get(c))) return c;
        }
        return "";
    }

    private static int parseIntClamped(String s, int min, int def, int max) {
        try {
            return Math.min(max, Math.max(min, Integer.parseInt(s)));
        } catch (Exception e) {
            return def;
        }
    }
}
