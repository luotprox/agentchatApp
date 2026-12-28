package cn.agentchat.server;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Set;
import java.util.concurrent.AbstractExecutorService;
import java.util.concurrent.Callable;
import java.util.concurrent.Delayed;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import static org.junit.jupiter.api.Assertions.*;

/** 阶段 4：@ 解析/防环、ondemand 群聊 worker 与长对话看门狗状态机。 */
class WatchdogAndOndemandTest {

    @TempDir Path temp;

    // ---------- @ 解析与防环（对齐 Go chain_test.go / mentionedAccounts） ----------

    @Test
    void mentionedAccountsAsciiPrefixWinsOverChineseBody() {
        Set<String> got = MentionParser.mentionedAccounts("@opencode你好 @hermes，@opencode 再来 @小助手请帮忙");
        assertEquals(Arrays.asList("opencode", "hermes", "小助手请帮忙"), new ArrayList<>(got));
    }

    @Test
    void mentionedAccountsPunctuationAndDedup() {
        Set<String> got = MentionParser.mentionedAccounts("@a_b.c-1,@a_b.c-1  @!x  @");
        assertEquals(Arrays.asList("a_b.c-1"), new ArrayList<>(got));
    }

    @Test
    void cleanMentionTokenRules() {
        assertEquals("opencode", MentionParser.cleanMentionToken("opencode你好"));
        assertEquals("中文账户名", MentionParser.cleanMentionToken("中文账户名"));
        assertEquals("a-1.b_2", MentionParser.cleanMentionToken("a-1.b_2"));
    }

    @Test
    void chainRevisitAllowedMatchesGoCases() {
        assertTrue(MentionParser.chainRevisitAllowed("hermes", "opencode", "opencode"));
        assertTrue(MentionParser.chainRevisitAllowed("opencode", "opencode,grok", "grok"));
        assertTrue(MentionParser.chainRevisitAllowed("grok", "opencode,grok", "opencode"));
        assertFalse(MentionParser.chainRevisitAllowed("grok", "opencode,grok,hermes", "hermes"));
        assertFalse(MentionParser.chainRevisitAllowed("alice", "alice", "human"));
        assertTrue(MentionParser.chainPathHas(" opencode , grok ", "grok"));
    }

    @Test
    void parseChainDepthAndFirstChainAccount() {
        assertEquals(3, MentionParser.parseChainDepth("chain:3"));
        assertEquals(0, MentionParser.parseChainDepth("chain:"));
        assertEquals(0, MentionParser.parseChainDepth("chain:-1"));
        assertEquals(0, MentionParser.parseChainDepth("chain:abc"));
        assertEquals(0, MentionParser.parseChainDepth("text"));
        assertEquals(" opencode ", MentionParser.firstChainAccount(", opencode ,grok")); // Go firstChainAccount 不 trim
        assertEquals("", MentionParser.firstChainAccount(""));
    }

    // ---------- ondemand 群聊 worker 参数与日志 ----------

    @Test
    void spawnGroupWorkerCommandAndLogPathMatchGo() throws Exception {
        Path home = temp.resolve("home");
        Files.createDirectories(home);
        Path project = temp.resolve("project");
        Files.createDirectories(project.resolve("agents"));
        Files.writeString(project.resolve("agents").resolve("ondemand_worker.py"), "# stub\n");
        Path capture = temp.resolve("argv.txt");
        String fakePython = fakePythonScript(capture);
        Config cfg = Config.forTest(home.toString(), project.toString(), fakePython, "0.0.0.0:18765");
        OnDemandService svc = new OnDemandService(cfg);

        svc.spawnGroupWorker("hermes", "mygroup", "alice", "@hermes 你好",
                "opencode,hermes", 2, 6, "2026-12-28 09:00:00");

        List<String> argv = awaitLines(capture, 15);
        assertEquals(Arrays.asList(
                project.resolve("agents").resolve("ondemand_worker.py").toString(),
                "hermes", "mygroup", "alice", "@hermes 你好",
                "--server", "127.0.0.1:18765",
                "--chain-path", "opencode,hermes",
                "--chain-depth", "2",
                "--chain-limit", "6",
                "--time", "2026-12-28 09:00:00"), argv);
        assertTrue(Files.exists(home.resolve("ondemand_hermes.log")));
    }

