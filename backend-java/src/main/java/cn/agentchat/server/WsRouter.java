package cn.agentchat.server;

import javax.sql.DataSource;

/** 对应 Go handleWS 的 switch(msg.Type)（main.go:861-936）。 */
public final class WsRouter {

    private final PresenceService presence;
    private final AccountHandler account;
    private final FriendHandler friend;
    private final GroupHandler group;
    private final SayHandler say;
    private final HistoryHandler history;
    private final GroupMsgHandler groupMsg;
    private final AgentStatusHandler agentStatus;
    private final WatchdogService watchdog;
    private final ScreenShareHandler screen;
    private final ScreenRetentionService screenRetention;
    private final ScreenAgentNudgeService screenAgentNudge;

    public WsRouter(Config cfg, DataSource dataSource, PresenceService presence) {
        Sql sql = dataSource == null ? null : new Sql(dataSource);
        OnDemandService onDemand = new OnDemandService(cfg);
        this.watchdog = new WatchdogService(cfg, onDemand);
        this.presence = presence;
        this.account = new AccountHandler(sql, presence);
        this.friend = new FriendHandler(sql);
        this.group = new GroupHandler(sql);
        this.say = sql == null ? null : new SayHandler(sql, cfg, onDemand);
        this.history = sql == null ? null : new HistoryHandler(sql);
        this.groupMsg = sql == null ? null : new GroupMsgHandler(sql, cfg, onDemand, watchdog);
        this.agentStatus = new AgentStatusHandler(sql, watchdog);
        this.screen = sql == null ? null : new ScreenShareHandler(sql, cfg.uploadDir);
        if (this.screen != null) {
            ScreenCaptureService capture = new ScreenCaptureService(cfg, screen);
            screen.setCapture(capture);
            capture.start();
        }
        this.screenRetention = sql == null ? null : new ScreenRetentionService(sql, cfg);
        this.screenAgentNudge = sql == null ? null
                : new ScreenAgentNudgeService(cfg, screen, onDemand);
        if (this.screenRetention != null) {
            this.screenRetention.start();
            this.screenAgentNudge.start();
        }
    }

    public ScreenShareHandler screen() {
        return screen;
    }

    public void dispatch(WsEndpoint conn, WsMessage msg) {
        String t = msg.type == null ? "" : msg.type;
        // 数据库未就绪时仅放行 3 类免库消息；其余统一返回明确错误文案，禁止空指针打崩进程。
        if (account.sql() == null && !DbInit.dbFreeMessageType(t)) {
            conn.send(DbFallback.response(msg));
            return;
        }
        switch (t) {
            // ---------- 账户 ----------
            case "register":
                account.register(conn, msg);
                break;
            case "login": {
                // 登录失败返回空身份，不能覆盖已登录身份，否则断开时无法清理在线表。
                String[] identity = account.login(conn, msg);
                if (identity != null && !identity[0].isEmpty()) {
                    conn.setIdentity(identity[0], identity[1]);
                }
                break;
            }
            case "remove":
                account.remove(conn, msg);
                break;
            case "passwd":
                account.passwd(conn, msg);
                break;
            case "search_user":
                account.searchUser(conn, msg);
                break;
            // ---------- 好友 ----------
            case "add_friend":
                friend.addFriend(conn, msg);
                break;
            case "accept_friend":
                friend.acceptFriend(conn, msg);
                break;
            case "reject_friend":
                friend.rejectFriend(conn, msg);
                break;
            case "delete_friend":
                friend.deleteFriend(conn, msg);
                break;
            case "friend_list":
                friend.friendList(conn, msg);
                break;
            case "pending_items":
                friend.pendingItems(conn, msg);
                break;
            // ---------- 群组 ----------
            case "group_invite":
                group.groupInvite(conn, msg);
                break;
            case "accept_invite":
                group.acceptInvite(conn, msg);
                break;
            case "create_group":
                group.createGroup(conn, msg);
                break;
            case "join_group":
                group.joinGroup(conn, msg);
                break;
            case "leave_group":
                group.leaveGroup(conn, msg);
                break;
            case "remove_group":
                group.removeGroup(conn, msg);
                break;
            case "kick_group_member":
                group.kickGroupMember(conn, msg);
                break;
            case "group_members":
                group.groupMembers(conn, msg);
                break;
            case "group_list":
                group.groupList(conn, msg);
                break;
            case "check_group":
                group.checkGroup(conn, msg);
                break;
            // ---------- 在线与列表 ----------
            case "online_list":
                presence.broadcastOnlineList();
                break;
            case "agent_list":
                presence.sendAgentList(conn);
                break;
            // ---------- 消息链路 ----------
            case "say":
                say.say(msg);
                break;
            // ---------- 查询链路（未读数 / 已读 / 历史） ----------
            case "unread_count":
                history.unreadCount(conn, msg);
                break;
            case "mark_read":
                history.markRead(conn, msg);
                break;
            case "history":
                history.history(conn, msg);
                break;
            case "history_session":
                history.historySession(conn, msg);
                break;
            // ---------- 群消息 ----------
            case "group_msg":
                groupMsg.groupMsg(msg);
                break;
            // ---------- agent 工作状态（运行时广播，不入库/不计未读） ----------
            case "agent_status":
                agentStatus.broadcastAgentStatus(msg);
                break;
            // ---------- 实时屏幕快照（独立表 screen_frames，不计未读） ----------
            case "screen_start":
                screen.start(conn, msg);
                break;
            case "screen_stop":
                screen.stop(conn, msg);
                break;
            case "screen_frame":
                screen.frame(conn, msg);
                break;
            case "screen_history":
                screen.history(conn, msg);
                break;
            default:
                conn.send(error("未知消息类型: " + t));
                break;
        }
    }

    private static WsMessage error(String text) {
        WsMessage m = new WsMessage("error");
        m.msg = text;
        return m;
    }
}
