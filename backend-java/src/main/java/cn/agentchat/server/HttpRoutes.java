package cn.agentchat.server;

import org.eclipse.jetty.http.HttpHeader;
import org.eclipse.jetty.io.Content;
import org.eclipse.jetty.server.Handler;
import org.eclipse.jetty.server.Request;
import org.eclipse.jetty.server.Response;
import org.eclipse.jetty.util.Callback;

import javax.sql.DataSource;
import java.io.InputStream;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.time.Instant;
import java.util.Map;
import java.util.TreeMap;
import java.util.logging.Logger;

/**
 * HTTP 路由：POST /upload、GET /file/&lt;id&gt;（/ws 由 WebSocketUpgradeHandler 处理）。
 * 逐行对齐 Go handleUpload(main.go:3041-3107) 与 handleFileDownload(main.go:3110-3148)。
 */
public final class HttpRoutes extends Handler.Abstract {

    private static final Logger LOG = Logger.getLogger("agentchat.http");

    private final Config cfg;
    private final DataSource dataSource;
    private final ScreenShareHandler screen;

    public HttpRoutes(Config cfg, DataSource dataSource, ScreenShareHandler screen) {
        this.cfg = cfg;
        this.dataSource = dataSource;
        this.screen = screen;
    }

    @Override
    public boolean handle(Request request, Response response, Callback callback) {
        String path = Request.getPathInContext(request);
        String method = request.getMethod();
        if ("/upload".equals(path)) {
            return handleUpload(request, response, callback);
        }
        if ("/screen/upload".equals(path)) {
            response.getHeaders().put(HttpHeader.CONTENT_TYPE, "application/json; charset=utf-8");
            return handleScreenUpload(request, response, callback);
        }
        if (path.startsWith("/file/") && ("GET".equals(method) || "HEAD".equals(method))) {
            return fileDownload(request, path.substring("/file/".length()), response, callback);
        }
        GoServeContent.httpError(response, callback, 404, "404 Not Found");
        return true;
    }

    // ---------- POST /upload?from=<id> ----------

    private boolean handleUpload(Request request, Response response, Callback callback) {
        response.getHeaders().put(HttpHeader.CONTENT_TYPE, "application/json; charset=utf-8");
        if (dataSource == null) {
            return json(response, callback, uploadError(DbInit.DB_UNAVAILABLE_MSG));
        }
        if (!"POST".equals(request.getMethod())) {
            return json(response, callback, uploadError("仅支持 POST"));
        }

        String uploader = queryParam(request.getHttpURI().getQuery(), "from");
        String contentType = request.getHeaders().get(HttpHeader.CONTENT_TYPE);
        String boundary = MultipartFile.boundaryOf(contentType);

        MultipartFile part = null;
        Path storedPath = null;
        try {
            try (InputStream body = Content.Source.asInputStream(request)) {
                part = MultipartFile.parse(body, boundary, Paths.get(cfg.uploadDir));
            }
        } catch (Exception e) {
            return json(response, callback, uploadError("解析上传失败: " + e.getMessage()));
        }
        if (part == null) {
            return json(response, callback, uploadError("缺少 file 字段: http: no such file"));
        }

        try {
            String fileID = genFileID();
            String originalName = part.filename;
            String storedName = fileID + GoMime.extension(originalName);
            storedPath = Paths.get(cfg.uploadDir, storedName);
            Files.copy(part.path, storedPath, StandardCopyOption.REPLACE_EXISTING);

            // 探测 MIME（取前 512 字节）：仅当 part Content-Type 为空或 octet-stream 时探测
            String mimeType = part.partContentType;
            if (mimeType == null || mimeType.isEmpty()
                    || "application/octet-stream".equalsIgnoreCase(mimeType)) {
                if (part.head512.length > 0) {
                    mimeType = GoMime.detectContentType(part.head512);
                }
            }
            String fileType = GoMime.classifyFileType(mimeType, originalName);

            try (Connection c = dataSource.getConnection();
                 PreparedStatement ps = c.prepareStatement(
                         "INSERT INTO files (file_id, original_name, stored_name, file_size, mime_type, file_type, uploader) "
                                 + "VALUES (?, ?, ?, ?, ?, ?, ?)")) {
                ps.setString(1, fileID);
                ps.setString(2, originalName);
                ps.setString(3, storedName);
                ps.setLong(4, part.size);
                ps.setString(5, mimeType == null ? "" : mimeType);
                ps.setString(6, fileType);
                ps.setString(7, uploader);
                ps.executeUpdate();
            }
            String finalMime = mimeType == null ? "" : mimeType;
            LOG.info("文件上传: id=" + fileID + " name=" + originalName + " size=" + part.size
                    + " type=" + fileType + " from=" + uploader);

            // Go json.NewEncoder(w).Encode(map[string]interface{}{...})：map key 按字典序输出，末尾带 \n
            Map<String, Object> ok = new TreeMap<>();
            ok.put("success", true);
            ok.put("file_id", fileID);
            ok.put("file_name", originalName);
            ok.put("file_size", part.size);
            ok.put("file_type", fileType);
            ok.put("file_url", "/file/" + fileID);
            ok.put("mime_type", finalMime);
            return json(response, callback, Json.write(ok) + "\n");
        } catch (Exception e) {
            if (storedPath != null) {
                try {
                    Files.deleteIfExists(storedPath);
                } catch (Exception ignored) {
                    // 忽略清理失败
                }
            }
            return json(response, callback, uploadError("记录文件失败: " + e.getMessage()));
        } finally {
            if (part != null) {
                try {
                    Files.deleteIfExists(part.path);
                } catch (Exception ignored) {
                    // 忽略清理失败
                }
            }
        }
    }

