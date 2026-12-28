package cn.agentchat.server;

import java.util.ArrayList;
import java.util.List;

/** 精确移植 Go net/http/fs.go 的 parseRange / httpRange（RFC 7233）。 */
public final class HttpRange {

    private static final int DEFAULT_MAX_CONTENT_RANGES = 200;

    public final long start;
    public final long length;

    private HttpRange(long start, long length) {
        this.start = start;
        this.length = length;
    }

    /** 对应 Go httpRange.contentRange。 */
    public String contentRange(long size) {
        return "bytes " + start + "-" + (start + length - 1) + "/" + size;
    }

    public static final class Result {
        /** null 表示忽略 Range（头不存在或 range 数量超限），空列表表示无有效范围。 */
        public final List<HttpRange> ranges;
        /** null 表示解析成功；否则为 Go 的 error.Error() 文案。 */
        public final String error;
        /** 对应 Go errNoOverlap。 */
        public final boolean noOverlap;

        private Result(List<HttpRange> ranges, String error, boolean noOverlap) {
            this.ranges = ranges;
            this.error = error;
            this.noOverlap = noOverlap;
        }

        public static Result ignore() {
            return new Result(null, null, false);
        }

        public static Result ok(List<HttpRange> ranges) {
            return new Result(ranges, null, false);
        }

        public static Result invalid() {
            return new Result(null, "invalid range", false);
        }

        public static Result noOverlap() {
            return new Result(null, "invalid range: failed to overlap", true);
        }
    }

    public static Result parse(String header, long size) {
        if (header == null || header.isEmpty()) {
            return Result.ignore();
        }
        if (!header.startsWith("bytes=")) {
            return Result.invalid();
        }
        String rest = header.substring("bytes=".length());
        int numRanges = count(rest, ',') + 1;
        if (numRanges > DEFAULT_MAX_CONTENT_RANGES) {
            return Result.ignore(); // Go: 忽略超多 range 的请求
        }
        List<HttpRange> ranges = new ArrayList<>();
        boolean noOverlap = false;
        for (String raw : rest.split(",", -1)) {
            String ra = trimGo(raw);
            if (ra.isEmpty()) {
                continue;
            }
            int dash = ra.indexOf('-');
            if (dash < 0) {
                return Result.invalid();
            }
            String startStr = trimGo(ra.substring(0, dash));
            String endStr = trimGo(ra.substring(dash + 1));
            if (startStr.isEmpty()) {
                // suffix-length: bytes=-N
                if (endStr.isEmpty() || endStr.charAt(0) == '-') {
                    return Result.invalid();
                }
                Long i = parseInt(endStr);
                if (i == null || i < 0) {
                    return Result.invalid();
                }
                if (i > size) {
                    i = size;
                }
                long start = size - i;
                ranges.add(new HttpRange(start, size - start));
            } else {
                Long i = parseInt(startStr);
                if (i == null || i < 0) {
                    return Result.invalid();
                }
                if (i >= size) {
                    noOverlap = true;
                    continue;
                }
                long start = i;
                long length;
                if (endStr.isEmpty()) {
                    length = size - start;
                } else {
                    Long j = parseInt(endStr);
                    if (j == null || start > j) {
                        return Result.invalid();
                    }
                    if (j >= size) {
                        j = size - 1;
                    }
                    length = j - start + 1;
                }
                ranges.add(new HttpRange(start, length));
            }
        }
        return (noOverlap && ranges.isEmpty()) ? Result.noOverlap() : Result.ok(ranges);
    }

    public static long sumLengths(List<HttpRange> ranges) {
        long sum = 0;
        for (HttpRange r : ranges) {
            sum += r.length;
        }
        return sum;
    }

    /** Go textproto.TrimString：仅裁剪 ASCII 空白 " \t\r\n"。 */
    private static String trimGo(String s) {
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

    /** Go strconv.ParseInt(s, 10, 64)：不接受 +/- 号以外字符、不接受空串、不允许溢出。 */
    private static Long parseInt(String s) {
        if (s.isEmpty()) {
            return null;
        }
        try {
            return Long.parseLong(s);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static int count(String s, char c) {
        int n = 0;
        for (int i = 0; i < s.length(); i++) {
            if (s.charAt(i) == c) {
                n++;
            }
        }
        return n;
    }
}