    @Test
    void groupMsgOndemandBranchHonorsModeOnlineSelfAndBinding() throws Exception {
        Path home = temp.resolve("home");
        Files.createDirectories(home);
        Path project = temp.resolve("project");
        Files.createDirectories(project.resolve("agents"));
        Files.writeString(project.resolve("agents").resolve("ondemand_worker.py"), "# stub\n");
        Files.writeString(home.resolve("wake_mode.json"), "{\"version\":1,\"mode\":\"ondemand\"}");
        // extra 无本地绑定：既验证 mentions 合并，也验证无绑定跳过；同时避免多 worker 争写同一捕获文件
        Files.writeString(home.resolve("bindings.json"),
                "{\"bindings\":[{\"account_id\":\"hermes\"},{\"account_id\":\"opencode\"}]}");
        Path capture = temp.resolve("argv.txt");
        Config cfg = Config.forTest(home.toString(), project.toString(), fakePythonScript(capture), "127.0.0.1:18765");
        OnDemandService onDemand = new OnDemandService(cfg);
        WatchdogService watchdog = new WatchdogService(cfg, onDemand, new ManualScheduler());
        GroupMsgHandler handler = new GroupMsgHandler(null, cfg, onDemand, watchdog);

        // 在线的 opencode 与发送者自己不应被拉起；@ 正文与 mentions 合并，chain_depth 从 msg_type 解析
        WsEndpoint online = new CapturingEndpoint();
        ServerState.get().clients.put("opencode", online);
        try {
            WsMessage msg = new WsMessage("group_msg");
            msg.from = "alice";
            msg.groupId = "mygroup";
            msg.content = "@opencode你好 @hermes 继续 @alice";
            msg.mentions = Arrays.asList("extra");
            msg.msgType = "chain:3";
            msg.chainLimit = 8;
            handler.maybeSpawnOnDemand(msg, "mygroup", "alice", "chain:3", "2026-12-28 09:00:00");

            List<String> argv = awaitLines(capture, 15);
            assertEquals("hermes", argv.get(1));
            assertEquals("mygroup", argv.get(2));
            assertEquals("alice", argv.get(3));
            assertEquals("@opencode你好 @hermes 继续 @alice", argv.get(4));
            assertEquals("3", argv.get(10));  // --chain-depth 的值
            assertEquals("8", argv.get(12));  // --chain-limit 的值
        } finally {
            ServerState.get().clients.remove("opencode", online);
            watchdog.shutdown();
        }

        // daemon 模式跳过 ondemand 拉起
        Files.writeString(home.resolve("wake_mode.json"), "{\"version\":1,\"mode\":\"daemon\"}");
        assertTrue(Files.exists(capture));
        Files.delete(capture);
        handler.maybeSpawnOnDemand(msgOf("@hermes"), "mygroup", "alice", "text", "2026-12-28 09:00:00");
        assertFalse(Files.exists(capture));
    }

    // ---------- 看门狗状态机（对齐 Go watchdog_test.go） ----------

    @Test
    void watchdogRuleOneHumanMessageStopsRound() {
        ManualScheduler scheduler = new ManualScheduler();
        WatchdogService wd = newWatchdog(scheduler);
        WatchdogService.GroupWatch w = wd.getWatch("g1");
        synchronized (w.lock) {
            w.lastIsAgent = true;
            w.hops = 3;
        }
        WsMessage human = msgOf("你好");
        human.groupId = "g1";
        human.from = "1";
        human.role = "";
        human.chainLimit = 6;
        wd.onGroupMessage(human, "1");

        synchronized (w.lock) {
            assertFalse(w.lastIsAgent);
            assertEquals(0, w.hops);
            assertNull(w.timer);
        }
        wd.shutdown();
    }

