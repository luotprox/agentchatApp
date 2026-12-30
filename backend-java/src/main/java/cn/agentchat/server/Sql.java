package cn.agentchat.server;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;

/** 轻量 JDBC 辅助，对应 Go 的 db.QueryRow / db.Query / db.Exec。 */
public final class Sql {

    private final DataSource ds;

    public Sql(DataSource ds) {
        this.ds = ds;
    }

    @FunctionalInterface
    public interface RowMapper<T> {
        T map(ResultSet rs) throws SQLException;
    }

    private static void bind(PreparedStatement ps, Object... args) throws SQLException {
        for (int i = 0; i < args.length; i++) {
            ps.setObject(i + 1, args[i]);
        }
    }

    /** 返回 null 表示无行；SQL 错误抛 SQLException（对应 Go QueryRow().Scan 的 err）。 */
    public <T> T one(String sql, RowMapper<T> mapper, Object... args) throws SQLException {
        try (Connection c = ds.getConnection(); PreparedStatement ps = c.prepareStatement(sql)) {
            bind(ps, args);
            try (ResultSet rs = ps.executeQuery()) {
                return rs.next() ? mapper.map(rs) : null;
            }
        }
    }

    /** 多行查询，mapper 在每行调用一次。 */
    public <T> List<T> query(String sql, RowMapper<T> mapper, Object... args) throws SQLException {
        List<T> out = new ArrayList<>();
        try (Connection c = ds.getConnection(); PreparedStatement ps = c.prepareStatement(sql)) {
            bind(ps, args);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    out.add(mapper.map(rs));
                }
            }
        }
        return out;
    }

    public int count(String sql, Object... args) throws SQLException {
        Integer v = one(sql, rs -> rs.getInt(1), args);
        return v == null ? 0 : v;
    }

    public String scalar(String sql, Object... args) throws SQLException {
        return one(sql, rs -> {
            String s = rs.getString(1);
            return rs.wasNull() ? null : s;
        }, args);
    }

    public List<String> strings(String sql, Object... args) throws SQLException {
        List<String> out = new ArrayList<>();
        try (Connection c = ds.getConnection(); PreparedStatement ps = c.prepareStatement(sql)) {
            bind(ps, args);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    String s = rs.getString(1);
                    out.add(rs.wasNull() ? "" : s);
                }
            }
        }
        return out;
    }

    public int exec(String sql, Object... args) throws SQLException {
        try (Connection c = ds.getConnection(); PreparedStatement ps = c.prepareStatement(sql)) {
            bind(ps, args);
            return ps.executeUpdate();
        }
    }

    /** 与 Go 的 INSERT + SELECT LAST_INSERT_ID() 对齐，且保证同一连接取到正确 ID。 */
    public long insertAndGetId(String sql, Object... args) throws SQLException {
        try (Connection c = ds.getConnection(); PreparedStatement ps = c.prepareStatement(sql)) {
            bind(ps, args);
            ps.executeUpdate();
            try (Statement s = c.createStatement(); ResultSet rs = s.executeQuery("SELECT LAST_INSERT_ID()")) {
                return rs.next() ? rs.getLong(1) : 0L;
            }
        }
    }

    /** 对应 Go 中「忽略错误」的 db.Exec(...)，不抛异常。 */
    public void execQuiet(String sql, Object... args) {
        try {
            exec(sql, args);
        } catch (SQLException ignored) {
            // Go 版同样忽略返回值与错误
        }
    }

    /** 忽略错误但返回受影响行数（清理器使用）。 */
    public int execQuietCount(String sql, Object... args) {
        try {
            return exec(sql, args);
        } catch (SQLException ignored) {
            return 0;
        }
    }

    public javax.sql.DataSource dataSource() {
        return ds;
    }
}
