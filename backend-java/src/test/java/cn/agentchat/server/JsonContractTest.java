package cn.agentchat.server;

import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.Collections;
import java.util.regex.Pattern;

import static org.junit.jupiter.api.Assertions.*;

/** 锁死 WsMessage / ChatMsg 的 JSON 字节输出，与 Go encoding/json 逐字段对照。 */
class JsonContractTest {

    @Test
    void emptyMessageOnlyOutputsType() {
        assertEquals("{\"type\":\"\"}", new WsMessage().toJson());
        assertEquals("{\"type\":\"online_list\"}", new WsMessage("online_list").toJson());
    }

    @Test
    void successFalseIsOmittedLoginFailure() {
        WsMessage m = new WsMessage("login_result");
        m.success = false; // Go omitempty 必须省略
        m.msg = "登录失败：账户不存在或密码错误";
        assertEquals("{\"type\":\"login_result\",\"msg\":\"登录失败：账户不存在或密码错误\"}", m.toJson());
    }

    @Test
    void successTrueIsOutputAtGoStructPosition() {
        WsMessage m = new WsMessage("register_result");
        m.success = true;
        assertEquals("{\"type\":\"register_result\",\"success\":true}", m.toJson());
    }

    @Test
    void chatMsgAlwaysOutputsFiveFieldsEvenWhenEmpty() {
        WsMessage m = new WsMessage("history");
        m.messages = Collections.singletonList(new ChatMsg());
        assertEquals("{\"type\":\"history\",\"messages\":[{\"from\":\"\",\"to\":\"\",\"content\":\"\",\"time\":\"\",\"room\":\"\"}]}",
                m.toJson());
    }

    @Test
    void zeroAndEmptyValuesAreOmitted() {
        WsMessage m = new WsMessage("group_msg");
        m.limit = 0;
        m.requestId = 0;
        m.unreadCount = 0;
        m.chainLimit = 0;
        m.fileSize = 0;
        m.users = Collections.emptyList();
        m.requests = Collections.emptyList();
        m.mentions = Collections.emptyList();
        m.from = "";
        assertEquals("{\"type\":\"group_msg\"}", m.toJson());
    }

    @Test
    void fullFieldOrderMatchesGoStruct() {
        WsMessage m = new WsMessage("say");
        m.id = "1";
        m.password = "p";
        m.newPassword = "np";
        m.oldPassword = "op";
        m.from = "a";
        m.to = "b";
        m.content = "c";
        m.time = "2026-12-28 08:00:00";
        m.room = "main";
        m.success = true;
        m.msg = "m";
        m.users = Collections.singletonList("u1");
        ChatMsg c = new ChatMsg();
        c.from = "a";
        c.to = "b";
        c.content = "c";
        c.time = "t";
        c.room = "r";
        m.messages = Collections.singletonList(c);
        m.limit = 5;
        m.targetId = "t1";
        m.groupId = "g1";
        m.groupName = "gn";
        m.keyword = "kw";
        m.requestId = 2;
        m.status = "thinking";
        m.unreadCount = 3;
        m.requests = Collections.singletonList(7);
        m.fromUsers = Collections.singletonList("fu");
        m.friends = Collections.singletonList("fr");
        m.groupIds = Collections.singletonList("gi");
        m.mentions = Collections.singletonList("me");
        m.msgType = "text";
        m.chainLimit = 6;
        m.chainPath = "a,b";
        m.role = "agent";
        m.fileId = "f1";
        m.fileName = "n.png";
        m.fileSize = 123;
        m.fileUrl = "/file/f1";
        m.fileType = "image";

        assertEquals("{\"type\":\"say\",\"id\":\"1\",\"password\":\"p\",\"new_password\":\"np\","
                        + "\"old_password\":\"op\",\"from\":\"a\",\"to\":\"b\",\"content\":\"c\","
                        + "\"time\":\"2026-12-28 08:00:00\",\"room\":\"main\",\"success\":true,\"msg\":\"m\","
                        + "\"users\":[\"u1\"],\"messages\":[{\"from\":\"a\",\"to\":\"b\",\"content\":\"c\","
                        + "\"time\":\"t\",\"room\":\"r\"}],\"limit\":5,\"target_id\":\"t1\",\"group_id\":\"g1\","
                        + "\"group_name\":\"gn\",\"keyword\":\"kw\",\"request_id\":2,\"status\":\"thinking\","
                        + "\"unread_count\":3,\"requests\":[7],\"from_users\":[\"fu\"],\"friends\":[\"fr\"],"
                        + "\"group_ids\":[\"gi\"],\"mentions\":[\"me\"],\"msg_type\":\"text\","
                        + "\"chain_limit\":6,\"chain_path\":\"a,b\",\"role\":\"agent\",\"file_id\":\"f1\","
                        + "\"file_name\":\"n.png\",\"file_size\":123,\"file_url\":\"/file/f1\","
                        + "\"file_type\":\"image\"}",
                m.toJson());
    }

