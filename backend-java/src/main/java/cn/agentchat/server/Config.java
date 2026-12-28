package cn.agentchat.server;

import com.fasterxml.jackson.databind.JsonNode;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

/** 对应 Go main.go:125-247 的环境配置、唤醒模式与本机绑定判断。 */
public final class Config {

    public final String agentHome;
    public final String agentProject;
    public final String agentPython;
    public final String uploadDir;
    public String listenAddr;

    public final String mysqlHost;
    public final String mysqlPort;
    public final String mysqlUser;
    public final String mysqlPassword;
    public final String mysqlDb;
    public final String mysqlSocket;
    public final String mysqlParams;
    public final String mysqlTls;
    public final boolean dbFallback;

    private Config(Builder b) {
        this.agentHome = b.agentHome;
        this.agentProject = b.agentProject;
        this.agentPython = b.agentPython;
        this.uploadDir = b.uploadDir;
        this.listenAddr = b.listenAddr;
        this.mysqlHost = b.mysqlHost != null ? b.mysqlHost : getEnv("MYSQL_HOST", "localhost");
        this.mysqlPort = b.mysqlPort != null ? b.mysqlPort : getEnv("MYSQL_PORT", "3306");
        this.mysqlUser = b.mysqlUser != null ? b.mysqlUser : getEnv("MYSQL_USER", "agentchat");
        this.mysqlPassword = b.mysqlPassword != null ? b.mysqlPassword : getEnvAllowEmpty("MYSQL_PASSWORD", "agentchat");
        this.mysqlDb = b.mysqlDb != null ? b.mysqlDb : getEnv("MYSQL_DB", "agentchat");
        this.mysqlSocket = b.mysqlSocket != null ? b.mysqlSocket.trim() : getEnv("MYSQL_SOCKET", "").trim();
        this.mysqlParams = b.mysqlParams != null ? b.mysqlParams : getEnv("MYSQL_PARAMS", "");
        this.mysqlTls = b.mysqlTls != null ? b.mysqlTls.trim() : getEnv("MYSQL_TLS", "").trim();
        this.dbFallback = "1".equals(getEnv("AGENTCHAT_DB_FALLBACK", ""));
    }

    private static final class Builder {
        String agentHome;
        String agentProject;
        String agentPython;
        String uploadDir;
        String listenAddr;
        String mysqlHost;
        String mysqlPort;
        String mysqlUser;
        String mysqlPassword;
        String mysqlDb;
        String mysqlSocket;
        String mysqlParams;
        String mysqlTls;
    }

    /** getEnv：显式空串视为未设置，回退默认值。 */
    public static String getEnv(String key, String def) {
        String v = System.getenv(key);
        return (v != null && !v.isEmpty()) ? v : def;
    }

    /** getEnvAllowEmpty：显式设置为空串也返回空串（unix_socket 认证下密码必须能为空）。 */
    public static String getEnvAllowEmpty(String key, String def) {
        String v = System.getenv(key);
        return v != null ? v : def;
    }

    public static String homeDir() {
        String h = getEnv("HOME", "");
        if (!h.isEmpty()) {
            return h;
        }
        return System.getProperty("user.home");
    }

    /** 对应 resolveAgentPython：显式 AGENTCHAT_PYTHON > AGENTCHAT_VENV > <HOME>/venv > PATH python3。 */
    private static String resolveAgentPython(String agentHome) {
        String explicit = getEnv("AGENTCHAT_PYTHON", "").trim();
        if (!explicit.isEmpty()) {
            if (Files.exists(Paths.get(explicit)) || which(explicit) != null) {
                return explicit;
            }
        }
        String venv = getEnv("AGENTCHAT_VENV", "");
        String firstCandidate = "";
        if (!venv.isEmpty()) {
            firstCandidate = Paths.get(venv, "bin", "python3").toString();
            if (Files.exists(Paths.get(firstCandidate))) {
                return firstCandidate;
            }
        }
        if (!agentHome.isEmpty()) {
            String p = Paths.get(agentHome, "venv", "bin", "python3").toString();
            if (firstCandidate.isEmpty()) {
                firstCandidate = p;
            }
            if (Files.exists(Paths.get(p))) {
                return p;
            }
        }
        String looked = which("python3");
        if (looked != null) {
            return looked;
        }
        return firstCandidate.isEmpty() ? "python3" : firstCandidate;
    }

    private static String which(String cmd) {
        String path = System.getenv("PATH");
        if (path == null) {
            return null;
        }
        for (String dir : path.split(java.io.File.pathSeparator)) {
            Path p = Paths.get(dir, cmd);
            if (Files.isExecutable(p)) {
                return p.toString();
            }
        }
        return null;
    }

