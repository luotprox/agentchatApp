package cn.agentchat.server;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.logging.Logger;

/**
 * 对应 Go main.go:357-459 的 spawnOnDemandWorker / spawnOnDemandPrivateWorker（B 模式按需拉起）。
 * 群聊版与私聊版共用 agents/ondemand_worker.py，通过 --private 区分唤醒链路。
 */
public final class OnDemandService {

    private static final Logger LOG = Logger.getLogger("agentchat.ondemand");

    private final Config cfg;

    public OnDemandService(Config cfg) {
        this.cfg = cfg;
    }

    /** 把 "0.0.0.0:port" / ":port" / "" 规范化为可供 worker 回连的地址，与 Go 一致。 */
    public String connectAddr() {
        String addr = cfg.listenAddr;
        if (addr == null || addr.isEmpty()) {
            addr = "127.0.0.1:8765";
        }
        if (addr.startsWith("0.0.0.0:")) {
            addr = "127.0.0.1:" + addr.substring("0.0.0.0:".length());
        }
        if (addr.startsWith(":")) {
            addr = "127.0.0.1" + addr;
        }
        return addr;
    }

    /**
     * 对应 spawnOnDemandWorker(accountID, groupID, fromID, content, chainPath, chainDepth, chainLimit, msgTime)。
     * 为被 @ 但当前离线的账户拉起一次性群聊 worker。
     */
    public void spawnGroupWorker(String accountId, String groupId, String fromId, String content,
                                 String chainPath, int chainDepth, int chainLimit, String msgTime) {
        Path worker = workerPath();
        if (!Files.exists(worker)) {
            LOG.warning("[ondemand] 找不到 worker 脚本 " + worker);
            return;
        }

        List<String> command = new ArrayList<>();
        command.add(cfg.agentPython);
        command.add(worker.toString());
        command.add(accountId);
        command.add(groupId);
        command.add(fromId);
        command.add(nn(content));
        command.add("--server");
        command.add(connectAddr());
        command.add("--chain-path");
        command.add(nn(chainPath));
        command.add("--chain-depth");
        command.add(Integer.toString(chainDepth));
        command.add("--chain-limit");
        command.add(Integer.toString(chainLimit));
        if (msgTime != null && !msgTime.isEmpty()) {
            command.add("--time");
            command.add(msgTime);
        }

        Path logPath = Paths.get(cfg.agentHome, "ondemand_" + accountId + ".log");
        startWorker(command, logPath, "ondemand-group-reaper-", accountId,
                "[ondemand] 已拉起 agent [" + accountId + "] 处理群 " + groupId + " 的 @",
                "[ondemand] worker 结束 [" + accountId + "]");
    }

    /** 对应 spawnOnDemandPrivateWorker(accountID, fromID, content, msgTime)。 */
    public void spawnPrivateWorker(String accountId, String fromId, String content, String msgTime) {
        Path worker = workerPath();
        if (!Files.exists(worker)) {
            LOG.warning("[ondemand私聊] 找不到 worker 脚本 " + worker);
            return;
        }

        List<String> command = new ArrayList<>();
        command.add(cfg.agentPython);
        command.add(worker.toString());
        command.add(accountId);
        command.add(fromId);
        command.add(nn(content));
        command.add("--private");
        command.add("--server");
        command.add(connectAddr());
        if (msgTime != null && !msgTime.isEmpty()) {
            command.add("--time");
            command.add(msgTime);
        }

        Path logPath = Paths.get(cfg.agentHome, "ondemand_private_" + accountId + ".log");
        startWorker(command, logPath, "ondemand-private-reaper-", accountId,
                "[ondemand私聊] 已拉起 agent [" + accountId + "] 处理来自 " + fromId + " 的私聊",
                "[ondemand私聊] worker 结束 [" + accountId + "]");
    }

    /** 启动子进程并异步回收，防止僵尸进程；stdout/stderr 追加写入日志（O_APPEND 0644）。 */
    private void startWorker(List<String> command, Path logPath, String reaperPrefix,
                             String accountId, String startMsg, String endMsg) {
        String tag = reaperPrefix.startsWith("ondemand-private") ? "[ondemand私聊]" : "[ondemand]";
        ProcessBuilder pb = new ProcessBuilder(command);
        // Go cmd.Env = os.Environ()：继承当前进程环境；O_APPEND 0644 由 appendTo 对齐
        pb.redirectErrorStream(true);
        pb.redirectOutput(ProcessBuilder.Redirect.appendTo(logPath.toFile()));

        Process p;
        try {
            p = pb.start();
        } catch (IOException e) {
            LOG.warning(tag + " 拉起 worker 失败 [" + accountId + "]: " + e.getMessage());
            return;
        }
        // 对应 Go 的 go func(){ cmd.Wait() }()：异步回收子进程，防止僵尸进程
        Thread reaper = new Thread(() -> {
            try {
                p.waitFor();
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            LOG.info(endMsg);
        }, reaperPrefix + accountId);
        reaper.setDaemon(true);
        reaper.start();
        LOG.info(startMsg);
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }

    /** 供单元测试/日志核对：worker 脚本路径。 */
    public Path workerPath() {
        return Paths.get(cfg.agentProject, "agents", "ondemand_worker.py");
    }

}
