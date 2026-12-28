// package main

// import (
// 	"os"
// 	"strings"
// 	"testing"

// 	"github.com/go-sql-driver/mysql"
// )

// func withEnv(t *testing.T, kv map[string]string, fn func()) {
// 	t.Helper()
// 	old := map[string]string{}
// 	keys := []string{"MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DB", "MYSQL_HOST", "MYSQL_PORT", "MYSQL_NET", "MYSQL_SOCKET", "MYSQL_PARAMS"}
// 	for _, k := range keys {
// 		old[k] = os.Getenv(k)
// 		os.Unsetenv(k)
// 	}
// 	for k, v := range kv {
// 		os.Setenv(k, v)
// 	}
// 	defer func() {
// 		for _, k := range keys {
// 			os.Unsetenv(k)
// 			if old[k] != "" {
// 				os.Setenv(k, old[k])
// 			}
// 		}
// 	}()
// 	fn()
// }

// func TestBuildDSNDefault(t *testing.T) {
// 	withEnv(t, map[string]string{}, func() {
// 		dsn := buildDSN()
// 		if !strings.Contains(dsn, "tcp(localhost:3306)") {
// 			t.Fatalf("默认应为 tcp localhost:3306, got %q", dsn)
// 		}
// 		if !strings.Contains(dsn, "agentchat:agentchat@") {
// 			t.Fatalf("默认账号密码应出现, got %q", dsn)
// 		}
// 		if !strings.Contains(dsn, "parseTime=true") || !strings.Contains(dsn, "charset=utf8mb4") {
// 			t.Fatalf("应含 parseTime/charset, got %q", dsn)
// 		}
// 	})
// }

// func TestBuildDSNSpecialPassword(t *testing.T) {
// 	secret := "p@ss:w/rd?x#"
// 	withEnv(t, map[string]string{"MYSQL_PASSWORD": secret}, func() {
// 		dsn := buildDSN()
// 		// 关键不是字面转义，而是驱动能把 DSN 解析回原密码（字符串拼接方案会在 @ 处截断）
// 		cfg, err := mysql.ParseDSN(dsn)
// 		if err != nil {
// 			t.Fatalf("生成的 DSN 应能被驱动解析: %v, dsn=%q", err, dsn)
// 		}
// 		if cfg.Passwd != secret {
// 			t.Fatalf("密码应往返一致: want %q got %q (dsn=%q)", secret, cfg.Passwd, dsn)
// 		}
// 	})
// }

// func TestBuildDSNUnixSocket(t *testing.T) {
// 	withEnv(t, map[string]string{
// 		"MYSQL_NET":    "unix",
// 		"MYSQL_SOCKET": "/run/mysqld/mysqld.sock",
// 		"MYSQL_USER":   "root",
// 		"MYSQL_PASSWORD": "",
// 	}, func() {
// 		dsn := buildDSN()
// 		if !strings.Contains(dsn, "unix(/run/mysqld/mysqld.sock)") {
// 			t.Fatalf("应走 unix socket, got %q", dsn)
// 		}
// 		cfg, err := mysql.ParseDSN(dsn)
// 		if err != nil || cfg.User != "root" || cfg.Passwd != "" {
// 			t.Fatalf("空密码 root 应正确解析, cfg=%+v err=%v dsn=%q", cfg, err, dsn)
// 		}
// 	})
// }

// func TestBuildDSNExplicitNetWithSocketDefault(t *testing.T) {
// 	withEnv(t, map[string]string{"MYSQL_SOCKET": "/var/lib/mysql/mysql.sock"}, func() {
// 		dsn := buildDSN()
// 		if !strings.Contains(dsn, "unix(/var/lib/mysql/mysql.sock)") {
// 			t.Fatalf("仅设 socket 也应自动切 unix, got %q", dsn)
// 		}
// 	})
// }

// func TestBuildDSNParams(t *testing.T) {
// 	withEnv(t, map[string]string{
// 		"MYSQL_HOST": "db.example.com",
// 		"MYSQL_PORT": "3307",
// 		"MYSQL_PARAMS": "allowNativePasswords=true,tls=false",
// 	}, func() {
// 		dsn := buildDSN()
// 		if !strings.Contains(dsn, "tcp(db.example.com:3307)") {
// 			t.Fatalf("自定义 host/port 应生效, got %q", dsn)
// 		}
// 		if !strings.Contains(dsn, "tls=false") {
// 			t.Fatalf("额外参数应透传, got %q", dsn)
// 		}
// 		cfg, err := mysql.ParseDSN(dsn)
// 		if err != nil || cfg.TLSConfig != "false" {
// 			t.Fatalf("tls 参数应被驱动识别, cfg=%+v err=%v", cfg, err)
// 		}
// 	})
// }
