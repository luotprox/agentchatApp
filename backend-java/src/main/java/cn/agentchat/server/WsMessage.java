package cn.agentchat.server;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * WebSocket 全协议载体，逐字段对应 Go backend/main.go:65-103 的 Message。
 *
 * 输出不能直接用 Jackson 绑定本类：Go 的 omitempty 对 false/0/""/空 slice 一律省略，
 * 而 @JsonInclude(NON_DEFAULT) 无法正确处理 Success=false 等场景。
 * 因此 toMap() 按 Go struct 声明顺序构造 LinkedHashMap，由 Json.emit 做字节级兼容序列化。
 */
@JsonIgnoreProperties(ignoreUnknown = true)
public class WsMessage {

    // Jackson 反序列化时 JSON 名必须与 Go 的 json tag 一致（snake_case），否则客户端消息字段全部丢失。
    @JsonProperty("type") public String type;          // 唯一不带 omitempty 的字段，即使空也输出
    @JsonProperty("id") public String id;
    @JsonProperty("password") public String password;
    @JsonProperty("new_password") public String newPassword;
    @JsonProperty("old_password") public String oldPassword;
    @JsonProperty("from") public String from;
    @JsonProperty("to") public String to;
    @JsonProperty("content") public String content;
    @JsonProperty("time") public String time;
    @JsonProperty("room") public String room;
    @JsonProperty("success") public boolean success;
    @JsonProperty("msg") public String msg;
    @JsonProperty("users") public List<String> users;
    @JsonProperty("messages") public List<ChatMsg> messages;
    @JsonProperty("limit") public int limit;
    @JsonProperty("target_id") public String targetId;
    @JsonProperty("group_id") public String groupId;
    @JsonProperty("group_name") public String groupName;
    @JsonProperty("keyword") public String keyword;
    @JsonProperty("request_id") public int requestId;
    @JsonProperty("status") public String status;
    @JsonProperty("unread_count") public int unreadCount;
    @JsonProperty("requests") public List<Integer> requests;
    @JsonProperty("from_users") public List<String> fromUsers;
    @JsonProperty("friends") public List<String> friends;
    @JsonProperty("group_ids") public List<String> groupIds;
    @JsonProperty("mentions") public List<String> mentions;
    @JsonProperty("msg_type") public String msgType;
    @JsonProperty("chain_limit") public int chainLimit;
    @JsonProperty("chain_path") public String chainPath;
    @JsonProperty("role") public String role;
    @JsonProperty("file_id") public String fileId;
    @JsonProperty("file_name") public String fileName;
    @JsonProperty("file_size") public long fileSize;
    @JsonProperty("file_url") public String fileUrl;
    @JsonProperty("file_type") public String fileType;
    // 实时屏幕快照（独立表 screen_frames / screen_sessions）
    @JsonProperty("share_id") public String shareId;
    @JsonProperty("frame_id") public int frameId;
    @JsonProperty("width") public int width;
    @JsonProperty("height") public int height;
    @JsonProperty("interval_sec") public int intervalSec;
    @JsonProperty("agent_id") public String agentId;
    @JsonProperty("target_type") public String targetType;
    @JsonProperty("source") public String source;

    public WsMessage() {
    }

    public WsMessage(String type) {
        this.type = type;
    }

    /** 按 Go struct 字段顺序构造输出 map，精确复刻 omitempty。 */
    public Map<String, Object> toMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("type", type == null ? "" : type);
        Json.putIfPresent(m, "id", id);
        Json.putIfPresent(m, "password", password);
        Json.putIfPresent(m, "new_password", newPassword);
        Json.putIfPresent(m, "old_password", oldPassword);
        Json.putIfPresent(m, "from", from);
        Json.putIfPresent(m, "to", to);
        Json.putIfPresent(m, "content", content);
        Json.putIfPresent(m, "time", time);
        Json.putIfPresent(m, "room", room);
        if (success) {
            m.put("success", true); // omitempty：false 必须省略
        }
        Json.putIfPresent(m, "msg", msg);
        Json.putIfPresent(m, "users", users);
        if (messages != null && !messages.isEmpty()) {
            java.util.List<Map<String, Object>> list = new java.util.ArrayList<>(messages.size());
            for (ChatMsg c : messages) {
                list.add(c == null ? null : c.toMap());
            }
            m.put("messages", list);
        }
        Json.putIfPresent(m, "limit", limit);
        Json.putIfPresent(m, "target_id", targetId);
        Json.putIfPresent(m, "group_id", groupId);
        Json.putIfPresent(m, "group_name", groupName);
        Json.putIfPresent(m, "keyword", keyword);
        Json.putIfPresent(m, "request_id", requestId);
        Json.putIfPresent(m, "status", status);
        Json.putIfPresent(m, "unread_count", unreadCount);
        Json.putIfPresent(m, "requests", requests);
        Json.putIfPresent(m, "from_users", fromUsers);
        Json.putIfPresent(m, "friends", friends);
        Json.putIfPresent(m, "group_ids", groupIds);
        Json.putIfPresent(m, "mentions", mentions);
        Json.putIfPresent(m, "msg_type", msgType);
        Json.putIfPresent(m, "chain_limit", chainLimit);
        Json.putIfPresent(m, "chain_path", chainPath);
        Json.putIfPresent(m, "role", role);
        Json.putIfPresent(m, "file_id", fileId);
        Json.putIfPresent(m, "file_name", fileName);
        Json.putIfPresent(m, "file_size", fileSize);
        Json.putIfPresent(m, "file_url", fileUrl);
        Json.putIfPresent(m, "file_type", fileType);
        Json.putIfPresent(m, "share_id", shareId);
        if (frameId > 0) m.put("frame_id", frameId);
        if (width > 0) m.put("width", width);
        if (height > 0) m.put("height", height);
        if (intervalSec > 0) m.put("interval_sec", intervalSec);
        Json.putIfPresent(m, "agent_id", agentId);
        Json.putIfPresent(m, "target_type", targetType);
        Json.putIfPresent(m, "source", source);
        return m;
    }

    public String toJson() {
        return Json.write(this.toMap());
    }

    /** 常用响应构造器。 */
    public static WsMessage of(String type) {
        return new WsMessage(type);
    }
}
