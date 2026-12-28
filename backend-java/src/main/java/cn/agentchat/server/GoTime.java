package cn.agentchat.server;

import java.sql.Timestamp;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;

/**
 * go-sql-driver/mysql 在 ParseTime=true 时返回 time.Time，database/sql 把它 Scan 进 string
 * 会用 time.RFC3339Nano 格式化。pending_items 的 time 字段因此是
 * "2026-12-28T08:00:00+08:00" 而不是 "2026-12-28 08:00:00"，这里复刻该格式。
 */
public final class GoTime {

    private static final DateTimeFormatter BASE = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss");

    private GoTime() {
    }

    public static String rfc3339Nano(Timestamp ts) {
        if (ts == null) {
            return "";
        }
        Instant instant = ts.toInstant();
        ZoneId zone = ZoneId.systemDefault();
        String offset = zone.getRules().getOffset(instant).getId();
        if ("Z".equals(offset)) {
            offset = "+00:00";
        }
        int nanos = ts.getNanos();
        String fraction = "";
        if (nanos != 0) {
            fraction = String.format(".%09d", nanos).replaceAll("0+$", "");
            if (".".equals(fraction)) {
                fraction = "";
            }
        }
        return BASE.format(instant.atZone(zone)) + fraction + offset;
    }
}
