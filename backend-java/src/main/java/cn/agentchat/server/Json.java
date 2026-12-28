package cn.agentchat.server;

import com.fasterxml.jackson.core.SerializableString;
import com.fasterxml.jackson.core.io.CharacterEscapes;
import com.fasterxml.jackson.core.io.SerializedString;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.Serializable;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;

/** JSON 编解码：对齐 Go encoding/json 的输出字节（含 escapeHTML 与 omitempty 语义）。 */
public final class Json {

    private static final DateTimeFormatter TS = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private static final ObjectMapper MAPPER = new ObjectMapper();

    static {
        MAPPER.configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);
        // Go encoding/json 默认 escapeHTML=true：尖括号/& 与 U+2028/U+2029 需转成 Unicode 转义序列
        MAPPER.getFactory().setCharacterEscapes(new GoJsonEscapes());
    }

    private Json() {
    }

    /** 对应 Go nowStr()：time.Now().Format("2006-01-02 15:04:05")，使用系统默认时区。 */
    public static String nowStr() {
        return LocalDateTime.now().format(TS);
    }

    public static String write(Object value) {
        try {
            return MAPPER.writeValueAsString(value);
        } catch (Exception e) {
            throw new IllegalStateException("JSON 序列化失败", e);
        }
    }

    public static <T> T read(String json, Class<T> type) {
        try {
            return MAPPER.readValue(json, type);
        } catch (Exception e) {
            throw new IllegalArgumentException("JSON 解析失败: " + json, e);
        }
    }

    public static WsMessage readMessage(String json) {
        return read(json, WsMessage.class);
    }

    // ---------- omitempty 辅助 ----------

    public static void putIfPresent(Map<String, Object> m, String key, String value) {
        if (value != null && !value.isEmpty()) {
            m.put(key, value);
        }
    }

    public static void putIfPresent(Map<String, Object> m, String key, int value) {
        if (value != 0) {
            m.put(key, value);
        }
    }

    public static void putIfPresent(Map<String, Object> m, String key, long value) {
        if (value != 0L) {
            m.put(key, value);
        }
    }

    public static void putIfPresent(Map<String, Object> m, String key, List<?> value) {
        if (value != null && !value.isEmpty()) {
            m.put(key, value);
        }
    }

    /** Go 的 HTML 转义规则；Jackson 默认不转义 < > & 与 U+2028/U+2029。 */
    private static final class GoJsonEscapes extends CharacterEscapes {
        private static final long serialVersionUID = 1L;
        private final int[] ascii = standardAsciiEscapesForJSON();

        GoJsonEscapes() {
            ascii['<'] = ESCAPE_CUSTOM;
            ascii['>'] = ESCAPE_CUSTOM;
            ascii['&'] = ESCAPE_CUSTOM;
        }

        @Override
        public int[] getEscapeCodesForAscii() {
            return ascii;
        }

        @Override
        public SerializableString getEscapeSequence(int ch) {
            switch (ch) {
                case '<':
                    return new SerializedString("\\u003c");
                case '>':
                    return new SerializedString("\\u003e");
                case '&':
                    return new SerializedString("\\u0026");
                case 0x2028:
                    return new SerializedString("\\u2028");
                case 0x2029:
                    return new SerializedString("\\u2029");
                default:
                    return null;
            }
        }
    }
}
