package cn.agentchat.server;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.PushbackInputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * 流式 multipart/form-data 解析（对应 Go r.ParseMultipartForm + r.FormFile("file")）。
 * 不限制文件大小：文件内容流式写入临时文件，同时记录前 512 字节供 MIME 探测。
 */
public final class MultipartFile {

    public final String filename;
    public final String partContentType;
    public final Path path;
    public final long size;
    public final byte[] head512;

    private MultipartFile(String filename, String partContentType, Path path, long size, byte[] head512) {
        this.filename = filename;
        this.partContentType = partContentType;
        this.path = path;
        this.size = size;
        this.head512 = head512;
    }

    /** 从 Content-Type 中提取 boundary；缺失返回 null。 */
    public static String boundaryOf(String contentType) {
        if (contentType == null) {
            return null;
        }
        String[] parts = contentType.split(";");
        for (int i = 1; i < parts.length; i++) {
            String p = parts[i].trim();
            if (p.toLowerCase(Locale.ROOT).startsWith("boundary=")) {
                String v = p.substring("boundary=".length()).trim();
                if (v.length() >= 2 && v.startsWith("\"") && v.endsWith("\"")) {
                    v = v.substring(1, v.length() - 1);
                }
                return v.isEmpty() ? null : v;
            }
        }
        return null;
    }

