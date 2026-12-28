package cn.agentchat.server;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.logging.Logger;

/**
 * 对应 Go backend/watchdog.go（254 行）的长对话看门狗状态机。
 *
 * 规则：
 *  1. 上一句由人类用户发出 -> 停止上一轮（取消待触发的续接）；
 *  2. 人类 @ 某 agent -> 该 agent 照常开启新一轮（现有唤醒链路，不干预）；
 *  3. 上一句由 agent 发出、且它没有 @ 下一个用户、且当前没有 agent 处于 thinking
 *     -> 超过延迟（默认 10 秒）后，由"说出上一句的那个 agent"继续操作，并提醒它 @ 下一个 agent；
 *        续接受 chain_limit 封顶。
 *
 * AGENTCHAT_WATCHDOG=0 关闭；AGENTCHAT_WATCHDOG_DELAY_MS / AGENTCHAT_WATCHDOG_DELAY 覆盖延迟。
 */
public final class WatchdogService {

    private static final Logger LOG = Logger.getLogger("agentchat.watchdog");
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final int DEFAULT_LIMIT = 6;

    private final Config cfg;
    private final OnDemandService onDemand;
    private final ServerState state = ServerState.get();
    private final ScheduledExecutorService scheduler;
    private final ConcurrentHashMap<String, GroupWatch> watches = new ConcurrentHashMap<>();