    @Test
    void watchdogRuleThreeSchedulesOnlyWhenAgentHasNoMentionAndBelowLimit() {
        ManualScheduler scheduler = new ManualScheduler();
        WatchdogService wd = newWatchdog(scheduler);

        WsMessage agent = msgOf("收到");
        agent.groupId = "g1";
        agent.from = "opencode";
        agent.role = "agent";
        agent.chainLimit = 6;
        agent.chainPath = "opencode";
        wd.onGroupMessage(agent, "opencode");
        WatchdogService.GroupWatch w = wd.getWatch("g1");
        synchronized (w.lock) {
            assertTrue(w.lastIsAgent);
            assertEquals(1, w.hops);
            assertNotNull(w.timer);
            assertEquals("opencode", w.coordinator);
        }
        assertEquals(10_000L, scheduler.delays.get(0)); // 默认 10s

        // agent 有 @ 下一个 -> 不排定
        WsMessage withMention = msgOf("@bob 继续");
        withMention.groupId = "g2";
        withMention.role = "agent";
        withMention.mentions = Arrays.asList("bob");
        withMention.chainLimit = 6;
        wd.onGroupMessage(withMention, "alice");
        synchronized (wd.getWatch("g2").lock) {
            assertNull(wd.getWatch("g2").timer);
        }

        // 跳数达到上限 -> 不排定
        WsMessage atLimit = msgOf("做完了");
        atLimit.groupId = "g3";
        atLimit.role = "agent";
        atLimit.chainLimit = 6;
        atLimit.chainPath = "opencode,grok";
        wd.onGroupMessage(atLimit, "opencode");
        wd.onGroupMessage(atLimit, "grok"); // hops=2
        synchronized (wd.getWatch("g3").lock) {
            wd.getWatch("g3").hops = 5;
        }
        wd.onGroupMessage(atLimit, "grok");
        synchronized (wd.getWatch("g3").lock) {
            assertNull(wd.getWatch("g3").timer);
        }
        wd.shutdown();
    }

    @Test
    void watchdogThinkingCancelsTimerAndDoneClearsThinking() throws Exception {
        Path home = temp.resolve("home");
        Files.createDirectories(home);
        Path project = temp.resolve("project");
        Files.createDirectories(project.resolve("agents"));
        Files.writeString(project.resolve("agents").resolve("ondemand_worker.py"), "# stub\n");
        Files.writeString(home.resolve("bindings.json"), "{\"bindings\":[{\"account_id\":\"hermes\"}]}");
        Path capture = temp.resolve("argv_thinking.txt");
        Config cfg = Config.forTest(home.toString(), project.toString(), fakePythonScript(capture), "127.0.0.1:18765");
        ManualScheduler scheduler = new ManualScheduler();
        WatchdogService wd = new WatchdogService(cfg, new OnDemandService(cfg), scheduler);
        WsMessage agent = msgOf("我来完成");
        agent.groupId = "g4";
        agent.from = "hermes";
        agent.role = "agent";
        agent.chainLimit = 6;
        agent.chainPath = "hermes";
        wd.onGroupMessage(agent, "hermes");
        assertNotNull(wd.getWatch("g4").timer);

        // 通过 AgentStatusHandler 联动：新的 thinking 取消待续接
        AgentStatusHandler status = new AgentStatusHandler(null, wd);
        WsMessage st = new WsMessage("agent_status");
        st.groupId = "g4";
        st.from = "opencode";
        st.status = "thinking";
        status.broadcastAgentStatus(st);
        synchronized (wd.getWatch("g4").lock) {
            assertNull(wd.getWatch("g4").timer);
            assertTrue(wd.getWatch("g4").thinking.contains("opencode"));
        }

        // 旧定时器即使被执行也因 gen 变化而失效，不会拉起 worker
        scheduler.triggerAll();
        assertFalse(Files.exists(capture));

        st.status = "done";
        status.broadcastAgentStatus(st);
        synchronized (wd.getWatch("g4").lock) {
            assertFalse(wd.getWatch("g4").thinking.contains("opencode"));
        }
        wd.shutdown();
    }

