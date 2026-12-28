package cn.agentchat.server;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

/** MariaDB 官方驱动 JDBC URL 契约：验证 MYSQL_* 环境变量语义与 Go buildDSN 对齐。 */
class DbInitTest {

    @Test
    void tcpUrlUsesMariadbSchemeAndLocalTimeZone() {
        Config cfg = Config.forTest("/tmp/ac", "127.0.0.1", "3306", "agentchat", "", "", "");
        String url = DbInit.buildJdbcUrl(cfg);
        assertEquals("jdbc:mariadb://127.0.0.1:3306/agentchat?connectionTimeZone=LOCAL", url);
    }

    @Test
    void unixSocketUsesLocalSocketNotJunixsocket() {
        Config cfg = Config.forTest("/tmp/ac", "127.0.0.1", "3306", "agentchat",
                "/run/mysqld/mysqld.sock", "", "");
        String url = DbInit.buildJdbcUrl(cfg);
        assertTrue(url.startsWith("jdbc:mariadb://localhost/agentchat?"), url);
        assertTrue(url.contains("localSocket=/run/mysqld/mysqld.sock"), url);
        assertFalse(url.contains("socketFactory"), url);
        assertFalse(url.contains("junixsocket"), url);
    }

    @Test
    void tlsMapsToMariadbSslMode() {
        Config cfg = Config.forTest("/tmp/ac", "127.0.0.1", "3306", "agentchat", "", "skip-verify", "");
        String url = DbInit.buildJdbcUrl(cfg);
        assertTrue(url.contains("sslMode=trust"), url);
        Config cfg2 = Config.forTest("/tmp/ac", "127.0.0.1", "3306", "agentchat", "", "false", "");
        assertTrue(DbInit.buildJdbcUrl(cfg2).contains("sslMode=disable"));
        Config cfg3 = Config.forTest("/tmp/ac", "127.0.0.1", "3306", "agentchat", "", "verify-full", "");
        assertTrue(DbInit.buildJdbcUrl(cfg3).contains("sslMode=verify-full"));
    }

    @Test
    void paramsCharsetLocAndGoOnlyKeys() {
        Config cfg = Config.forTest("/tmp/ac", "127.0.0.1", "3306", "agentchat", "", "",
                "charset=utf8mb4,loc=UTC,parseTime=true,allowNativePasswords=true");
        String url = DbInit.buildJdbcUrl(cfg);
        assertTrue(url.contains("connectionTimeZone=UTC"), url);
        assertTrue(url.contains("sessionVariables="), url);
        assertTrue(url.contains("character_set_client=utf8mb4"), url);
        assertFalse(url.contains("parseTime"), url);
        assertFalse(url.contains("allowNativePasswords"), url);
    }

    @Test
    void dbFreeMessageTypesMatchGo() {
        assertTrue(DbInit.dbFreeMessageType("online_list"));
        assertTrue(DbInit.dbFreeMessageType("agent_list"));
        assertTrue(DbInit.dbFreeMessageType("agent_status"));
        assertFalse(DbInit.dbFreeMessageType("say"));
    }
}
