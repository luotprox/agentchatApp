package cn.agentchat.server;

import java.nio.charset.StandardCharsets;
import java.util.Locale;

/**
 * 精确移植 Go net/http/sniff.go 的 DetectContentType（前 512 字节）与
 * main.go:3014 classifyFileType。用于 /upload 的 MIME 探测与类型分类。
 */
public final class GoMime {

    private static final int SNIFF_LEN = 512;

    private GoMime() {
    }

    public static String detectContentType(byte[] data) {
        int len = Math.min(data.length, SNIFF_LEN);
        byte[] d = new byte[len];
        System.arraycopy(data, 0, d, 0, len);

        int firstNonWS = 0;
        while (firstNonWS < len && isWS(d[firstNonWS])) {
            firstNonWS++;
        }

        // === htmlSig（大小写不敏感前缀 + tag-terminating 字节）===
        String[] htmlSigs = {"<!DOCTYPE HTML", "<HTML", "<HEAD", "<SCRIPT", "<IFRAME",
                "<H1", "<DIV", "<FONT", "<TABLE", "<A", "<STYLE", "<TITLE",
                "<B", "<BODY", "<BR", "<P", "<!--"};
        for (String h : htmlSigs) {
            String r = matchHtml(d, firstNonWS, h);
            if (r != null) {
                return r;
            }
        }

        // === maskedSig <?xml（skipWS=true）===
        String r = matchMasked(d, firstNonWS, true,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "<?xml".getBytes(StandardCharsets.ISO_8859_1), "text/xml; charset=utf-8");
        if (r != null) {
            return r;
        }
        // exactSig %PDF- / %!PS-Adobe-
        if (hasPrefix(d, "%PDF-")) {
            return "application/pdf";
        }
        if (hasPrefix(d, "%!PS-Adobe-")) {
            return "application/postscript";
        }
        // UTF BOMs
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, 0, 0},
                new byte[]{(byte) 0xFE, (byte) 0xFF, 0, 0}, "text/plain; charset=utf-16be")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, 0, 0},
                new byte[]{(byte) 0xFF, (byte) 0xFE, 0, 0}, "text/plain; charset=utf-16le")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, 0},
                new byte[]{(byte) 0xEF, (byte) 0xBB, (byte) 0xBF, 0}, "text/plain; charset=utf-8")) != null) {
            return r;
        }

        // === Image types ===
        if (hasPrefixBytes(d, new byte[]{0, 0, 1, 0}) || hasPrefixBytes(d, new byte[]{0, 0, 2, 0})) {
            return "image/x-icon";
        }
        if (hasPrefix(d, "BM")) {
            return "image/bmp";
        }
        if (hasPrefix(d, "GIF87a") || hasPrefix(d, "GIF89a")) {
            return "image/gif";
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, 0, 0, 0, 0,
                        (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "RIFF\u0000\u0000\u0000\u0000WEBPVP".getBytes(StandardCharsets.ISO_8859_1),
                "image/webp")) != null) {
            return r;
        }
        if (hasPrefixBytes(d, new byte[]{(byte) 0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A})) {
            return "image/png";
        }
        if (hasPrefixBytes(d, new byte[]{(byte) 0xFF, (byte) 0xD8, (byte) 0xFF})) {
            return "image/jpeg";
        }

        // === Audio and Video ===
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, 0, 0, 0, 0,
                        (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "FORM\u0000\u0000\u0000\u0000AIFF".getBytes(StandardCharsets.ISO_8859_1),
                "audio/aiff")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "ID3".getBytes(StandardCharsets.ISO_8859_1), "audio/mpeg")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "OggS\u0000".getBytes(StandardCharsets.ISO_8859_1), "application/ogg")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF,
                        (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "MThd\u0000\u0000\u0000\u0006".getBytes(StandardCharsets.ISO_8859_1),
                "audio/midi")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, 0, 0, 0, 0,
                        (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "RIFF\u0000\u0000\u0000\u0000AVI ".getBytes(StandardCharsets.ISO_8859_1),
                "video/avi")) != null) {
            return r;
        }
        if ((r = matchMasked(d, firstNonWS, false,
                new byte[]{(byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, 0, 0, 0, 0,
                        (byte) 0xFF, (byte) 0xFF, (byte) 0xFF, (byte) 0xFF},
                "RIFF\u0000\u0000\u0000\u0000WAVE".getBytes(StandardCharsets.ISO_8859_1),
                "audio/wave")) != null) {
            return r;
        }
        if (matchMp4(d)) {
            return "video/mp4";
        }
        if (hasPrefixBytes(d, new byte[]{0x1A, 0x45, (byte) 0xDF, (byte) 0xA3})) {
            return "video/webm";
        }

        // === Font types ===
        byte[] fontobjPat = new byte[36];
        byte[] fontobjMask = new byte[36];
        for (int i = 0; i < 34; i++) {
            fontobjMask[i] = 0;
        }
        fontobjMask[34] = (byte) 0xFF;
        fontobjMask[35] = (byte) 0xFF;
        fontobjPat[34] = 'L';
        fontobjPat[35] = 'P';
        if ((r = matchMasked(d, firstNonWS, false, fontobjMask, fontobjPat,
                "application/vnd.ms-fontobject")) != null) {
            return r;
        }
        if (hasPrefixBytes(d, new byte[]{0, 1, 0, 0})) {
            return "font/ttf";
        }
        if (hasPrefix(d, "OTTO")) {
            return "font/otf";
        }
        if (hasPrefix(d, "ttcf")) {
            return "font/collection";
        }
        if (hasPrefix(d, "wOFF")) {
            return "font/woff";
        }
        if (hasPrefix(d, "wOF2")) {
            return "font/woff2";
        }

        // === Archive types ===
        if (hasPrefixBytes(d, new byte[]{0x1F, (byte) 0x8B, 0x08})) {
            return "application/x-gzip";
        }
        if (hasPrefixBytes(d, new byte[]{'P', 'K', 0x03, 0x04})) {
            return "application/zip";
        }
        if (hasPrefix(d, "Rar!\u001A\u0007\u0000") || hasPrefix(d, "Rar!\u001A\u0007\u0001\u0000")) {
            return "application/x-rar-compressed";
        }
        if (hasPrefixBytes(d, new byte[]{0, 'a', 's', 'm'})) {
            return "application/wasm";
        }

        // === textSig（最后兜底）===
        for (int i = firstNonWS; i < len; i++) {
            int b = d[i] & 0xFF;
            if (b <= 0x08 || b == 0x0B || (b >= 0x0E && b <= 0x1A) || (b >= 0x1C && b <= 0x1F)) {
                return "application/octet-stream";
            }
        }
        return "text/plain; charset=utf-8";
    }

    /** 对应 Go main.go:3014 classifyFileType。 */
    public static String classifyFileType(String mimeType, String filename) {
        String m = mimeType == null ? "" : mimeType.toLowerCase(Locale.ROOT);
        if (m.startsWith("image/")) {
            return "image";
        }
        if (m.startsWith("video/")) {
            return "video";
        }
        String ext = extension(filename).toLowerCase(Locale.ROOT);
        switch (ext) {
            case ".png":
            case ".jpg":
            case ".jpeg":
            case ".gif":
            case ".bmp":
            case ".webp":
            case ".svg":
            case ".heic":
                return "image";
            case ".mp4":
            case ".mkv":
            case ".avi":
            case ".mov":
            case ".webm":
            case ".flv":
            case ".wmv":
                return "video";
            default:
                return "file";
        }
    }

    /** 对应 Go filepath.Ext：返回从最后一个 '.' 起（含）的后缀；无点返回空。 */
    public static String extension(String filename) {
        if (filename == null) {
            return "";
        }
        int slash = Math.max(filename.lastIndexOf('/'), filename.lastIndexOf('\\'));
        int dot = filename.lastIndexOf('.');
        return (dot > slash && dot < filename.length() - 1) ? filename.substring(dot) : "";
    }

    private static boolean isWS(byte b) {
        return b == '\t' || b == '\n' || b == '\f' || b == '\r' || b == ' ';
    }

    private static boolean isTT(byte b) {
        return b == ' ' || b == '>';
    }

    private static boolean hasPrefix(byte[] data, String ascii) {
        byte[] sig = ascii.getBytes(StandardCharsets.ISO_8859_1);
        return hasPrefixBytes(data, sig);
    }

    private static boolean hasPrefixBytes(byte[] data, byte[] sig) {
        if (data.length < sig.length) {
            return false;
        }
        for (int i = 0; i < sig.length; i++) {
            if (data[i] != sig[i]) {
                return false;
            }
        }
        return true;
    }

    private static String matchHtml(byte[] data, int firstNonWS, String h) {
        int off = firstNonWS;
        if (data.length - off < h.length() + 1) {
            return null;
        }
        for (int i = 0; i < h.length(); i++) {
            byte hb = (byte) h.charAt(i);
            byte db = data[off + i];
            if (hb >= 'A' && hb <= 'Z') {
                db &= 0xDF;
            }
            if (hb != db) {
                return null;
            }
        }
        return isTT(data[off + h.length()]) ? "text/html; charset=utf-8" : null;
    }

    private static String matchMasked(byte[] data, int firstNonWS, boolean skipWS,
                                      byte[] mask, byte[] pat, String ct) {
        int off = skipWS ? firstNonWS : 0;
        if (pat.length != mask.length || data.length - off < pat.length) {
            return null;
        }
        for (int i = 0; i < pat.length; i++) {
            if ((data[off + i] & mask[i]) != pat[i]) {
                return null;
            }
        }
        return ct;
    }

    private static boolean matchMp4(byte[] data) {
        if (data.length < 12) {
            return false;
        }
        long boxSize = ((data[0] & 0xFFL) << 24) | ((data[1] & 0xFFL) << 16)
                | ((data[2] & 0xFFL) << 8) | (data[3] & 0xFFL);
        if (data.length < boxSize || boxSize % 4 != 0) {
            return false;
        }
        if (!(data[4] == 'f' && data[5] == 't' && data[6] == 'y' && data[7] == 'p')) {
            return false;
        }
        for (int st = 8; st < boxSize; st += 4) {
            if (st == 12) {
                continue;
            }
            if (data[st] == 'm' && data[st + 1] == 'p' && data[st + 2] == '4') {
                return true;
            }
        }
        return false;
    }
}