    @Test
    void watchdogFireSendsNudgeToOnlineAgent() throws Exception {
        Path home = temp.resolve("home");
        Files.createDirectories(home);
        Config cfg = Config.forTest(home.toString(), temp.toString(), "python3", "127.0.0.1:18765");
        ManualScheduler scheduler = new ManualScheduler();
        OnDemandService onDemand = new OnDemandService(cfg);
        WatchdogService wd = new WatchdogService(cfg, onDemand, scheduler);
        CapturingEndpoint ep = new CapturingEndpoint();
        ServerState.get().agentClients.put("grok", ep);
        try {
            WsMessage agent = msgOf("我先记下");
            agent.groupId = "g5";
            agent.from = "grok";
            agent.role = "agent";
            agent.chainLimit = 6;
            agent.chainPath = "opencode,grok";
            wd.onGroupMessage(agent, "grok");
            assertEquals(1, scheduler.tasks.size());
            scheduler.triggerAll();

            assertNotNull(ep.last);
            WsMessage nudge = Json.readMessage(ep.last);
            assertEquals("group_msg", nudge.type);
            assertEquals("opencode", nudge.from);
            assertEquals("g5", nudge.groupId);
            assertEquals("g5", nudge.room);
            assertEquals("g5", nudge.to);
            assertEquals(Arrays.asList("grok"), nudge.mentions);
            assertEquals("chain:1", nudge.msgType);
            assertEquals(6, nudge.chainLimit);
            assertNull(nudge.chainPath); // 空串按 omitempty 省略
            assertTrue(nudge.content.startsWith("【续接提醒·第 2 跳】你上一条回复没有 @ 下一个接手人，"));
            // 字段顺序按 Go struct
            assertTrue(ep.last.startsWith("{\"type\":\"group_msg\",\"from\":\"opencode\",\"to\":\"g5\",\"content\":\"【续接提醒"));
        } finally {
            ServerState.get().agentClients.remove("grok", ep);
            wd.shutdown();
        }
    }

    @Test
    void watchdogFireSpawnsGroupWorkerForOfflineBoundAgent() throws Exception {
        Path home = temp.resolve("home");
        Files.createDirectories(home);
        Path project = temp.resolve("project");
        Files.createDirectories(project.resolve("agents"));
        Files.writeString(project.resolve("agents").resolve("ondemand_worker.py"), "# stub\n");
        Files.writeString(home.resolve("bindings.json"), "{\"bindings\":[{\"account_id\":\"grok\"}]}");
        Path capture = temp.resolve("argv.txt");
        Config cfg = Config.forTest(home.toString(), project.toString(), fakePythonScript(capture), "127.0.0.1:18765");
        ManualScheduler scheduler = new ManualScheduler();
        OnDemandService onDemand = new OnDemandService(cfg);
        WatchdogService wd = new WatchdogService(cfg, onDemand, scheduler);

        WsMessage agent = msgOf("我来做");
        agent.groupId = "g6";
        agent.from = "grok";
        agent.role = "agent";
        agent.chainLimit = 6;
        wd.onGroupMessage(agent, "grok"); // 无 chain_path -> coordinator 为空 -> from=system
        scheduler.triggerAll();

        List<String> argv = awaitLines(capture, 13);
        assertEquals(project.resolve("agents").resolve("ondemand_worker.py").toString(), argv.get(0));
        assertEquals("grok", argv.get(1));
        assertEquals("g6", argv.get(2));
        assertEquals("system", argv.get(3));
        assertTrue(argv.get(4).startsWith("【续接提醒·第 2 跳】"));
        assertEquals("--server", argv.get(5));
        assertEquals("127.0.0.1:18765", argv.get(6));
        assertEquals("--chain-path", argv.get(7));
        assertEquals("", argv.get(8));
        assertEquals("--chain-depth", argv.get(9));
        assertEquals("1", argv.get(10));
        assertEquals("--chain-limit", argv.get(11));
        assertEquals("6", argv.get(12));
        wd.shutdown();
    }

    // ---------- 辅助 ----------

