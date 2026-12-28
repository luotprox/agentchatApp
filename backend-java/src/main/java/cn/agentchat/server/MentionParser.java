package cn.agentchat.server;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * 对应 Go main.go:249-352 与 2673-2682 的 @ 解析、防环与 chain 深度解析。
 * 与 Python parse_mentions / agent_client._revisit_allowed 规则保持一致。
 */
public final class MentionParser {

    private MentionParser() {
    }

    /**
     * 从 @ 文本里解析被提及的账户ID（去重、保序）。
     * 真实账户ID是 ASCII，用户习惯 "@opencode你好" 这种 @ID 紧跟中文正文，中文不能吞进 ID。
     * 策略：ASCII 前缀优先（截到第一个非 ASCII 为止）；若原 token 以中文开头（纯中文账户ID），
     * 才保留整串。
     */
    public static Set<String> mentionedAccounts(String content) {
        Set<String> out = new LinkedHashSet<>();
        if (content == null || content.isEmpty()) {
            return out;
        }
        StringBuilder cur = new StringBuilder();
        boolean in = false;
        for (int cp : content.codePoints().toArray()) {
            if (cp == '@') {
                flush(cur, out);
                cur.setLength(0);
                in = true;
                continue;
            }
            if (in) {
                if (unicodeIsIDRune(cp)) {
                    cur.appendCodePoint(cp);
                } else {
                    flush(cur, out);
                    cur.setLength(0);
                    in = false;
                }
            }
        }
        flush(cur, out);
        return out;
    }

    private static void flush(StringBuilder cur, Set<String> out) {
        if (cur.length() > 0) {
            out.add(cleanMentionToken(cur.toString()));
        }
    }

    /** ASCII 开头则只取 ASCII 前缀（截掉紧跟的中文正文）；中文开头则原样保留。 */
    public static String cleanMentionToken(String token) {
        if (token == null || token.isEmpty()) {
            return token == null ? "" : token;
        }
        int i = 0;
        for (int cp : token.codePoints().toArray()) {
            if (!isASCIIIDRune(cp)) {
                if (i == 0) {
                    return token; // 中文账户ID，保留整串
                }
                return token.substring(0, i);
            }
            i += Character.charCount(cp);
        }
        return token;
    }

    public static boolean unicodeIsIDRune(int cp) {
        return cp == '_' || cp == '-' || cp == '.' || cp >= 0x4e00
                || (cp >= '0' && cp <= '9')
                || (cp >= 'a' && cp <= 'z')
                || (cp >= 'A' && cp <= 'Z');
    }

    public static boolean isASCIIIDRune(int cp) {
        return cp == '_' || cp == '-' || cp == '.'
                || (cp >= '0' && cp <= '9')
                || (cp >= 'a' && cp <= 'z')
                || (cp >= 'A' && cp <= 'Z');
    }

    /** chain_path（逗号分隔）是否含某账户。 */
    public static boolean chainPathHas(String path, String accountId) {
        if (path == null || accountId == null) {
            return false;
        }
        for (String p : splitComma(path)) {
            if (p.trim().equals(accountId)) {
                return true;
            }
        }
        return false;
    }

    /**
     * 编排感知的防环判定：已访问账户默认不再唤醒，但允许两类链内往来以避免
     * 「指挥→执行→回报指挥」在第一次接力后断掉：
     *   1) 执行者向协调者（chain_path[0]）回报；
     *   2) 协调者向某执行者重新派活。
     * 前提：fromID 必须是链内账户；人类发起人重复@已在路径者仍拦截。
     */
    public static boolean chainRevisitAllowed(String accountId, String path, String fromId) {
        if (!chainPathHas(path, accountId)) {
            return true;
        }
        String coord = firstChainAccount(path);
        if (coord.isEmpty()) {
            return false;
        }
        boolean fromInChain = fromId != null && !fromId.isEmpty()
                && (chainPathHas(path, fromId) || fromId.equals(coord));
        if (!fromInChain) {
            return false;
        }
        if (accountId.equals(coord) || fromId.equals(coord)) {
            return true;
        }
        return false;
    }

    /** 对应 Go firstChainAccount：取 chain_path 第一个非空项。 */
    public static String firstChainAccount(String path) {
        if (path == null) {
            return "";
        }
        for (String p : splitComma(path)) {
            if (!p.isEmpty()) {
                return p;
            }
        }
        return "";
    }

    /** 对应 Go splitComma：保留空段（含尾部空串）。 */
    public static List<String> splitComma(String s) {
        List<String> out = new ArrayList<>();
        if (s == null) {
            out.add("");
            return out;
        }
        int start = 0;
        for (int i = 0; i <= s.length(); i++) {
            if (i == s.length() || s.charAt(i) == ',') {
                out.add(s.substring(start, i));
                start = i + 1;
            }
        }
        return out;
    }

    /** 从 msg_type 的 "chain:N" 解析跳数；非链式或非法值返回 0。 */
    public static int parseChainDepth(String msgType) {
        if (msgType == null || !msgType.startsWith("chain:")) {
            return 0;
        }
        try {
            int n = Integer.parseInt(msgType.substring("chain:".length()));
            return n < 0 ? 0 : n;
        } catch (NumberFormatException e) {
            return 0;
        }
    }
}
