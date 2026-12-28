package cn.agentchat.server;

import java.util.Map;

/** 对应 Go main.go:755-822：数据库不可用时的统一错误响应，避免客户端等待 *_result 超时。 */
public final class DbFallback {

    private static final Map<String, String> RESULT_TYPE = Map.ofEntries(
            Map.entry("register", "register_result"),
            Map.entry("login", "login_result"),
            Map.entry("remove", "remove_result"),
            Map.entry("passwd", "passwd_result"),
            Map.entry("search_user", "search_result"),
            Map.entry("add_friend", "add_friend_result"),
            Map.entry("accept_friend", "accept_friend_result"),
            Map.entry("friend_list", "friend_list_result"),
            Map.entry("pending_items", "pending_items_result"),
            Map.entry("reject_friend", "reject_friend_result"),
            Map.entry("group_invite", "group_invite_result"),
            Map.entry("accept_invite", "accept_invite_result"),
            Map.entry("delete_friend", "delete_friend_result"),
            Map.entry("leave_group", "leave_group_result"),
            Map.entry("group_members", "group_members_result"),
            Map.entry("check_group", "check_group_result"),
            Map.entry("remove_group", "remove_group_result"),
            Map.entry("kick_group_member", "kick_group_member_result"),
            Map.entry("create_group", "create_group_result"),
            Map.entry("join_group", "join_group_result"),
            Map.entry("group_list", "group_list_result"),
            Map.entry("history", "history"),
            Map.entry("unread_count", "unread_count_result"),
            Map.entry("mark_read", "mark_read_result"),
            Map.entry("history_session", "history_session_result")
    );

    private DbFallback() {
    }

    public static WsMessage response(WsMessage request) {
        WsMessage r = new WsMessage(RESULT_TYPE.getOrDefault(request.type, "error"));
        // Success 保持 false：omitempty 会把它省略，与 Go 一致
        r.msg = DbInit.DB_UNAVAILABLE_MSG;
        return r;
    }
}