    // ---------- POST /screen/upload?from=<owner>&share_id=<sid> ----------
    // 屏幕快照专用上传：校验共享会话归属，落 files + screen_frames，广播 screen_frame。
    // 与普通 /upload 分离，保证截图不写 messages/group_messages、不计未读。

    private boolean handleScreenUpload(Request request, Response response, Callback callback) {
        response.getHeaders().put(HttpHeader.CONTENT_TYPE, "application/json; charset=utf-8");
        if (dataSource == null || screen == null) {
            return json(response, callback, uploadError(DbInit.DB_UNAVAILABLE_MSG));
        }
        if (!"POST".equals(request.getMethod())) {
            return json(response, callback, uploadError("仅支持 POST"));
        }
        String uploader = queryParam(request.getHttpURI().getQuery(), "from");
        String shareId = queryParam(request.getHttpURI().getQuery(), "share_id");
        ScreenShareHandler.Session session = screen.activeSession(shareId);
        if (session == null) {
            return json(response, callback, uploadError("屏幕共享会话不存在或已结束"));
        }
        if (!session.ownerId.equals(uploader)) {
            return json(response, callback, uploadError("仅共享发起者可上传截图"));
        }
        if (!"client".equals(session.source)) {
            return json(response, callback, uploadError("该会话画面由服务端本机采集，不接受客户端上传"));
        }
        String widthStr = queryParam(request.getHttpURI().getQuery(), "width");
        String heightStr = queryParam(request.getHttpURI().getQuery(), "height");
        int width = parseIntClamped(widthStr, 0, 0, 4096);
        int height = parseIntClamped(heightStr, 0, 0, 4096);

        String boundary = MultipartFile.boundaryOf(request.getHeaders().get(HttpHeader.CONTENT_TYPE));
        MultipartFile part = null;
        Path storedPath = null;
        try {
            try (InputStream body = Content.Source.asInputStream(request)) {
                part = MultipartFile.parse(body, boundary, Paths.get(cfg.uploadDir));
            }
        } catch (Exception e) {
            return json(response, callback, uploadError("解析上传失败: " + e.getMessage()));
        }
        if (part == null) {
            return json(response, callback, uploadError("缺少 file 字段: http: no such file"));
        }
        try {
            String mimeType = part.partContentType;
            if (mimeType == null || mimeType.isEmpty()
                    || "application/octet-stream".equalsIgnoreCase(mimeType)) {
                if (part.head512.length > 0) mimeType = GoMime.detectContentType(part.head512);
            }
            String fileType = GoMime.classifyFileType(mimeType, part.filename);
            if (!"image".equals(fileType)) {
                return json(response, callback, uploadError("屏幕帧必须是图片，实际类型: " + fileType));
            }
            String fileID = genFileID();
            String originalName = part.filename;
            String storedName = fileID + GoMime.extension(originalName);
            storedPath = Paths.get(cfg.uploadDir, storedName);
            Files.copy(part.path, storedPath, StandardCopyOption.REPLACE_EXISTING);

            try (Connection c = dataSource.getConnection();
                 PreparedStatement ps = c.prepareStatement(
                         "INSERT INTO files (file_id, original_name, stored_name, file_size, mime_type, file_type, uploader) "
                                 + "VALUES (?, ?, ?, ?, ?, ?, ?)")) {
                ps.setString(1, fileID);
                ps.setString(2, originalName);
                ps.setString(3, storedName);
                ps.setLong(4, part.size);
                ps.setString(5, mimeType == null ? "" : mimeType);
                ps.setString(6, "image");
                ps.setString(7, uploader);
                ps.executeUpdate();
            }

            ScreenShareHandler.Frame frame = new ScreenShareHandler.Frame();
            frame.shareId = shareId;
            frame.source = "client";
            frame.ownerId = session.ownerId;
            frame.targetId = session.targetId;
            frame.targetType = session.targetType;
            frame.fileId = fileID;
            frame.fileUrl = "/file/" + fileID;
            frame.fileName = originalName;
            frame.fileSize = part.size;
            frame.fileType = "image";
            frame.width = width;
            frame.height = height;
            screen.registerFrame(frame);

            Map<String, Object> ok = new TreeMap<>();
            ok.put("success", true);
            ok.put("file_id", fileID);
            ok.put("file_name", originalName);
            ok.put("file_size", part.size);
            ok.put("file_type", "image");
            ok.put("file_url", "/file/" + fileID);
            ok.put("mime_type", mimeType == null ? "" : mimeType);
            ok.put("share_id", shareId);
            ok.put("frame_id", frame.frameId);
            return json(response, callback, Json.write(ok) + "\n");
        } catch (Exception e) {
            if (storedPath != null) {
                try { Files.deleteIfExists(storedPath); } catch (Exception ignored) { }
            }
            return json(response, callback, uploadError("记录屏幕帧失败: " + e.getMessage()));
        } finally {
            if (part != null) {
                try { Files.deleteIfExists(part.path); } catch (Exception ignored) { }
            }
        }
    }

