package cn.agentchat.server;

import org.eclipse.jetty.server.Request;
import org.eclipse.jetty.server.Response;
import org.eclipse.jetty.util.Callback;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Locale;

/**
 * 精确移植 Go net/http/fs.go 的 serveContent（含 checkPreconditions / parseRange / 206 / 416 / 304）。
 * 对应 Go handleFileDownload 末尾的 http.ServeContent(w, r, originalName, stat.ModTime(), f)。
 */
public final class GoServeContent {

    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter
            .ofPattern("EEE, dd MMM yyyy HH:mm:ss 'GMT'", Locale.US).withZone(ZoneOffset.UTC);
    private static final DateTimeFormatter RFC850 = DateTimeFormatter
            .ofPattern("EEEE, dd-MMM-yy HH:mm:ss 'GMT'", Locale.US).withZone(ZoneOffset.UTC);
    private static final DateTimeFormatter ANSIC = DateTimeFormatter
            .ofPattern("EEE MMM ppd HH:mm:ss yyyy", Locale.US).withZone(ZoneOffset.UTC);

    private static final int COND_NONE = 0;
    private static final int COND_TRUE = 1;
    private static final int COND_FALSE = 2;

    private GoServeContent() {
    }

    public static void serve(Request request, Response response, Callback callback,
                             java.nio.file.Path file, long size, long modtimeMillis,
                             String contentType, String contentDisposition) throws IOException {
        long modtimeSec = modtimeMillis / 1000;
        if (modtimeSec > 0) {
            response.getHeaders().put("Last-Modified", TIME_FMT.format(Instant.ofEpochMilli(modtimeMillis)));
        }
        response.getHeaders().put("Content-Type", contentType);
        if (contentDisposition != null) {
            response.getHeaders().put("Content-Disposition", contentDisposition);
        }

        // Go checkPreconditions：If-Match / If-Unmodified-Since / If-None-Match / If-Modified-Since / If-Range
        String rangeHeader = checkPreconditions(request, response, callback, modtimeSec);
        if (rangeHeader == null) {
            return; // 已写入 304 / 412 响应
        }

        HttpRange.Result parsed = HttpRange.parse(rangeHeader, size);
        List<HttpRange> ranges;
        if (parsed.error != null) {
            if (parsed.noOverlap && size == 0) {
                ranges = null; // size==0 时忽略 Range，回 200
            } else {
                if (parsed.noOverlap) {
                    response.getHeaders().put("Content-Range", "bytes */" + size);
                }
                // Go net/http 在 416 错误时不发送 Last-Modified（与实测 Go 版一致）
                response.getHeaders().remove("Last-Modified");
                httpError(response, callback, 416, parsed.error);
                return;
            }
        } else {
            ranges = parsed.ranges;
            if (ranges != null && HttpRange.sumLengths(ranges) > size) {
                ranges = null; // 总和超过文件大小，忽略 Range
            }
        }

        int code = 200;
        long sendSize = size;
        byte[] body = null;
        String extraContentType = null;
        String contentRange = null;

        if (ranges == null || ranges.isEmpty()) {
            body = readRange(file, 0, size); // 200 全量：Go io.CopyN(w, content, size)
        } else if (ranges.size() == 1) {
            HttpRange ra = ranges.get(0);
            code = 206;
            sendSize = ra.length;
            contentRange = ra.contentRange(size);
            body = readRange(file, ra.start, ra.length);
        } else {
            // Go 多 range：multipart/byteranges（boundary 为随机串）
            code = 206;
            String boundary = ".multipart-" + Long.toHexString(System.nanoTime());
            extraContentType = "multipart/byteranges; boundary=" + boundary;
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            for (HttpRange ra : ranges) {
                out.write(("--" + boundary + "\r\n").getBytes(StandardCharsets.ISO_8859_1));
                out.write(("Content-Type: " + contentType + "\r\n").getBytes(StandardCharsets.ISO_8859_1));
                out.write(("Content-Range: " + ra.contentRange(size) + "\r\n\r\n")
                        .getBytes(StandardCharsets.ISO_8859_1));
                out.write(readRange(file, ra.start, ra.length));
                out.write("\r\n".getBytes(StandardCharsets.ISO_8859_1));
            }
            out.write(("--" + boundary + "--\r\n").getBytes(StandardCharsets.ISO_8859_1));
            body = out.toByteArray();
            sendSize = body.length;
        }

        response.getHeaders().put("Accept-Ranges", "bytes");
        if (extraContentType != null) {
            response.getHeaders().put("Content-Type", extraContentType);
        }
        if (contentRange != null) {
            response.getHeaders().put("Content-Range", contentRange);
        }
        response.getHeaders().put("Content-Length", String.valueOf(sendSize));
        response.setStatus(code);
        if ("HEAD".equals(request.getMethod()) || body == null) {
            response.write(true, ByteBuffer.allocate(0), callback);
        } else {
            response.write(true, ByteBuffer.wrap(body), callback);
        }
    }

