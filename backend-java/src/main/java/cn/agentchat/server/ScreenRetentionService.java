package cn.agentchat.server;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.logging.Logger;

/**
 * 屏幕快照保留期清理器：默认自动删除 30 天（1 个月）以上的截图。
 *
 * 清理顺序：
 *  1. 查出过期的 screen_frames 对应 file_id；
 *  2. 删除 screen_frames 行；
 *  3. 删除 files 表记录与磁盘文件（仅当该 file_id 不被 messages / group_messages 引用）；
 *  4. 关闭超过保留期的 screen_sessions。
 *
 * 环境变量：AGENTCHAT_SCREEN_RETENTION_DAYS（默认 30，<=0 禁用清理）。
 */
public final class ScreenRetentionService implements Runnable {

    private static final Logger LOG = Logger.getLogger("agentchat.screen.retention");

    private final Sql sql;
    private final String uploadDir;
    private final int days;
    private final ScheduledExecutorService scheduler;

    public ScreenRetentionService(Sql sql, Config cfg) {
        this(sql, cfg, Integer.parseInt(Config.getEnv("AGENTCHAT_SCREEN_RETENTION_DAYS", "30")));
    }

    public ScreenRetentionService(Sql sql, Config cfg, int days) {
        this.sql = sql;
        this.uploadDir = cfg.uploadDir;
        this.days = days;
        this.scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "agentchat-screen-retention");
            t.setDaemon(true);
            return t;
        });
    }

    /** 启动：立即清理一次，之后每 6 小时清理一次。 */
    public void start() {
        if (days <= 0) {
            LOG.info("[屏幕快照清理] 已禁用（AGENTCHAT_SCREEN_RETENTION_DAYS=" + days + "）");
            return;
        }
        scheduler.scheduleWithFixedDelay(this, 2, 6 * 3600L, TimeUnit.SECONDS);
    }

    public void shutdown() {
        scheduler.shutdownNow();
    }

    @Override
    public void run() {
        if (sql == null || days <= 0) return;
        try {
            int deleted = cleanup();
            if (deleted > 0) {
                LOG.info("[屏幕快照清理] 已删除 " + deleted + " 帧超过 " + days + " 天的屏幕快照");
            }
        } catch (Exception e) {
            LOG.warning("[屏幕快照清理] 执行失败: " + e.getMessage());
        }
    }

    /** 返回删除的帧数（供测试与运维核对）。 */
    public int cleanup() throws Exception {
        List<String> expiredFileIds = new ArrayList<>();
        try (Connection c = sql.dataSource().getConnection();
             PreparedStatement ps = c.prepareStatement(
                     "SELECT DISTINCT file_id FROM screen_frames WHERE created_at < DATE_SUB(NOW(), INTERVAL ? DAY)")) {
            ps.setInt(1, days);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) expiredFileIds.add(rs.getString(1));
            }
        }
        int frames = sql.exec("DELETE FROM screen_frames WHERE created_at < DATE_SUB(NOW(), INTERVAL ? DAY)", days);
        sql.execQuiet("UPDATE screen_sessions SET active=0, ended_at=NOW() "
                + "WHERE started_at < DATE_SUB(NOW(), INTERVAL ? DAY)", days);

        int filesRemoved = 0;
        for (String fileId : expiredFileIds) {
            if (fileId == null || fileId.isEmpty()) continue;
            // 普通聊天消息若仍引用同一文件则保留
            int refs = sql.count("SELECT COUNT(*) FROM messages WHERE file_id=?", fileId)
                    + sql.count("SELECT COUNT(*) FROM group_messages WHERE file_id=?", fileId);
            if (refs > 0) continue;
            String stored = sql.scalar("SELECT stored_name FROM files WHERE file_id=?", fileId);
            if (stored != null && !stored.isEmpty()) {
                Path base = Paths.get(uploadDir).toAbsolutePath().normalize();
                Path p = base.resolve(stored).normalize();
                if (p.startsWith(base)) {
                    try {
                        Files.deleteIfExists(p);
                    } catch (Exception ignored) {
                        // 下次清理再试
                    }
                }
            }
            filesRemoved += sql.execQuietCount("DELETE FROM files WHERE file_id=?", fileId);
        }
        if (filesRemoved > 0) {
            LOG.info("[屏幕快照清理] 同步删除 " + filesRemoved + " 个孤立文件记录");
        }
        return frames;
    }
}