    private WatchdogService newWatchdog(ManualScheduler scheduler) {
        Config cfg = Config.forTest(temp.resolve("home").toString(), temp.toString(), "python3", "127.0.0.1:18765");
        return new WatchdogService(cfg, new OnDemandService(cfg), scheduler);
    }

    private static WsMessage msgOf(String content) {
        WsMessage m = new WsMessage("group_msg");
        m.content = content;
        return m;
    }

    /** 假 python 脚本：把 argv 逐行写入 capture 文件（绕过 stdout 重定向）。 */
    private static String fakePythonScript(Path capture) throws IOException {
        Path script = capture.resolveSibling("fake_python.sh");
        String q = capture.toString().replace("'", "'\\''");
        String body = "#!/bin/sh\nprintf '%s\\n' \"$@\" > '" + q + ".tmp'\nmv '" + q + ".tmp' '" + q + "'\n";
        Files.writeString(script, body, StandardCharsets.UTF_8);
        script.toFile().setExecutable(true);
        return script.toString();
    }

    private static List<String> awaitLines(Path capture, int expected) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        List<String> lines = new ArrayList<>();
        while (System.nanoTime() < deadline) {
            if (Files.exists(capture)) {
                lines = Files.readAllLines(capture, StandardCharsets.UTF_8);
                if (lines.size() >= expected) {
                    return lines;
                }
            }
            Thread.sleep(20);
        }
        fail("等待子进程 argv 超时，当前行数 " + lines.size() + " 期望 " + expected + "：" + lines);
        return lines;
    }

    /** 捕获续接提醒文本（覆盖 WsEndpoint.sendRaw）。 */
    static final class CapturingEndpoint extends WsEndpoint {
        String last;
        CapturingEndpoint() { super(null, null); }
        @Override public void sendRaw(String json) { last = json; }
        @Override public boolean isOpen() { return true; }
    }

    /** 可控调度器：记录定时任务并由测试手动触发，避免依赖真实环境变量与等待。 */
    static final class ManualScheduler extends AbstractExecutorService implements ScheduledExecutorService {
        final List<Runnable> tasks = new ArrayList<>();
        final List<Long> delays = new ArrayList<>();

        void triggerAll() {
            List<Runnable> copy = new ArrayList<>(tasks);
            tasks.clear();
            for (Runnable r : copy) {
                r.run();
            }
        }

        @Override public ScheduledFuture<?> schedule(Runnable command, long delay, TimeUnit unit) {
            tasks.add(command);
            delays.add(unit.toMillis(delay));
            return new NoopFuture<>();
        }
        @Override public <V> ScheduledFuture<V> schedule(Callable<V> callable, long delay, TimeUnit unit) {
            throw new UnsupportedOperationException();
        }
        @Override public ScheduledFuture<?> scheduleAtFixedRate(Runnable c, long i, long p, TimeUnit u) {
            throw new UnsupportedOperationException();
        }
        @Override public ScheduledFuture<?> scheduleWithFixedDelay(Runnable c, long i, long d, TimeUnit u) {
            throw new UnsupportedOperationException();
        }
        @Override public void shutdown() { tasks.clear(); }
        @Override public List<Runnable> shutdownNow() { tasks.clear(); return List.of(); }
        @Override public boolean isShutdown() { return false; }
        @Override public boolean isTerminated() { return false; }
        @Override public boolean awaitTermination(long t, TimeUnit u) { return true; }
        @Override public void execute(Runnable command) { command.run(); }
    }

    static final class NoopFuture<T> implements ScheduledFuture<T> {
        private boolean cancelled;
        @Override public long getDelay(TimeUnit unit) { return 0; }
        @Override public int compareTo(Delayed o) { return 0; }
        @Override public boolean cancel(boolean mayInterruptIfRunning) { cancelled = true; return true; }
        @Override public boolean isCancelled() { return cancelled; }
        @Override public boolean isDone() { return cancelled; }
        @Override public T get() throws InterruptedException, ExecutionException { return null; }
        @Override public T get(long timeout, TimeUnit unit)
                throws InterruptedException, ExecutionException, TimeoutException { return null; }
    }
}