    @Test
    void goEscapeHtmlInStrings() {
        WsMessage m = new WsMessage("say");
        m.content = "a<b&c>d";
        assertEquals("{\"type\":\"say\",\"content\":\"a\\u003cb\\u0026c\\u003ed\"}", m.toJson());
    }

    @Test
    void nonAsciiIsNotEscaped() {
        WsMessage m = new WsMessage("say");
        m.content = "@hermes你好";
        assertEquals("{\"type\":\"say\",\"content\":\"@hermes你好\"}", m.toJson());
    }

    @Test
    void goEscapesLineAndParagraphSeparators() {
        WsMessage m = new WsMessage("say");
        m.content = "a\u2028b\u2029c";
        assertEquals("{\"type\":\"say\",\"content\":\"a\\u2028b\\u2029c\"}", m.toJson());
    }

    @Test
    void parsesIncomingClientMessage() {
        WsMessage m = Json.readMessage("{\"type\":\"login\",\"id\":\"hermes\",\"password\":\"\",\"role\":\"agent\"}");
        assertEquals("login", m.type);
        assertEquals("hermes", m.id);
        assertEquals("", m.password);
        assertEquals("agent", m.role);
        assertFalse(m.success);
        assertEquals(0, m.chainLimit);
    }

    @Test
    void parsesAllSnakeCaseFieldsFromClient() {
        WsMessage m = Json.readMessage("{\"type\":\"group_msg\",\"group_id\":\"g1\",\"group_name\":\"群\","
                + "\"target_id\":\"t\",\"request_id\":3,\"unread_count\":2,\"msg_type\":\"text\","
                + "\"chain_limit\":6,\"chain_path\":\"a,b\",\"from_users\":[\"x\"],\"group_ids\":[\"g\"],"
                + "\"file_id\":\"f\",\"file_size\":9,\"old_password\":\"o\",\"new_password\":\"n\"}");
        assertEquals("group_msg", m.type);
        assertEquals("g1", m.groupId);
        assertEquals("群", m.groupName);
        assertEquals("t", m.targetId);
        assertEquals(3, m.requestId);
        assertEquals(2, m.unreadCount);
        assertEquals("text", m.msgType);
        assertEquals(6, m.chainLimit);
        assertEquals("a,b", m.chainPath);
        assertEquals("x", m.fromUsers.get(0));
        assertEquals("g", m.groupIds.get(0));
        assertEquals("f", m.fileId);
        assertEquals(9, m.fileSize);
        assertEquals("o", m.oldPassword);
        assertEquals("n", m.newPassword);
    }

    @Test
    void dbFallbackOmitsSuccessFalse() {
        WsMessage req = Json.readMessage("{\"type\":\"login\",\"id\":\"1\"}");
        assertEquals("{\"type\":\"login_result\",\"msg\":\"" + DbInit.DB_UNAVAILABLE_MSG + "\"}",
                DbFallback.response(req).toJson());
        assertEquals("{\"type\":\"error\",\"msg\":\"" + DbInit.DB_UNAVAILABLE_MSG + "\"}",
                DbFallback.response(new WsMessage("say")).toJson());
        assertTrue(DbInit.dbFreeMessageType("online_list"));
        assertTrue(DbInit.dbFreeMessageType("agent_list"));
        assertTrue(DbInit.dbFreeMessageType("agent_status"));
        assertFalse(DbInit.dbFreeMessageType("say"));
    }

    @Test
    void timeFormatMatchesGoLayout() {
        assertTrue(Pattern.matches("\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}", Json.nowStr()));
    }

    @Test
    void goPathEscapeBasics() {
        assertEquals("n.png", HttpRoutes.goPathEscape("n.png"));
        assertEquals("a%20b.png", HttpRoutes.goPathEscape("a b.png"));
        assertEquals("%E4%B8%AD%E6%96%87.png", HttpRoutes.goPathEscape("中文.png"));
    }

    @Test
    void listsKeepOrderAndDuplicates() {
        WsMessage m = new WsMessage("group_msg");
        m.mentions = Arrays.asList("hermes", "opencode", "hermes");
        assertEquals("{\"type\":\"group_msg\",\"mentions\":[\"hermes\",\"opencode\",\"hermes\"]}", m.toJson());
    }