    /** 默认项目根 = jar 所在目录的上一级（backend-java/target -> backend-java），可由 AGENTCHAT_PROJECT 覆盖。 */
    private static String defaultProjectRoot() {
        try {
            Path codeSource = Paths.get(Config.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            Path dir = codeSource.toAbsolutePath();
            if (Files.isRegularFile(dir)) {
                dir = dir.getParent();
            }
            // 打包布局：项目根/backend-java/target/xxx.jar -> 项目根
            if (dir.getFileName() != null && dir.getFileName().toString().equals("target")) {
                return dir.getParent().getParent().toString();
            }
            return dir.getParent().toString();
        } catch (Exception ignored) {
            return ".";
        }
    }

    /** 包可见测试构造器：隔离 AGENTCHAT_HOME / PROJECT / PYTHON / LISTEN，不依赖进程环境变量。 */
    static Config forTest(String agentHome, String agentProject, String agentPython, String listenAddr) {
        Builder b = new Builder();
        b.agentHome = agentHome;
        b.agentProject = agentProject;
        b.agentPython = agentPython;
        b.uploadDir = Paths.get(agentHome, "uploads").toString();
        b.listenAddr = listenAddr;
        return new Config(b);
    }

    /** 包可见测试构造器：额外隔离 MYSQL_* 环境变量，用于 JDBC URL 契约测试。 */
    static Config forTest(String agentHome, String host, String port, String db,
                          String socket, String tls, String params) {
        Builder b = new Builder();
        b.agentHome = agentHome;
        b.agentProject = agentHome;
        b.agentPython = "python3";
        b.uploadDir = Paths.get(agentHome, "uploads").toString();
        b.listenAddr = "127.0.0.1:18765";
        b.mysqlHost = host;
        b.mysqlPort = port;
        b.mysqlDb = db;
        b.mysqlSocket = socket;
        b.mysqlTls = tls;
        b.mysqlParams = params;
        return new Config(b);
    }

    public static Config fromEnv(String[] args) {
        Builder b = new Builder();
        b.agentHome = getEnv("AGENTCHAT_HOME", Paths.get(homeDir(), ".config", "agentchat").toString());
        b.agentProject = getEnv("AGENTCHAT_PROJECT", defaultProjectRoot());
        b.agentPython = resolveAgentPython(b.agentHome);
        b.uploadDir = getEnv("UPLOAD_DIR", Paths.get(b.agentHome, "uploads").toString());
        // 与 Go main() 一致：默认 0.0.0.0:8765，首个命令行参数可覆盖；
        // 迁移期隔离用：AGENTCHAT_LISTEN（systemd 模板同名环境变量）优先。
        b.listenAddr = getEnv("AGENTCHAT_LISTEN", args.length > 0 ? args[0] : "0.0.0.0:8765");
        return new Config(b);
    }

    /** readWakeMode：非法/异常一律回退 ondemand。 */
    public String readWakeMode() {
        try {
            JsonNode v = Json.read(Files.readString(Paths.get(agentHome, "wake_mode.json")), JsonNode.class);
            String mode = v.path("mode").asText("");
            return ("ondemand".equals(mode) || "daemon".equals(mode)) ? mode : "ondemand";
        } catch (Exception e) {
            return "ondemand";
        }
    }

    /** hasLocalBinding：bindings[].account_id 中是否存在该账户。 */
    public boolean hasLocalBinding(String accountId) {
        if (accountId == null || accountId.isEmpty()) {
            return false;
        }
        try {
            JsonNode v = Json.read(Files.readString(Paths.get(agentHome, "bindings.json")), JsonNode.class);
            JsonNode arr = v.path("bindings");
            if (!arr.isArray()) {
                return false;
            }
            for (JsonNode b : arr) {
                if (accountId.equals(b.path("account_id").asText())) {
                    return true;
                }
            }
        } catch (Exception ignored) {
            return false;
        }
        return false;
    }

    /** 把 "host:port" / ":port" / "0.0.0.0:port" 解析为 Jetty 监听地址与端口。 */
    public String host() {
        String addr = listenAddr;
        int i = addr.lastIndexOf(':');
        if (i < 0) {
            return "0.0.0.0";
        }
        String h = addr.substring(0, i);
        if (h.isEmpty() || "0.0.0.0".equals(h)) {
            return "0.0.0.0";
        }
        return h;
    }

    public int port() {
        int i = listenAddr.lastIndexOf(':');
        if (i < 0) {
            return 8765;
        }
        try {
            return Integer.parseInt(listenAddr.substring(i + 1));
        } catch (NumberFormatException e) {
            return 8765;
        }
    }
}