    /** 返回应使用的 Range 头；若为 null 表示已写入 304/412 提前结束。 */
    private static String checkPreconditions(Request request, Response response, Callback callback,
                                             long modtimeSec) {
        String method = request.getMethod();
        String etag = ""; // Go handleFileDownload 未设置 ETag

        // checkIfMatch
        int ch = checkIfMatch(request.getHeaders().get("If-Match"), etag);
        if (ch == COND_NONE) {
            ch = checkIfUnmodifiedSince(request.getHeaders().get("If-Unmodified-Since"), modtimeSec);
        }
        if (ch == COND_FALSE) {
            response.setStatus(412);
            callback.succeeded();
            return null;
        }

        int inm = checkIfNoneMatch(request.getHeaders().get("If-None-Match"), etag);
        if (inm == COND_FALSE) {
            if ("GET".equals(method) || "HEAD".equals(method)) {
                writeNotModified(response, callback);
            } else {
                response.setStatus(412);
                callback.succeeded();
            }
            return null;
        } else if (inm == COND_NONE) {
            if (checkIfModifiedSince(method, request.getHeaders().get("If-Modified-Since"), modtimeSec)
                    == COND_FALSE) {
                writeNotModified(response, callback);
                return null;
            }
        }

        String rangeHeader = request.getHeaders().get("Range");
        if (rangeHeader != null && !rangeHeader.isEmpty()
                && checkIfRange(method, request.getHeaders().get("If-Range"), modtimeSec) == COND_FALSE) {
            return "";
        }
        return rangeHeader == null ? "" : rangeHeader;
    }

    private static void writeNotModified(Response response, Callback callback) {
        response.getHeaders().remove("Content-Type");
        response.getHeaders().remove("Content-Length");
        response.getHeaders().remove("Content-Encoding");
        response.setStatus(304);
        callback.succeeded();
    }

    private static int checkIfMatch(String header, String etag) {
        if (header == null || header.isEmpty()) {
            return COND_NONE;
        }
        String s = header;
        while (true) {
            s = trim(s);
            if (s.isEmpty()) {
                break;
            }
            if (s.charAt(0) == ',') {
                s = s.substring(1);
                continue;
            }
            if (s.charAt(0) == '*') {
                return COND_TRUE;
            }
            String[] pair = scanETag(s);
            if (pair[0].isEmpty()) {
                break;
            }
            if (!etag.isEmpty() && etag.charAt(0) == '"' && pair[0].equals(etag)) {
                return COND_TRUE;
            }
            s = pair[1];
        }
        return COND_FALSE;
    }

    private static int checkIfNoneMatch(String header, String etag) {
        if (header == null || header.isEmpty()) {
            return COND_NONE;
        }
        String s = header;
        while (true) {
            s = trim(s);
            if (s.isEmpty()) {
                break;
            }
            if (s.charAt(0) == ',') {
                s = s.substring(1);
                continue;
            }
            if (s.charAt(0) == '*') {
                return COND_FALSE;
            }
            String[] pair = scanETag(s);
            if (pair[0].isEmpty()) {
                break;
            }
            if (stripWeak(pair[0]).equals(stripWeak(etag))) {
                return COND_FALSE;
            }
            s = pair[1];
        }
        return COND_TRUE;
    }