    @Test
    void sayMsgOutputMatchesGoStructOrderAndOmitempty() {
        WsMessage out = new WsMessage("msg");
        out.from = "alice";
        out.to = "bob";
        out.content = "hello bob";
        out.time = "2026-12-28 09:20:00";
        out.msgType = "text";
        assertEquals("{\"type\":\"msg\",\"from\":\"alice\",\"to\":\"bob\",\"content\":\"hello bob\","
                        + "\"time\":\"2026-12-28 09:20:00\",\"msg_type\":\"text\"}", out.toJson());

        // 带文件元信息：file_url 在 file_type 之前，file_size=0 省略（Go int64 omitempty）
        WsMessage file = new WsMessage("msg");
        file.from = "alice";
        file.to = "bob";
        file.content = "图片";
        file.time = "2026-12-28 09:20:00";
        file.room = "main";
        file.msgType = "image";
        file.fileId = "f1";
        file.fileName = "a.png";
        file.fileSize = 123;
        file.fileUrl = "http://x/a.png";
        file.fileType = "image";
        assertEquals("{\"type\":\"msg\",\"from\":\"alice\",\"to\":\"bob\",\"content\":\"图片\","
                        + "\"time\":\"2026-12-28 09:20:00\",\"room\":\"main\",\"msg_type\":\"image\","
                        + "\"file_id\":\"f1\",\"file_name\":\"a.png\",\"file_size\":123,"
                        + "\"file_url\":\"http://x/a.png\",\"file_type\":\"image\"}", file.toJson());
    }

    @Test
    void connectAddrNormalizesWildcards() {
        assertEquals("127.0.0.1:18765", new OnDemandService(cfgWithListen("127.0.0.1:18765")).connectAddr());
        assertEquals("127.0.0.1:8765", new OnDemandService(cfgWithListen("0.0.0.0:8765")).connectAddr());
        assertEquals("127.0.0.1:9999", new OnDemandService(cfgWithListen(":9999")).connectAddr());
    }

    private static Config cfgWithListen(String addr) {
        Config c = Config.fromEnv(new String[0]);
        c.listenAddr = addr;
        return c;
    }

    @Test
    void queryChainResponseShapes() {
        WsMessage u = new WsMessage("unread_count_result");
        u.success = true;
        u.unreadCount = 0; // Go omitempty：0 省略
        u.msg = "共有 0 条未读消息";
        assertEquals("{\"type\":\"unread_count_result\",\"success\":true,\"msg\":\"共有 0 条未读消息\"}", u.toJson());

        WsMessage u2 = new WsMessage("unread_count_result");
        u2.success = true;
        u2.unreadCount = 3;
        u2.msg = "共有 3 条未读消息";
        assertEquals("{\"type\":\"unread_count_result\",\"success\":true,"
                + "\"msg\":\"共有 3 条未读消息\",\"unread_count\":3}", u2.toJson());

        WsMessage miss = new WsMessage("history_session_result");
        miss.msg = "缺少会话目标";
        assertEquals("{\"type\":\"history_session_result\",\"msg\":\"缺少会话目标\"}", miss.toJson());

        WsMessage hist = new WsMessage("history");
        hist.messages = Collections.emptyList();
        assertEquals("{\"type\":\"history\"}", hist.toJson());

        ChatMsg c = new ChatMsg();
        c.from = "a";
        c.to = "b";
        c.content = "hi";
        c.time = "2026-12-28 09:23:55";
        c.room = "";
        c.fileId = "f1";
        c.fileUrl = "/file/f1";
        WsMessage sess = new WsMessage("history_session_result");
        sess.messages = Collections.singletonList(c);
        sess.success = true;
        sess.msg = "共 1 条记录";
        sess.room = "mygroup";
        sess.to = "target";
        assertEquals("{\"type\":\"history_session_result\",\"to\":\"target\",\"room\":\"mygroup\","
                        + "\"success\":true,\"msg\":\"共 1 条记录\",\"messages\":[{\"from\":\"a\",\"to\":\"b\","
                        + "\"content\":\"hi\",\"time\":\"2026-12-28 09:23:55\",\"room\":\"\","
                        + "\"file_id\":\"f1\",\"file_url\":\"/file/f1\"}]}",
                sess.toJson());
    }

    @Test
    void groupMsgPassesMentionsAndChainFields() {
        WsMessage out = new WsMessage("group_msg");
        out.from = "alice";
        out.to = "g1";
        out.content = "@bob 你好";
        out.time = "2026-12-28 09:25:00";
        out.room = "g1";
        out.groupId = "g1";
        out.mentions = Arrays.asList("bob", "carol");
        out.msgType = "chain:1";
        out.chainLimit = 6;
        out.chainPath = "alice";
        assertEquals("{\"type\":\"group_msg\",\"from\":\"alice\",\"to\":\"g1\",\"content\":\"@bob 你好\","
                        + "\"time\":\"2026-12-28 09:25:00\",\"room\":\"g1\",\"group_id\":\"g1\","
                        + "\"mentions\":[\"bob\",\"carol\"],\"msg_type\":\"chain:1\","
                        + "\"chain_limit\":6,\"chain_path\":\"alice\"}", out.toJson());

        // 空 mentions / chain_limit=0 / 空 chain_path 全部省略
        WsMessage plain = new WsMessage("group_msg");
        plain.from = "alice";
        plain.to = "g1";
        plain.content = "plain";
        plain.time = "2026-12-28 09:25:00";
        plain.room = "g1";
        plain.groupId = "g1";
        plain.msgType = "text";
        assertEquals("{\"type\":\"group_msg\",\"from\":\"alice\",\"to\":\"g1\",\"content\":\"plain\","
                        + "\"time\":\"2026-12-28 09:25:00\",\"room\":\"g1\",\"group_id\":\"g1\","
                        + "\"msg_type\":\"text\"}", plain.toJson());
    }