    public WatchdogService(Config cfg, OnDemandService onDemand) {
        this(cfg, onDemand, Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "agentchat-watchdog");
            t.setDaemon(true);
            return t;
        }));
    }

    /** 包可见构造：允许测试注入调度器。 */
    WatchdogService(Config cfg, OnDemandService onDemand, ScheduledExecutorService scheduler) {
        this.cfg = cfg;
        this.onDemand = onDemand;
        this.scheduler = scheduler;
    }

    /** 对应 Go watchdogEnabled。 */
    public boolean enabled() {
        return !"0".equals(Config.getEnv("AGENTCHAT_WATCHDOG", "1"));
    }

    /** 对应 Go watchdogDelay：MS 优先，其次秒，默认 10s。 */
    public static Duration delay() {
        String ms = Config.getEnv("AGENTCHAT_WATCHDOG_DELAY_MS", "");
        if (!ms.isEmpty()) {
            Integer n = parsePositiveInt(ms);
            if (n != null) {
                return Duration.ofMillis(n);
            }
        }
        String s = Config.getEnv("AGENTCHAT_WATCHDOG_DELAY", "");
        if (!s.isEmpty()) {
            Integer n = parsePositiveInt(s);
            if (n != null) {
                return Duration.ofSeconds(n);
            }
        }
        return Duration.ofSeconds(10);
    }

    private static Integer parsePositiveInt(String s) {
        try {
            int n = Integer.parseInt(s);
            return n > 0 ? n : null;
        } catch (NumberFormatException e) {
            return null;
        }
    }

    /** 单个群的长对话状态机，对应 Go groupWatch。 */
    static final class GroupWatch {
        final Object lock = new Object();
        String lastFrom = "";
        boolean lastIsAgent;
        int hops;
        int chainLimit = DEFAULT_LIMIT;
        String chainPath = "";
        String coordinator = "";
        ScheduledFuture<?> timer;
        long gen;
        final Set<String> thinking = new HashSet<>();

        void stopTimerLocked() {
            gen++;
            if (timer != null) {
                timer.cancel(false);
                timer = null;
            }
        }
    }

    /** 对应 Go getWatch。 */
    GroupWatch getWatch(String groupId) {
        return watches.computeIfAbsent(groupId, k -> new GroupWatch());
    }

    /** 对应 Go watchdogOnGroupMessage(msg, fromID)。 */
    public void onGroupMessage(WsMessage msg, String fromId) {
        String groupId = nn(msg.groupId);
        if (!enabled() || groupId.isEmpty()) {
            return;
        }
        GroupWatch w = getWatch(groupId);
        synchronized (w.lock) {
            // 任何新消息都使之前的待续接失效。
            w.stopTimerLocked();

            int limit = msg.chainLimit > 0 ? msg.chainLimit : DEFAULT_LIMIT;
            w.chainLimit = limit;
            if (msg.chainPath != null && !msg.chainPath.isEmpty()) {
                w.chainPath = msg.chainPath;
            }
            if (w.coordinator.isEmpty()) {
                w.coordinator = MentionParser.firstChainAccount(msg.chainPath);
            }

            // 规则 1：人类消息 -> 停止上一轮。
            if (!"agent".equals(nn(msg.role))) {
                w.lastIsAgent = false;
                w.lastFrom = "";
                w.hops = 0;
                w.chainPath = "";
                w.coordinator = "";
                return;
            }

            // 规则 3 前置：agent 消息。
            w.lastIsAgent = true;
            w.lastFrom = nn(fromId);
            w.hops++;

            // agent 已 @ 下一个用户 -> 链在客户端正常继续，无需看门狗。
            if (msg.mentions != null && !msg.mentions.isEmpty()) {
                return;
            }

            // agent 没有 @ 下一个：达到跳数上限则彻底停止，不再续接。
            if (w.hops >= w.chainLimit) {
                LOG.info("[长对话] 群 " + groupId + " 已到跳数上限 " + w.chainLimit + "，停止续接");
                return;
            }

            scheduleLocked(w, groupId);
        }
    }

    private void scheduleLocked(GroupWatch w, String groupId) {
        long gen = w.gen;
        Duration d = delay();
        LOG.info("[长对话] 群 " + groupId + " 上一句(" + w.lastFrom + ")未@接力，"
                + d.toMillis() + "ms 后若无人思考则由其继续");
        w.timer = scheduler.schedule(() -> fire(w, groupId, gen), d.toMillis(), TimeUnit.MILLISECONDS);
    }

    /** 对应 Go watchdogOnStatus(groupID, from, status)。 */
    public void onStatus(String groupId, String from, String status) {
        if (!enabled() || groupId == null || groupId.isEmpty() || from == null || from.isEmpty()) {
            return;
        }
        GroupWatch w = getWatch(groupId);
        synchronized (w.lock) {
            if ("thinking".equals(status)) {
                w.thinking.add(from);
                w.stopTimerLocked(); // 有人在思考 -> 中止上一轮的续接倒计时
            } else if ("done".equals(status) || "error".equals(status)) {
                w.thinking.remove(from);
            }
        }
    }

    /** 对应 Go (w *groupWatch).fire。 */
    private void fire(GroupWatch w, String groupId, long gen) {
        String target;
        String coord;
        int limit;
        int depth;
        synchronized (w.lock) {
            if (gen != w.gen || w.timer == null) {
                return; // 已被新消息/新 thinking 取消
            }
            w.timer = null;
            // 规则 3 的三个条件在触发时刻重新校验。
            if (!w.lastIsAgent || w.lastFrom.isEmpty() || !w.thinking.isEmpty()
                    || w.hops >= w.chainLimit) {
                return;
            }
            target = w.lastFrom;
            coord = w.coordinator;
            limit = w.chainLimit;
            depth = w.hops;
        }
        LOG.info("[长对话] 群 " + groupId + " 触发续接：由 " + target
                + " 继续（第 " + (depth + 1) + "/" + limit + " 跳）");
        // 续接提醒的 chain_path 故意留空：目标 agent 本身已在原路径里，若带上会让
        // 客户端 _revisit_allowed 把这条"自己人派活"当成环而挡掉。
        sendWatchdogNudge(groupId, target, coord, "", depth, limit);
    }

    /** 对应 Go sendWatchdogNudge。 */
    void sendWatchdogNudge(String groupId, String target, String coord, String path,
                           int depth, int limit) {
        String content = "【续接提醒·第 " + (depth + 1) + " 跳】你上一条回复没有 @ 下一个接手人，"
                + "当前也没有其他 agent 在处理。请继续推进当前任务，并在回复正文里明确 @ 群成员名单中的下一位接手人，写清要他做什么，"
                + "把任务接力下去；只有当任务确实已全部完成时，才给出最终结论并不 @ 任何人。";
        String from = coord;
        if (from == null || from.isEmpty() || from.equals(target)) {
            from = "system";
        }
        // msg_type 的 chain 深度必须 < chainLimit，depth(=hops) 已由 fire 保证 < limit。
        String msgType = "chain:" + depth;
        String now = LocalDateTime.now().format(TIME_FMT);

        WsEndpoint conn = state.agentClients.get(target);
        if (conn != null) {
            WsMessage out = new WsMessage("group_msg");
            out.from = from;
            out.to = groupId;
            out.groupId = groupId;
            out.room = groupId;
            out.content = content;
            out.mentions = Collections.singletonList(target);
            out.msgType = msgType;
            out.chainLimit = limit;
            out.chainPath = path;
            out.time = now;
            if (!conn.isOpen()) {
                LOG.warning("[长对话] 续接提醒发送失败 [" + target + "]: 连接已关闭");
                conn.close();
            } else {
                conn.sendRaw(out.toJson());
            }
            return;
        }

        // 目标不在线（ondemand 或掉线）：有本地绑定则拉起一次性 worker。
        if (cfg != null && cfg.hasLocalBinding(target) && onDemand != null) {
            onDemand.spawnGroupWorker(target, groupId, from, content, path, depth, limit, now);
        }
    }

    /** 关闭调度器（测试收尾）。 */
    public void shutdown() {
        scheduler.shutdownNow();
        watches.clear();
    }

    private static String nn(String s) {
        return s == null ? "" : s;
    }
}
