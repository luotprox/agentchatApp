package cn.agentchat.server;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 对应 Go backend/main.go:105-117 的 ChatMsg。
 * from/to/content/time/room 五个字段不带 omitempty，即使为空也必须输出。
 */
@JsonIgnoreProperties(ignoreUnknown = true)
public class ChatMsg {

    @JsonProperty("from") public String from;
    @JsonProperty("to") public String to;
    @JsonProperty("content") public String content;
    @JsonProperty("time") public String time;
    @JsonProperty("room") public String room;
    @JsonProperty("msg_type") public String msgType;
    @JsonProperty("file_id") public String fileId;
    @JsonProperty("file_name") public String fileName;
    @JsonProperty("file_size") public long fileSize;
    @JsonProperty("file_url") public String fileUrl;
    @JsonProperty("file_type") public String fileType;

    public ChatMsg() {
    }

    public Map<String, Object> toMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        // 与 Go 保持一致：这五个字段恒输出（空值输出 ""）
        m.put("from", from == null ? "" : from);
        m.put("to", to == null ? "" : to);
        m.put("content", content == null ? "" : content);
        m.put("time", time == null ? "" : time);
        m.put("room", room == null ? "" : room);
        Json.putIfPresent(m, "msg_type", msgType);
        Json.putIfPresent(m, "file_id", fileId);
        Json.putIfPresent(m, "file_name", fileName);
        Json.putIfPresent(m, "file_size", fileSize);
        Json.putIfPresent(m, "file_url", fileUrl);
        Json.putIfPresent(m, "file_type", fileType);
        return m;
    }
}