    @Test
    void agentStatusOutputMatchesGoStructOrderAndOmitempty() {
        // 群聊：group_id 与 room 均填 group_id，to 省略
        WsMessage out = new WsMessage("agent_status");
        out.from = "hermes";
        out.groupId = "g1";
        out.room = "g1";
        out.status = "thinking";
        out.content = "正在分析";
        out.msgType = "text";
        out.time = "2026-12-28 09:30:00";
        assertEquals("{\"type\":\"agent_status\",\"from\":\"hermes\",\"content\":\"正在分析\","
                        + "\"time\":\"2026-12-28 09:30:00\",\"room\":\"g1\",\"group_id\":\"g1\","
                        + "\"status\":\"thinking\",\"msg_type\":\"text\"}", out.toJson());

        // 私聊：无 group_id/room，to 指向接收方
        WsMessage priv = new WsMessage("agent_status");
        priv.from = "hermes";
        priv.to = "alice";
        priv.status = "done";
        priv.time = "2026-12-28 09:30:01";
        assertEquals("{\"type\":\"agent_status\",\"from\":\"hermes\",\"to\":\"alice\","
                        + "\"time\":\"2026-12-28 09:30:01\",\"status\":\"done\"}", priv.toJson());
    }

    @Test
    void goMimeDetectAndClassify() {
        assertEquals("image/png", GoMime.detectContentType(
                new byte[]{(byte) 0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A, 0, 0}));
        assertEquals("text/html; charset=utf-8", GoMime.detectContentType("<HTML>hi</HTML>".getBytes()));
        assertEquals("text/plain; charset=utf-8",
                GoMime.detectContentType("hello 中文".getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        assertEquals("application/octet-stream", GoMime.detectContentType(new byte[]{0, 1, 2, 3}));
        assertEquals("application/pdf", GoMime.detectContentType("%PDF-1.4".getBytes()));
        assertEquals("image", GoMime.classifyFileType("image/png", "a.bin"));
        assertEquals("video", GoMime.classifyFileType("application/octet-stream", "clip.MP4"));
        assertEquals("image", GoMime.classifyFileType("application/octet-stream", "pic.webp"));
        assertEquals("file", GoMime.classifyFileType("text/plain", "a.txt"));
        assertEquals(".png", GoMime.extension("dir/a.png"));
        assertEquals("", GoMime.extension("noext"));
    }

    @Test
    void httpRangeParsesGoSemantics() {
        assertEquals("bytes 0-4/10", HttpRange.parse("bytes=0-4", 10).ranges.get(0).contentRange(10));
        assertEquals("bytes 5-9/10", HttpRange.parse("bytes=5-", 10).ranges.get(0).contentRange(10));
        assertEquals("bytes 7-9/10", HttpRange.parse("bytes=-3", 10).ranges.get(0).contentRange(10));
        assertEquals("bytes 0-9/10", HttpRange.parse("bytes=-100", 10).ranges.get(0).contentRange(10));
        assertEquals("bytes 0-9/10", HttpRange.parse("bytes=0-999", 10).ranges.get(0).contentRange(10));
        assertEquals(2, HttpRange.parse("bytes=0-1,3-4", 10).ranges.size());
        assertTrue(HttpRange.parse("bytes=10-", 10).noOverlap);
        assertEquals("invalid range", HttpRange.parse("items=0-4", 10).error);
        assertEquals("invalid range", HttpRange.parse("bytes=abc", 10).error);
        assertNull(HttpRange.parse("", 10).ranges);
    }

    @Test
    void multipartBoundaryExtraction() {
        assertEquals("----WebKitFormBoundaryABC",
                MultipartFile.boundaryOf("multipart/form-data; boundary=----WebKitFormBoundaryABC"));
        assertEquals("abc123", MultipartFile.boundaryOf("multipart/form-data; boundary=\"abc123\""));
        assertNull(MultipartFile.boundaryOf("application/json"));
        assertEquals("alice", HttpRoutes.queryParam("from=alice&x=1", "from"));
        assertEquals("", HttpRoutes.queryParam(null, "from"));
    }
}