    private static int parseIntClamped(String s, int min, int def, int max) {
        if (s == null || s.isEmpty()) return def;
        try {
            return Math.min(max, Math.max(min, Integer.parseInt(s)));
        } catch (Exception e) {
            return def;
        }
    }

    /** 对应 Go genFileID()：fmt.Sprintf("%d_%d", time.Now().UnixNano(), os.Getpid())。 */
    static String genFileID() {
        Instant now = Instant.now();
        long unixNano = now.getEpochSecond() * 1_000_000_000L + now.getNano();
        return unixNano + "_" + ProcessHandle.current().pid();
    }

    private static String uploadError(String msg) {
        // Go map[string]interface{}{"success": false, "msg": ...}：key 字典序 msg < success
        Map<String, Object> m = new TreeMap<>();
        m.put("success", false);
        m.put("msg", msg);
        return Json.write(m) + "\n";
    }

    private static boolean json(Response response, Callback callback, String body) {
        response.write(true, ByteBuffer.wrap(body.getBytes(StandardCharsets.UTF_8)), callback);
        return true;
    }

    // ---------- GET /file/<file_id> ----------

    private boolean fileDownload(Request request, String id, Response response, Callback callback) {
        if (dataSource == null) {
            GoServeContent.httpError(response, callback, 503, DbInit.DB_UNAVAILABLE_MSG);
            return true;
        }
        id = id.trim();
        if (id.isEmpty()) {
            GoServeContent.httpError(response, callback, 400, "缺少文件 ID");
            return true;
        }
        try (Connection c = dataSource.getConnection();
             PreparedStatement ps = c.prepareStatement(
                     "SELECT stored_name, original_name, mime_type FROM files WHERE file_id=?")) {
            ps.setString(1, id);
            String stored;
            String original;
            String mime;
            try (ResultSet rs = ps.executeQuery()) {
                if (!rs.next()) {
                    GoServeContent.httpError(response, callback, 404, "文件不存在");
                    return true;
                }
                stored = rs.getString(1);
                original = rs.getString(2);
                mime = rs.getString(3);
            }
            Path base = Paths.get(cfg.uploadDir).toAbsolutePath().normalize();
            Path file = base.resolve(stored == null ? "" : stored).normalize();
            if (!file.startsWith(base) || !Files.isRegularFile(file)) {
                GoServeContent.httpError(response, callback, 500, "文件读取失败");
                return true;
            }
            long size = Files.size(file);
            long modtime = Files.getLastModifiedTime(file).toMillis();
            String contentType = (mime == null || mime.isEmpty()) ? "application/octet-stream" : mime;
            // 对应 Go: inline; filename*=UTF-8''<url.PathEscape(原文件名)>
            String disposition = "inline; filename*=UTF-8''" + goPathEscape(original == null ? "" : original);
            GoServeContent.serve(request, response, callback, file, size, modtime, contentType, disposition);
            return true;
        } catch (Exception e) {
            LOG.warning("文件下载失败: " + e.getMessage());
            GoServeContent.httpError(response, callback, 500, "文件读取失败");
            return true;
        }
    }

    /** 解析 URL 查询串中的指定参数（Go r.URL.Query().Get）。 */
    static String queryParam(String query, String key) {
        if (query == null || query.isEmpty()) {
            return "";
        }
        for (String kv : query.split("&")) {
            int eq = kv.indexOf('=');
            String k = eq < 0 ? kv : kv.substring(0, eq);
            String v = eq < 0 ? "" : kv.substring(eq + 1);
            try {
                k = URLDecoder.decode(k, StandardCharsets.UTF_8);
                if (key.equals(k)) {
                    return URLDecoder.decode(v, StandardCharsets.UTF_8);
                }
            } catch (Exception ignored) {
                // 忽略非法转义
            }
        }
        return "";
    }

    /** 近似 Go url.PathEscape：保留 unreserved，其余按 UTF-8 字节 %XX 大写转义。 */
    static String goPathEscape(String s) {
        StringBuilder out = new StringBuilder();
        for (byte b : s.getBytes(StandardCharsets.UTF_8)) {
            int c = b & 0xFF;
            if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')
                    || c == '-' || c == '_' || c == '.' || c == '~') {
                out.append((char) c);
            } else {
                out.append('%');
                out.append(Character.toUpperCase(Character.forDigit(c >> 4, 16)));
                out.append(Character.toUpperCase(Character.forDigit(c & 0xF, 16)));
            }
        }
        return out.toString();
    }
}