    private static int checkIfUnmodifiedSince(String header, long modtimeSec) {
        if (header == null || header.isEmpty() || modtimeSec <= 0) {
            return COND_NONE;
        }
        Long t = parseTime(header);
        if (t == null) {
            return COND_NONE;
        }
        return modtimeSec <= t ? COND_TRUE : COND_FALSE;
    }

    private static int checkIfModifiedSince(String method, String header, long modtimeSec) {
        if (!"GET".equals(method) && !"HEAD".equals(method)) {
            return COND_NONE;
        }
        if (header == null || header.isEmpty() || modtimeSec <= 0) {
            return COND_NONE;
        }
        Long t = parseTime(header);
        if (t == null) {
            return COND_NONE;
        }
        return modtimeSec <= t ? COND_FALSE : COND_TRUE;
    }

    private static int checkIfRange(String method, String header, long modtimeSec) {
        if (!"GET".equals(method) && !"HEAD".equals(method)) {
            return COND_NONE;
        }
        if (header == null || header.isEmpty()) {
            return COND_NONE;
        }
        String[] pair = scanETag(header);
        if (!pair[0].isEmpty()) {
            // Go: etagStrongMatch(etag, w.Header().Get("Etag")) —— 本服务 ETag 恒空
            return COND_FALSE;
        }
        if (modtimeSec <= 0) {
            return COND_FALSE;
        }
        Long t = parseTime(header);
        return (t != null && t == modtimeSec) ? COND_TRUE : COND_FALSE;
    }

    /** 对应 Go scanETag，返回 [etag, remain]。 */
    private static String[] scanETag(String s) {
        s = trim(s);
        int start = s.startsWith("W/") ? 2 : 0;
        if (s.length() - start < 2 || s.charAt(start) != '"') {
            return new String[]{"", ""};
        }
        for (int i = start + 1; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"') {
                return new String[]{s.substring(start, i + 1), s.substring(i + 1)};
            }
            if (c < 0x20 || c == 0x7F) {
                return new String[]{"", ""};
            }
        }
        return new String[]{"", ""};
    }

    private static String stripWeak(String etag) {
        return etag.startsWith("W/") ? etag.substring(2) : etag;
    }

    /** 对应 Go http.ParseTime：TimeFormat / RFC850 / ANSIC。 */
    private static Long parseTime(String text) {
        for (DateTimeFormatter fmt : new DateTimeFormatter[]{TIME_FMT, RFC850, ANSIC}) {
            try {
                return java.time.ZonedDateTime.parse(text, fmt).toEpochSecond();
            } catch (Exception ignored) {
                // 尝试下一个格式
            }
        }
        return null;
    }

    private static String trim(String s) {
        int a = 0;
        int b = s.length();
        while (a < b && isAsciiSpace(s.charAt(a))) {
            a++;
        }
        while (b > a && isAsciiSpace(s.charAt(b - 1))) {
            b--;
        }
        return s.substring(a, b);
    }

    private static boolean isAsciiSpace(char c) {
        return c == ' ' || c == '\t' || c == '\r' || c == '\n';
    }

    private static byte[] readRange(java.nio.file.Path file, long start, long length) throws IOException {
        byte[] out = new byte[(int) length];
        try (RandomAccessFile raf = new RandomAccessFile(file.toFile(), "r")) {
            raf.seek(start);
            raf.readFully(out);
        }
        return out;
    }

    /** 对应 Go http.Error：text/plain; charset=utf-8 + nosniff + body + "\n"。 */
    static void httpError(Response response, Callback callback, int status, String msg) {
        response.getHeaders().put("Content-Type", "text/plain; charset=utf-8");
        response.getHeaders().put("X-Content-Type-Options", "nosniff");
        response.setStatus(status);
        response.write(true, ByteBuffer.wrap((msg + "\n").getBytes(StandardCharsets.UTF_8)), callback);
    }
}