    /**
     * 解析 multipart 流，返回 name="file" 且带 filename 的第一个 part。
     * 找不到返回 null；格式错误抛 IOException（对齐 Go ParseMultipartForm 错误分支）。
     */
    public static MultipartFile parse(InputStream raw, String boundary, Path tempDir) throws IOException {
        if (boundary == null) {
            throw new IOException("multipart: boundary not found");
        }
        PushbackInputStream in = new PushbackInputStream(raw, boundary.length() + 16);
        byte[] delimiter = ("\r\n--" + boundary).getBytes(StandardCharsets.ISO_8859_1);

        // 跳过前导空行，读取首个 --boundary 行
        String firstLine;
        do {
            firstLine = readLine(in);
            if (firstLine == null) {
                throw new IOException("unexpected EOF");
            }
        } while (firstLine.isEmpty());
        if (!firstLine.equals("--" + boundary)) {
            throw new IOException("multipart: NextPart: expected --" + boundary);
        }

        Path tempFile = null;
        boolean first = true;
        while (true) {
            if (!first) {
                String marker = readLine(in);
                if (marker == null) {
                    throw new IOException("unexpected EOF");
                }
                if (marker.equals("--")) {
                    return null; // 结束边界，未找到 file part
                }
                if (!marker.isEmpty()) {
                    throw new IOException("multipart: unexpected boundary suffix: " + marker);
                }
            }
            first = false;

            Map<String, String> headers = new LinkedHashMap<>();
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int colon = line.indexOf(':');
                if (colon > 0) {
                    headers.put(line.substring(0, colon).trim().toLowerCase(Locale.ROOT),
                            line.substring(colon + 1).trim());
                }
            }
            if (line == null) {
                throw new IOException("unexpected EOF in part headers");
            }

            Map<String, String> params = parseParams(headers.getOrDefault("content-disposition", ""));
            String name = params.get("name");
            String filename = params.get("filename");
            boolean wantFile = "file".equals(name) && filename != null;

            if (wantFile) {
                tempFile = Files.createTempFile(tempDir, "upload_", ".part");
            }
            ByteArrayOutputStream head = new ByteArrayOutputStream(512);
            long[] size = new long[1];
            copyUntilDelimiter(in, delimiter, wantFile ? tempFile : null, head, size);

            if (wantFile) {
                // 消费到最终结束边界，避免请求体残留（Jetty 连接复用需要）
                while (true) {
                    String marker = readLine(in);
                    if (marker == null || marker.equals("--")) {
                        break;
                    }
                }
                return new MultipartFile(filename, headers.get("content-type"), tempFile, size[0],
                        head.toByteArray());
            }
        }
    }

    private static void copyUntilDelimiter(PushbackInputStream in, byte[] delimiter,
                                           Path outFile, ByteArrayOutputStream head, long[] size)
            throws IOException {
        OutputStream out = outFile == null ? null : Files.newOutputStream(outFile);
        try {
            byte[] buf = new byte[8192 + delimiter.length];
            int carry = 0;
            while (true) {
                int n = in.read(buf, carry, buf.length - carry);
                if (n < 0) {
                    throw new IOException("multipart: unexpected EOF before boundary");
                }
                int len = carry + n;
                int idx = indexOf(buf, len, delimiter);
                if (idx >= 0) {
                    emit(buf, 0, idx, out, head, size);
                    int tail = len - (idx + delimiter.length);
                    if (tail > 0) {
                        in.unread(buf, idx + delimiter.length, tail);
                    }
                    return;
                }
                int safe = len - (delimiter.length - 1);
                if (safe > 0) {
                    emit(buf, 0, safe, out, head, size);
                    System.arraycopy(buf, safe, buf, 0, len - safe);
                    carry = len - safe;
                } else {
                    carry = len;
                }
            }
        } finally {
            if (out != null) {
                out.close();
            }
        }
    }

    private static void emit(byte[] buf, int off, int len, OutputStream out,
                             ByteArrayOutputStream head, long[] size) throws IOException {
        if (len <= 0) {
            return;
        }
        size[0] += len;
        if (head.size() < 512) {
            int take = Math.min(len, 512 - head.size());
            head.write(buf, off, take);
        }
        if (out != null) {
            out.write(buf, off, len);
        }
    }

    private static int indexOf(byte[] buf, int len, byte[] pat) {
        outer:
        for (int i = 0; i <= len - pat.length; i++) {
            for (int j = 0; j < pat.length; j++) {
                if (buf[i + j] != pat[j]) {
                    continue outer;
                }
            }
            return i;
        }
        return -1;
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream(128);
        int b;
        while ((b = in.read()) != -1) {
            if (b == '\n') {
                byte[] arr = buf.toByteArray();
                int len = arr.length;
                if (len > 0 && arr[len - 1] == '\r') {
                    len--;
                }
                // Go textproto 把 header 原始字节直接当 UTF-8 字符串，中文文件名不做转码
                return new String(arr, 0, len, StandardCharsets.UTF_8);
            }
            buf.write(b);
        }
        return buf.size() == 0 ? null : buf.toString(StandardCharsets.UTF_8);
    }

    private static Map<String, String> parseParams(String header) {
        Map<String, String> out = new LinkedHashMap<>();
        int i = header.indexOf(';');
        if (i < 0) {
            return out;
        }
        while (i < header.length()) {
            i++;
            while (i < header.length() && (header.charAt(i) == ' ' || header.charAt(i) == '\t')) {
                i++;
            }
            int eq = header.indexOf('=', i);
            if (eq < 0) {
                break;
            }
            String key = header.substring(i, eq).trim().toLowerCase(Locale.ROOT);
            int valStart = eq + 1;
            String val;
            if (valStart < header.length() && header.charAt(valStart) == '"') {
                StringBuilder sb = new StringBuilder();
                int j = valStart + 1;
                while (j < header.length()) {
                    char c = header.charAt(j);
                    if (c == '\\' && j + 1 < header.length()) {
                        sb.append(header.charAt(j + 1));
                        j += 2;
                    } else if (c == '"') {
                        break;
                    } else {
                        sb.append(c);
                        j++;
                    }
                }
                val = sb.toString();
                i = j + 1;
            } else {
                int j = valStart;
                while (j < header.length() && header.charAt(j) != ';') {
                    j++;
                }
                val = header.substring(valStart, j).trim();
                i = j;
            }
            out.put(key, val);
        }
        return out;
    }
}
