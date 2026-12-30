package cn.agentchat.server;

import org.mariadb.jdbc.MariaDbDataSource;

import javax.sql.DataSource;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.logging.Logger;

/** 对应 Go main.go:470-749：buildDSN、columnExists、ensureColumn、initDB、数据库降级。 */
public final class DbInit {

    private static final Logger LOG = Logger.getLogger("agentchat");

    public static final String DB_UNAVAILABLE_MSG =
            "数据库不可用：请检查 MariaDB/MySQL 配置后重试，或运行 agentchat db diagnose 查看诊断";

    /** Go main.go:578-719 的 10 张表 DDL，原样移植。 */
    private static final String[] DDL = {
            "CREATE TABLE IF NOT EXISTS accounts (" +
                    " id VARCHAR(50) PRIMARY KEY," +
                    " password_hash VARCHAR(255)," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " last_login TIMESTAMP NULL DEFAULT NULL" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS messages (" +
                    " msg_id INT AUTO_INCREMENT PRIMARY KEY," +
                    " from_agent VARCHAR(50) NOT NULL," +
                    " to_agent VARCHAR(50) NOT NULL," +
                    " content TEXT NOT NULL," +
                    " timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " room VARCHAR(50) DEFAULT 'main'," +
                    " msg_type VARCHAR(20) DEFAULT 'text'" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS friends (" +
                    " user_id VARCHAR(50) NOT NULL," +
                    " friend_id VARCHAR(50) NOT NULL," +
                    " status VARCHAR(20) DEFAULT 'accepted'," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " PRIMARY KEY (user_id, friend_id)" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS friend_requests (" +
                    " request_id INT AUTO_INCREMENT PRIMARY KEY," +
                    " from_id VARCHAR(50) NOT NULL," +
                    " to_id VARCHAR(50) NOT NULL," +
                    " status VARCHAR(20) DEFAULT 'pending'," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " UNIQUE KEY unique_request (from_id, to_id)" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS `groups` (" +
                    " group_id VARCHAR(50) PRIMARY KEY," +
                    " group_name VARCHAR(100) NOT NULL," +
                    " owner_id VARCHAR(50) NOT NULL," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS group_members (" +
                    " group_id VARCHAR(50) NOT NULL," +
                    " user_id VARCHAR(50) NOT NULL," +
                    " role VARCHAR(20) DEFAULT 'member'," +
                    " joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " PRIMARY KEY (group_id, user_id)" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS group_messages (" +
                    " msg_id INT AUTO_INCREMENT PRIMARY KEY," +
                    " group_id VARCHAR(50) NOT NULL," +
                    " from_agent VARCHAR(50) NOT NULL," +
                    " content TEXT NOT NULL," +
                    " timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " msg_type VARCHAR(20) DEFAULT 'text'" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS group_invitations (" +
                    " invite_id INT AUTO_INCREMENT PRIMARY KEY," +
                    " from_id VARCHAR(50) NOT NULL," +
                    " to_id VARCHAR(50) NOT NULL," +
                    " group_id VARCHAR(50) NOT NULL," +
                    " status VARCHAR(20) DEFAULT 'pending'," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " UNIQUE KEY unique_invite (from_id, to_id, group_id)" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS unread_count (" +
                    " user_id VARCHAR(50) NOT NULL," +
                    " from_id VARCHAR(50) NOT NULL," +
                    " room VARCHAR(50) DEFAULT 'main'," +
                    " count INT DEFAULT 0," +
                    " updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP," +
                    " PRIMARY KEY (user_id, from_id, room)" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            "CREATE TABLE IF NOT EXISTS files (" +
                    " file_id VARCHAR(64) PRIMARY KEY," +
                    " original_name VARCHAR(255) NOT NULL," +
                    " stored_name VARCHAR(255) NOT NULL," +
                    " file_size BIGINT NOT NULL DEFAULT 0," +
                    " mime_type VARCHAR(100) DEFAULT ''," +
                    " file_type VARCHAR(20) DEFAULT 'file'," +
                    " uploader VARCHAR(50) DEFAULT ''," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            // 实时截图（屏幕共享）独立存储：不写 messages / group_messages，不计入未读。
            "CREATE TABLE IF NOT EXISTS screen_frames (" +
                    " frame_id INT AUTO_INCREMENT PRIMARY KEY," +
                    " share_id VARCHAR(64) NOT NULL," +
                    " source VARCHAR(16) NOT NULL DEFAULT 'server'," +
                    " owner_id VARCHAR(50) NOT NULL," +
                    " target_id VARCHAR(50) NOT NULL DEFAULT ''," +
                    " target_type VARCHAR(10) NOT NULL DEFAULT 'private'," +
                    " file_id VARCHAR(64) NOT NULL," +
                    " file_url VARCHAR(255) NOT NULL DEFAULT ''," +
                    " file_name VARCHAR(255) NOT NULL DEFAULT ''," +
                    " file_size BIGINT NOT NULL DEFAULT 0," +
                    " width INT NOT NULL DEFAULT 0," +
                    " height INT NOT NULL DEFAULT 0," +
                    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " KEY idx_sf_created (created_at)," +
                    " KEY idx_sf_share (share_id)" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            // 屏幕共享会话状态：驱动 Agent 周期查看指令与过期会话回收。
            "CREATE TABLE IF NOT EXISTS screen_sessions (" +
                    " share_id VARCHAR(64) PRIMARY KEY," +
                    " source VARCHAR(16) NOT NULL DEFAULT 'server'," +
                    " owner_id VARCHAR(50) NOT NULL," +
                    " target_id VARCHAR(50) NOT NULL DEFAULT ''," +
                    " target_type VARCHAR(10) NOT NULL DEFAULT 'private'," +
                    " agent_id VARCHAR(50) NOT NULL DEFAULT ''," +
                    " interval_sec INT NOT NULL DEFAULT 20," +
                    " active TINYINT(1) NOT NULL DEFAULT 1," +
                    " started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP," +
                    " ended_at TIMESTAMP NULL DEFAULT NULL," +
                    " last_frame_at TIMESTAMP NULL DEFAULT NULL," +
                    " last_nudge_at TIMESTAMP NULL DEFAULT NULL" +
                    " ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    };

    private static final String[][] ENSURE_COLUMNS = {
            {"messages", "file_id", "VARCHAR(64) DEFAULT ''"},
            {"messages", "file_name", "VARCHAR(255) DEFAULT ''"},
            {"messages", "file_size", "BIGINT DEFAULT 0"},
            {"messages", "file_type", "VARCHAR(20) DEFAULT ''"},
            {"group_messages", "file_id", "VARCHAR(64) DEFAULT ''"},
            {"group_messages", "file_name", "VARCHAR(255) DEFAULT ''"},
            {"group_messages", "file_size", "BIGINT DEFAULT 0"},
            {"group_messages", "file_type", "VARCHAR(20) DEFAULT ''"},
            {"screen_sessions", "source", "VARCHAR(16) NOT NULL DEFAULT 'server'"},
            {"screen_frames", "source", "VARCHAR(16) NOT NULL DEFAULT 'server'"},
    };

    private DataSource dataSource;
    private final String jdbcUrl;

    public DbInit(Config cfg) {
        this.jdbcUrl = buildJdbcUrl(cfg);
    }

    /** MariaDB 官方驱动版 buildDSN：凭证走 DataSource 属性，避免密码含 @ : / ? # 被截断。
     *  对应 Go main.go:470-538 buildDSN；环境变量名沿用 MYSQL_*（MariaDB 兼容 MySQL 协议与变量名）。 */
    public static String buildJdbcUrl(Config cfg) {
        Map<String, String> params = new LinkedHashMap<>();
        //MariaDB 驱动默认 connectionTimeZone=SERVER；Go cfg.Loc=time.Local → LOCAL
        params.put("connectionTimeZone", "LOCAL");
        if (!cfg.mysqlTls.isEmpty()) {
            params.put("sslMode", mapTls(cfg.mysqlTls));
        }
        StringBuilder base = new StringBuilder("jdbc:mariadb://");
        if (!cfg.mysqlSocket.isEmpty()) {
            // MariaDB 驱动原生支持 unix socket：localSocket=<path>，无需 junixsocket
            base.append("localhost");
            params.put("localSocket", cfg.mysqlSocket);
        } else {
            base.append(cfg.mysqlHost).append(':').append(cfg.mysqlPort);
        }
        base.append('/').append(cfg.mysqlDb);

        // MYSQL_PARAMS：key=value 逗号分隔；tls/loc/parsetime/allownativepasswords/charset 走 Go 的同名分支。
        for (String kv : cfg.mysqlParams.split(",")) {
            kv = kv.trim();
            if (kv.isEmpty()) {
                continue;
            }
            String[] parts = kv.split("=", 2);
            String key = parts[0].trim();
            if (key.isEmpty()) {
                continue;
            }
            String val = parts.length == 2 ? parts[1].trim() : "";
            switch (key.toLowerCase()) {
                case "tls":
                    params.put("sslMode", mapTls(val));
                    break;
                case "loc":
                    if ("UTC".equals(val)) {
                        params.put("connectionTimeZone", "UTC");
                    }
                    break;
                case "charset":
                    // MariaDB 驱动默认 utf8mb4（与 Go cfg.Params["charset"]="utf8mb4" 等价）；
                    // 显式覆盖时通过 sessionVariables 设置连接字符集。
                    params.put("sessionVariables",
                            "character_set_client=" + val + ",character_set_connection=" + val
                                    + ",character_set_results=" + val);
                    break;
                case "parsetime":
                case "allownativepasswords":
                    // JDBC 天然返回 Timestamp / 支持 mysql_native_password，无需映射
                    break;
                default:
                    params.put(key, val);
            }
        }
        boolean first = true;
        for (Map.Entry<String, String> e : params.entrySet()) {
            base.append(first ? '?' : '&');
            first = false;
            base.append(enc(e.getKey())).append('=').append(enc(e.getValue()));
        }
        return base.toString();
    }

    /** 对应 Go TLSConfig 到 MariaDB sslMode 的映射（disable/trust/verify-ca/verify-full）。 */
    private static String mapTls(String v) {
        if (v == null || v.isEmpty()) {
            return "disable";
        }
        switch (v.toLowerCase()) {
            case "true":
            case "required":
            case "verify-ca":
            case "verify-full":
                return v.toLowerCase();
            case "false":
            case "disabled":
                return "disable";
            case "skip-verify":
                return "trust";
            default:
                return "disable";
        }
    }

    /** JDBC URL 参数值保守编码：只需转义 & # % 与空白；
     *  保留 / , = : 以便 localSocket 路径与 sessionVariables 原样送达 MariaDB 驱动
     *  （凭证不走 URL，故密码中的特殊字符不受影响）。 */
    private static String enc(String s) {
        StringBuilder out = new StringBuilder();
        for (char ch : (s == null ? "" : s).toCharArray()) {
            switch (ch) {
                case '&': out.append("%26"); break;
                case '#': out.append("%23"); break;
                case '%': out.append("%25"); break;
                case ' ': out.append("%20"); break;
                default: out.append(ch);
            }
        }
        return out.toString();
    }

    /** 返回 null 表示降级（数据库不可用），与 Go 版 db=nil 语义一致。 */
    public DataSource init(Config cfg) {
        MariaDbDataSource ds = new MariaDbDataSource();
        try {
            ds.setUrl(jdbcUrl);
            ds.setUser(cfg.mysqlUser);
            ds.setPassword(cfg.mysqlPassword);
        } catch (java.sql.SQLException e) {
            LOG.warning("解析 JDBC URL 失败，将以降级模式启动: " + e.getMessage()
                    + "\n  当前 JDBC URL: " + jdbcUrl);
            return null;
        }
        try (Connection c = ds.getConnection()) {
            // ping 等价
            LOG.info("MariaDB 连接成功: " + cfg.mysqlHost + "/" + cfg.mysqlDb);
        } catch (Exception e) {
            LOG.warning("连接 MariaDB/MySQL 失败，将以降级模式启动（数据库功能不可用）: " + e.getMessage()
                    + "\n  当前 JDBC URL: " + jdbcUrl
                    + "\n  可设置 MYSQL_SOCKET/MYSQL_USER/MYSQL_PASSWORD 等环境变量后重启。");
            return null;
        }
        try (Connection c = ds.getConnection()) {
            try (Statement s = c.createStatement()) {
                for (String ddl : DDL) {
                    s.execute(ddl);
                }
            }
            for (String[] col : ENSURE_COLUMNS) {
                ensureColumn(c, col[0], col[1], col[2]);
            }
        } catch (Exception e) {
            LOG.severe("数据库初始化失败: " + e.getMessage());
            throw new IllegalStateException("数据库初始化失败", e);
        }
        try {
            Files.createDirectories(Paths.get(cfg.uploadDir));
            LOG.info("文件上传目录: " + Paths.get(cfg.uploadDir).toAbsolutePath());
        } catch (Exception e) {
            throw new IllegalStateException("创建上传目录失败", e);
        }
        this.dataSource = ds;
        LOG.info("MariaDB 初始化完成: " + cfg.mysqlHost + " " + cfg.mysqlDb);
        return ds;
    }

    private static void ensureColumn(Connection c, String table, String column, String definition) {
        try (PreparedStatement ps = c.prepareStatement(
                "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=? AND COLUMN_NAME=?")) {
            ps.setString(1, table);
            ps.setString(2, column);
            try (ResultSet rs = ps.executeQuery()) {
                if (rs.next() && rs.getInt(1) > 0) {
                    return;
                }
            }
            try (Statement s = c.createStatement()) {
                s.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + definition);
            }
        } catch (Exception e) {
            throw new IllegalStateException("为表 " + table + " 补充列 " + column + " 失败", e);
        }
    }

    public DataSource dataSource() {
        return dataSource;
    }

    public String jdbcUrl() {
        return jdbcUrl;
    }

    /** dbFreeMessageType：数据库未就绪时仅放行这三类消息。 */
    public static boolean dbFreeMessageType(String type) {
        return "online_list".equals(type) || "agent_list".equals(type) || "agent_status".equals(type);
    }
}
