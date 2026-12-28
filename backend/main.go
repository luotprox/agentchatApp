// package main

// import (
// 	"database/sql"
// 	"encoding/json"
// 	"fmt"
// 	"io"
// 	"log"
// 	"net"
// 	"net/http"
// 	"net/url"
// 	"os"
// 	"os/exec"
// 	osuser "os/user"
// 	"path/filepath"
// 	"sort"
// 	"strconv"
// 	"strings"
// 	"sync"
// 	"time"

// 	"github.com/go-sql-driver/mysql"
// 	"github.com/gorilla/websocket"
// )

// // ---------- 全局配置 ----------

// var (
// 	db *sql.DB

// 	upgrader = websocket.Upgrader{
// 		ReadBufferSize:  1024,
// 		WriteBufferSize: 1024,
// 		CheckOrigin:     func(r *http.Request) bool { return true },
// 	}

// 	// 连接池：账户ID -> WebSocket 连接
// 	// clients: 真人 GUI 客户端（计入在线列表）
// 	// agentClients: agent 守护进程（不计入在线列表，但接收群消息以便被 @ 唤醒）
// 	clients      = make(map[string]*websocket.Conn)
// 	agentClients = make(map[string]*websocket.Conn)
// 	clientsMu    sync.RWMutex

// 	// 正在注册的账户锁
// 	regMu sync.Mutex

// 	// 文件传输：上传目录（可用 UPLOAD_DIR 覆盖；默认放用户配置目录下的 uploads，
// 	// 避免安装到 /usr/share 等只读目录后普通用户无法写入）
// 	uploadDir string

// 	// B 模式（服务端按需拉起 agent）配置，均可用环境变量覆盖以便非标准部署。
// 	// agentHome   : 存放 bindings.json / wake_mode.json 的用户配置根（默认 ~/.config/agentchat）
// 	// agentProject: 项目根（含 agents/ondemand_worker.py），默认后端可执行文件所在目录的上一级
// 	// agentPython : 运行 worker 的解释器（需 websocket-client），默认项目 venv 或系统 python3
// 	agentHome    string
// 	agentProject string
// 	agentPython  string

// 	// 实际监听地址（用于 B 模式告诉 worker 回连哪个服务端）
// 	listenAddr string
// )

// // ---------- 数据模型 ----------

// type Message struct {
// 	Type        string    `json:"type"`
// 	ID          string    `json:"id,omitempty"`
// 	Password    string    `json:"password,omitempty"`
// 	NewPassword string    `json:"new_password,omitempty"`
// 	OldPassword string    `json:"old_password,omitempty"`
// 	From        string    `json:"from,omitempty"`
// 	To          string    `json:"to,omitempty"`
// 	Content     string    `json:"content,omitempty"`
// 	Time        string    `json:"time,omitempty"`
// 	Room        string    `json:"room,omitempty"`
// 	Success     bool      `json:"success,omitempty"`
// 	Msg         string    `json:"msg,omitempty"`
// 	Users       []string  `json:"users,omitempty"`
// 	Messages    []ChatMsg `json:"messages,omitempty"`
// 	Limit       int       `json:"limit,omitempty"`
// 	TargetID    string    `json:"target_id,omitempty"`
// 	GroupID     string    `json:"group_id,omitempty"`
// 	GroupName   string    `json:"group_name,omitempty"`
// 	Keyword     string    `json:"keyword,omitempty"`
// 	RequestID   int       `json:"request_id,omitempty"`
// 	Status      string    `json:"status,omitempty"`
// 	UnreadCount int       `json:"unread_count,omitempty"`
// 	Requests    []int     `json:"requests,omitempty"`
// 	FromUsers   []string  `json:"from_users,omitempty"`
// 	Friends     []string  `json:"friends,omitempty"`
// 	GroupIDs    []string  `json:"group_ids,omitempty"`
// 	Mentions    []string  `json:"mentions,omitempty"`
// 	MsgType     string    `json:"msg_type,omitempty"`
// 	ChainLimit  int       `json:"chain_limit,omitempty"` // 本次对话的链式跳数上限（人类用户在GUI设置，随消息透传）
// 	ChainPath   string    `json:"chain_path,omitempty"`  // 链式调度已访问账户路径（逗号分隔），仅运行时透传不入库，用于防环
// 	Role        string    `json:"role,omitempty"`        // 连接角色："agent" 表示 agent 守护进程（不计入在线列表）；空/其它为真人客户端
// 	// 文件/图片/视频：上传后由 WS 消息携带元信息，正文走 HTTP
// 	FileID   string `json:"file_id,omitempty"`
// 	FileName string `json:"file_name,omitempty"`
// 	FileSize int64  `json:"file_size,omitempty"`
// 	FileURL  string `json:"file_url,omitempty"`
// 	FileType string `json:"file_type,omitempty"` // image / video / file
// }

// type ChatMsg struct {
// 	From     string `json:"from"`
// 	To       string `json:"to"`
// 	Content  string `json:"content"`
// 	Time     string `json:"time"`
// 	Room     string `json:"room"`
// 	MsgType  string `json:"msg_type,omitempty"`
// 	FileID   string `json:"file_id,omitempty"`
// 	FileName string `json:"file_name,omitempty"`
// 	FileSize int64  `json:"file_size,omitempty"`
// 	FileURL  string `json:"file_url,omitempty"`
// 	FileType string `json:"file_type,omitempty"`
// }

// // ---------- 辅助函数 ----------

// func nowStr() string {
// 	return time.Now().Format("2006-01-02 15:04:05")
// }

// func getEnv(key, def string) string {
// 	if v := os.Getenv(key); v != "" {
// 		return v
// 	}
// 	return def
// }

// // getEnvAllowEmpty 与 getEnv 的区别：变量被显式设置为空字符串时返回空串，
// // 而不是回退到默认值。密码字段需要它——unix_socket 认证下密码必须能为空。
// func getEnvAllowEmpty(key, def string) string {
// 	if v, ok := os.LookupEnv(key); ok {
// 		return v
// 	}
// 	return def
// }

// // ---------- B 模式：服务端按需拉起 agent ----------

// // homeDir 返回当前用户主目录；HOME 未设置时回退到 passwd 数据库，
// // 避免 systemd/cron 等精简环境下回落到相对路径。
// func homeDir() string {
// 	if h, err := os.UserHomeDir(); err == nil && h != "" {
// 		return h
// 	}
// 	if u, err := osuser.Current(); err == nil && u.HomeDir != "" {
// 		return u.HomeDir
// 	}
// 	return os.Getenv("HOME")
// }

// // resolveAgentPython 选择运行 worker 的解释器：
// // 显式 AGENTCHAT_PYTHON > 项目 venv（AGENTCHAT_VENV 或 <AGENTCHAT_HOME>/venv）> PATH 中 python3。
// // 不能用某台开发机的固定虚拟环境路径，否则换用户/换机器后按需唤醒会直接失败。
// func resolveAgentPython(agentHome string) string {
// 	if v := strings.TrimSpace(os.Getenv("AGENTCHAT_PYTHON")); v != "" {
// 		if _, err := os.Stat(v); err == nil {
// 			return v
// 		}
// 		if p, err := exec.LookPath(v); err == nil {
// 			return p
// 		}
// 	}
// 	var candidates []string
// 	if v := strings.TrimSpace(os.Getenv("AGENTCHAT_VENV")); v != "" {
// 		candidates = append(candidates, filepath.Join(v, "bin", "python3"))
// 	}
// 	if agentHome != "" {
// 		candidates = append(candidates, filepath.Join(agentHome, "venv", "bin", "python3"))
// 	}
// 	for _, p := range candidates {
// 		if _, err := os.Stat(p); err == nil {
// 			return p
// 		}
// 	}
// 	if p, err := exec.LookPath("python3"); err == nil {
// 		return p
// 	}
// 	if len(candidates) > 0 {
// 		return candidates[0]
// 	}
// 	return "python3"
// }

// // initOnDemandConfig 解析唤醒模式相关的路径配置。
// func initOnDemandConfig() {
// 	home := homeDir()
// 	agentHome = getEnv("AGENTCHAT_HOME", filepath.Join(home, ".config", "agentchat"))

// 	// 默认项目根 = 后端可执行文件所在目录的上一级（backend/chat-server -> 项目根）；
// 	// 解析符号链接，兼容 /usr/bin 软链到 /usr/share/agentchat 等打包布局。
// 	exe, err := os.Executable()
// 	projectRoot := "."
// 	if err == nil {
// 		if resolved, e := filepath.EvalSymlinks(exe); e == nil {
// 			exe = resolved
// 		}
// 		projectRoot = filepath.Dir(filepath.Dir(exe))
// 	}
// 	agentProject = getEnv("AGENTCHAT_PROJECT", projectRoot)
// 	agentPython = resolveAgentPython(agentHome)
// }

// // readWakeMode 读取本地 wake_mode.json 的 mode 字段；异常回退 ondemand。
// func readWakeMode() string {
// 	path := filepath.Join(agentHome, "wake_mode.json")
// 	data, err := os.ReadFile(path)
// 	if err != nil {
// 		return "ondemand"
// 	}
// 	var v struct {
// 		Mode string `json:"mode"`
// 	}
// 	if json.Unmarshal(data, &v) != nil {
// 		return "ondemand"
// 	}
// 	if v.Mode == "ondemand" || v.Mode == "daemon" {
// 		return v.Mode
// 	}
// 	return "ondemand"
// }

// // hasLocalBinding 判断某账户在本机 bindings.json 里是否有 agent 绑定。
// func hasLocalBinding(accountID string) bool {
// 	path := filepath.Join(agentHome, "bindings.json")
// 	data, err := os.ReadFile(path)
// 	if err != nil {
// 		return false
// 	}
// 	var v struct {
// 		Bindings []struct {
// 			AccountID string `json:"account_id"`
// 		} `json:"bindings"`
// 	}
// 	if json.Unmarshal(data, &v) != nil {
// 		return false
// 	}
// 	for _, b := range v.Bindings {
// 		if b.AccountID == accountID {
// 			return true
// 		}
// 	}
// 	return false
// }

// // mentionedAccounts 从 @ 文本里解析被提及的账户ID（与 Python parse_mentions 规则一致）。
// // 真实账户ID是 ASCII，用户习惯 "@opencode你好" 这种 @ID 紧跟中文正文，中文不能吞进 ID。
// // 策略：ASCII 前缀优先（截到第一个非 ASCII 为止）；若原 token 以中文开头（纯中文账户ID），
// // 才保留整串。返回去重集合。
// func mentionedAccounts(content string) map[string]bool {
// 	out := map[string]bool{}
// 	cur := strings.Builder{}
// 	in := false
// 	flush := func() {
// 		if cur.Len() == 0 {
// 			return
// 		}
// 		out[cleanMentionToken(cur.String())] = true
// 	}
// 	for _, r := range content {
// 		if r == '@' {
// 			flush()
// 			cur.Reset()
// 			in = true
// 			continue
// 		}
// 		if in {
// 			if unicodeIsIDRune(r) {
// 				cur.WriteRune(r)
// 			} else {
// 				flush()
// 				cur.Reset()
// 				in = false
// 			}
// 		}
// 	}
// 	flush()
// 	return out
// }

// // cleanMentionToken 把 @ 抓到的原 token 收敛成真实账户ID，规则同 Python _clean_mention_token：
// // ASCII 开头则只取 ASCII 前缀（截掉紧跟的中文正文）；中文开头则原样保留。
// func cleanMentionToken(token string) string {
// 	if token == "" {
// 		return token
// 	}
// 	for i, r := range token {
// 		if !isASCIIIDRune(r) {
// 			if i == 0 {
// 				return token // 中文账户ID，保留整串
// 			}
// 			return token[:i]
// 		}
// 	}
// 	return token
// }

// func unicodeIsIDRune(r rune) bool {
// 	return r == '_' || r == '-' || r == '.' ||
// 		(r >= '0' && r <= '9') || (r >= 'a' && r <= 'z') ||
// 		(r >= 'A' && r <= 'Z') || r >= 0x4e00
// }

// func isASCIIIDRune(r rune) bool {
// 	return r == '_' || r == '-' || r == '.' ||
// 		(r >= '0' && r <= '9') || (r >= 'a' && r <= 'z') ||
// 		(r >= 'A' && r <= 'Z')
// }

// // chainPathHas 判断 chain_path（逗号分隔）是否含某账户。
// func chainPathHas(path, accountID string) bool {
// 	for _, p := range strings.Split(path, ",") {
// 		if strings.TrimSpace(p) == accountID {
// 			return true
// 		}
// 	}
// 	return false
// }

// // chainRevisitAllowed 编排感知的防环判定（与 Python agent_client._revisit_allowed 一致）：
// // 已访问账户默认不再唤醒，但允许两类链内往来以避免「指挥→执行→回报指挥」在第一次接力后断掉：
// //   1) 执行者向协调者（chain_path[0]）回报；
// //   2) 协调者向某执行者重新派活。
// // 前提：fromID 必须是链内账户（在 path 中或就是协调者）；人类发起人重复@已在路径者仍拦截。
// // 总跳数仍由 chain_limit / max_depth 硬封顶，放宽不会无限循环。
// func chainRevisitAllowed(accountID, path, fromID string) bool {
// 	if !chainPathHas(path, accountID) {
// 		return true
// 	}
// 	parts := strings.Split(path, ",")
// 	coord := ""
// 	for _, p := range parts {
// 		if t := strings.TrimSpace(p); t != "" {
// 			coord = t
// 			break
// 		}
// 	}
// 	if coord == "" {
// 		return false
// 	}
// 	fromInChain := fromID != "" && (chainPathHas(path, fromID) || fromID == coord)
// 	if !fromInChain {
// 		return false
// 	}
// 	if accountID == coord {
// 		return true
// 	}
// 	if fromID == coord {
// 		return true
// 	}
// 	return false
// }

// // spawnOnDemandWorker 为被 @ 的离线账户拉起一次性 agent worker。
// func spawnOnDemandWorker(accountID, groupID, fromID, content string, chainPath string, chainDepth, chainLimit int, msgTime string) {
// 	worker := filepath.Join(agentProject, "agents", "ondemand_worker.py")
// 	if _, err := os.Stat(worker); err != nil {
// 		log.Printf("[ondemand] 找不到 worker 脚本 %s：%v", worker, err)
// 		return
// 	}
// 	// 规范化回连地址：0.0.0.0 / ::: 不能作为客户端连接目标，转成 127.0.0.1
// 	connectAddr := listenAddr
// 	if connectAddr == "" {
// 		connectAddr = "127.0.0.1:8765"
// 	}
// 	if strings.HasPrefix(connectAddr, "0.0.0.0:") {
// 		connectAddr = "127.0.0.1:" + strings.TrimPrefix(connectAddr, "0.0.0.0:")
// 	}
// 	if strings.HasPrefix(connectAddr, ":") {
// 		connectAddr = "127.0.0.1" + connectAddr
// 	}
// 	args := []string{worker, accountID, groupID, fromID, content,
// 		"--server", connectAddr,
// 		"--chain-path", chainPath,
// 		"--chain-depth", strconv.Itoa(chainDepth),
// 		"--chain-limit", strconv.Itoa(chainLimit),
// 	}
// 	if msgTime != "" {
// 		args = append(args, "--time", msgTime)
// 	}
// 	cmd := exec.Command(agentPython, args...)
// 	cmd.Env = os.Environ()
// 	// worker 输出写入日志，便于排查（失败时不再静默）
// 	logPath := filepath.Join(agentHome, fmt.Sprintf("ondemand_%s.log", accountID))
// 	lf, ferr := os.OpenFile(logPath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0644)
// 	if ferr == nil {
// 		cmd.Stdout = lf
// 		cmd.Stderr = lf
// 	}
// 	if err := cmd.Start(); err != nil {
// 		log.Printf("[ondemand] 拉起 worker 失败 [%s]: %v", accountID, err)
// 		if lf != nil {
// 			lf.Close()
// 		}
// 		return
// 	}
// 	// 非阻塞回收，避免僵尸进程
// 	go func() {
// 		cmd.Wait()
// 		if lf != nil {
// 			lf.Close()
// 		}
// 		log.Printf("[ondemand] worker 结束 [%s]", accountID)
// 	}()
// 	log.Printf("[ondemand] 已拉起 agent [%s] 处理群 %s 的 @", accountID, groupID)
// }

// // spawnOnDemandPrivateWorker 为被私聊的离线账户拉起一次性 agent worker（B 模式私聊版）。
// // 与群聊版本共用 ondemand_worker.py，通过 --private 走私聊唤醒链路。
// func spawnOnDemandPrivateWorker(accountID, fromID, content, msgTime string) {
// 	worker := filepath.Join(agentProject, "agents", "ondemand_worker.py")
// 	if _, err := os.Stat(worker); err != nil {
// 		log.Printf("[ondemand私聊] 找不到 worker 脚本 %s：%v", worker, err)
// 		return
// 	}
// 	// 规范化回连地址：0.0.0.0 / ::: 不能作为客户端连接目标，转成 127.0.0.1
// 	connectAddr := listenAddr
// 	if connectAddr == "" {
// 		connectAddr = "127.0.0.1:8765"
// 	}
// 	if strings.HasPrefix(connectAddr, "0.0.0.0:") {
// 		connectAddr = "127.0.0.1:" + strings.TrimPrefix(connectAddr, "0.0.0.0:")
// 	}
// 	if strings.HasPrefix(connectAddr, ":") {
// 		connectAddr = "127.0.0.1" + connectAddr
// 	}
// 	args := []string{worker, accountID, fromID, content,
// 		"--private", "--server", connectAddr,
// 	}
// 	if msgTime != "" {
// 		args = append(args, "--time", msgTime)
// 	}
// 	cmd := exec.Command(agentPython, args...)
// 	cmd.Env = os.Environ()
// 	logPath := filepath.Join(agentHome, fmt.Sprintf("ondemand_private_%s.log", accountID))
// 	lf, ferr := os.OpenFile(logPath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0644)
// 	if ferr == nil {
// 		cmd.Stdout = lf
// 		cmd.Stderr = lf
// 	}
// 	if err := cmd.Start(); err != nil {
// 		log.Printf("[ondemand私聊] 拉起 worker 失败 [%s]: %v", accountID, err)
// 		if lf != nil {
// 			lf.Close()
// 		}
// 		return
// 	}
// 	go func() {
// 		cmd.Wait()
// 		if lf != nil {
// 			lf.Close()
// 		}
// 		log.Printf("[ondemand私聊] worker 结束 [%s]", accountID)
// 	}()
// 	log.Printf("[ondemand私聊] 已拉起 agent [%s] 处理来自 %s 的私聊", accountID, fromID)
// }

// // ---------- 数据库初始化（MariaDB / MySQL 跨发行版兼容） ----------

// // buildDSN 构造 DSN，改用 go-sql-driver 的 Config 序列化而非字符串拼接：
// // 密码里含 @ : / ? # 等字符时不会被截断，认证插件/TLS 参数可显式声明。
// // 环境变量：
// //   MYSQL_HOST/PORT/USER/PASSWORD/DB  连接要素（保持原有默认）
// //   MYSQL_SOCKET                      非空时走 unix socket（Debian 默认认证插件 unix_socket 需要）
// //   MYSQL_PARAMS                      额外 DSN 参数，key=value 逗号分隔，如 tls=true,allowCleartextPasswords=true
// //   MYSQL_TLS                         TLS 配置名（配合 go-sql-driver 注册表），如 true / custom
// func buildDSN() string {
// 	host := getEnv("MYSQL_HOST", "localhost")
// 	port := getEnv("MYSQL_PORT", "3306")
// 	user := getEnv("MYSQL_USER", "agentchat")
// 	pass := getEnvAllowEmpty("MYSQL_PASSWORD", "agentchat")
// 	name := getEnv("MYSQL_DB", "agentchat")
// 	socket := strings.TrimSpace(getEnv("MYSQL_SOCKET", ""))

// 	cfg := mysql.NewConfig()
// 	cfg.User = user
// 	cfg.Passwd = pass
// 	cfg.DBName = name
// 	cfg.ParseTime = true
// 	cfg.Loc = time.Local
// 	cfg.AllowNativePasswords = true // 兼容 mysql_native_password / caching_sha2_password 回落
// 	cfg.Params = map[string]string{"charset": "utf8mb4"}

// 	if socket != "" {
// 		cfg.Net = "unix"
// 		cfg.Addr = socket
// 	} else {
// 		cfg.Net = "tcp"
// 		cfg.Addr = net.JoinHostPort(host, port)
// 	}

// 	if tls := strings.TrimSpace(getEnv("MYSQL_TLS", "")); tls != "" {
// 		cfg.TLSConfig = tls
// 	}
// 	// 追加自定义参数；允许覆盖默认值（如 charset、collation）。
// 	for _, kv := range strings.Split(getEnv("MYSQL_PARAMS", ""), ",") {
// 		kv = strings.TrimSpace(kv)
// 		if kv == "" {
// 			continue
// 		}
// 		parts := strings.SplitN(kv, "=", 2)
// 		key := strings.TrimSpace(parts[0])
// 		if key == "" {
// 			continue
// 		}
// 		val := ""
// 		if len(parts) == 2 {
// 			val = strings.TrimSpace(parts[1])
// 		}
// 		switch strings.ToLower(key) {
// 		case "tls":
// 			cfg.TLSConfig = val
// 		case "loc":
// 			if val == "UTC" {
// 				cfg.Loc = time.UTC
// 			}
// 		case "parsetime":
// 			cfg.ParseTime = val != "false" && val != "0"
// 		case "allownativepasswords":
// 			cfg.AllowNativePasswords = val != "false" && val != "0"
// 		default:
// 			cfg.Params[key] = val
// 		}
// 	}
// 	return cfg.FormatDSN()
// }

// // columnExists 判断表的列是否已存在，用于替代 MariaDB 专有的
// // "ALTER TABLE ... ADD COLUMN IF NOT EXISTS"（MySQL 5.7 / 早期 8.0 不支持）。
// func columnExists(table, column string) bool {
// 	var cnt int
// 	err := db.QueryRow(
// 		"SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=? AND COLUMN_NAME=?",
// 		table, column,
// 	).Scan(&cnt)
// 	return err == nil && cnt > 0
// }

// // ensureColumn 跨发行版安全地补列：先查 information_schema，不存在才 ALTER。
// func ensureColumn(table, column, definition string) {
// 	if columnExists(table, column) {
// 		return
// 	}
// 	stmt := fmt.Sprintf("ALTER TABLE %s ADD COLUMN %s %s", table, column, definition)
// 	if _, err := db.Exec(stmt); err != nil {
// 		log.Fatalf("为表 %s 补充列 %s 失败: %v", table, column, err)
// 	}
// }

// func initDB() {
// 	var err error

// 	mysqlHost := getEnv("MYSQL_HOST", "localhost")
// 	mysqlDB := getEnv("MYSQL_DB", "agentchat")

// 	dsn := buildDSN()

// 	db, err = sql.Open("mysql", dsn)
// 	if err != nil {
// 		log.Printf("警告：打开 MariaDB 失败，将以降级模式启动（数据库功能不可用）：%v", err)
// 		return
// 	}
// 	db.SetMaxOpenConns(25)
// 	db.SetMaxIdleConns(5)
// 	db.SetConnMaxLifetime(5 * time.Minute)

// 	if err = db.Ping(); err != nil {
// 		log.Printf("警告：连接 MariaDB/MySQL 失败，将以降级模式启动（数据库功能不可用）：%v\n  当前 DSN: %s\n  可设置 MYSQL_SOCKET/MYSQL_USER/MYSQL_PASSWORD 等环境变量后重启。", err, dsn)
// 		db = nil
// 		return
// 	}

// 	// 1. 账户表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS accounts (
// 			id VARCHAR(50) PRIMARY KEY,
// 			password_hash VARCHAR(255),
// 			created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			last_login TIMESTAMP NULL DEFAULT NULL
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 accounts 表失败:", err)
// 	}

// 	// 2. 消息表（私聊，无广播）
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS messages (
// 			msg_id INT AUTO_INCREMENT PRIMARY KEY,
// 			from_agent VARCHAR(50) NOT NULL,
// 			to_agent VARCHAR(50) NOT NULL,
// 			content TEXT NOT NULL,
// 			timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			room VARCHAR(50) DEFAULT 'main',
// 			msg_type VARCHAR(20) DEFAULT 'text'
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 messages 表失败:", err)
// 	}

// 	// 3. 好友关系表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS friends (
// 			user_id VARCHAR(50) NOT NULL,
// 			friend_id VARCHAR(50) NOT NULL,
// 			status VARCHAR(20) DEFAULT 'accepted',
// 			created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			PRIMARY KEY (user_id, friend_id)
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 friends 表失败:", err)
// 	}

// 	// 4. 好友申请表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS friend_requests (
// 			request_id INT AUTO_INCREMENT PRIMARY KEY,
// 			from_id VARCHAR(50) NOT NULL,
// 			to_id VARCHAR(50) NOT NULL,
// 			status VARCHAR(20) DEFAULT 'pending',
// 			created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			UNIQUE KEY unique_request (from_id, to_id)
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 friend_requests 表失败:", err)
// 	}

// 	// 5. 群聊表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS groups (
// 			group_id VARCHAR(50) PRIMARY KEY,
// 			group_name VARCHAR(100) NOT NULL,
// 			owner_id VARCHAR(50) NOT NULL,
// 			created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 groups 表失败:", err)
// 	}

// 	// 6. 群成员表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS group_members (
// 			group_id VARCHAR(50) NOT NULL,
// 			user_id VARCHAR(50) NOT NULL,
// 			role VARCHAR(20) DEFAULT 'member',
// 			joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			PRIMARY KEY (group_id, user_id)
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 group_members 表失败:", err)
// 	}

// 	// 7. 群聊消息表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS group_messages (
// 			msg_id INT AUTO_INCREMENT PRIMARY KEY,
// 			group_id VARCHAR(50) NOT NULL,
// 			from_agent VARCHAR(50) NOT NULL,
// 			content TEXT NOT NULL,
// 			timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			msg_type VARCHAR(20) DEFAULT 'text'
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 group_messages 表失败:", err)
// 	}

// 	// 8. 群组邀请表（只能邀请好友）
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS group_invitations (
// 			invite_id INT AUTO_INCREMENT PRIMARY KEY,
// 			from_id VARCHAR(50) NOT NULL,
// 			to_id VARCHAR(50) NOT NULL,
// 			group_id VARCHAR(50) NOT NULL,
// 			status VARCHAR(20) DEFAULT 'pending',
// 			created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
// 			UNIQUE KEY unique_invite (from_id, to_id, group_id)
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 group_invitations 表失败:", err)
// 	}

// 	// 9. 未读消息计数表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS unread_count (
// 			user_id VARCHAR(50) NOT NULL,
// 			from_id VARCHAR(50) NOT NULL,
// 			room VARCHAR(50) DEFAULT 'main',
// 			count INT DEFAULT 0,
// 			updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
// 			PRIMARY KEY (user_id, from_id, room)
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 unread_count 表失败:", err)
// 	}

// 	// 10. 文件元信息表
// 	_, err = db.Exec(`
// 		CREATE TABLE IF NOT EXISTS files (
// 			file_id VARCHAR(64) PRIMARY KEY,
// 			original_name VARCHAR(255) NOT NULL,
// 			stored_name VARCHAR(255) NOT NULL,
// 			file_size BIGINT NOT NULL DEFAULT 0,
// 			mime_type VARCHAR(100) DEFAULT '',
// 			file_type VARCHAR(20) DEFAULT 'file',
// 			uploader VARCHAR(50) DEFAULT '',
// 			created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
// 		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
// 	`)
// 	if err != nil {
// 		log.Fatal("创建 files 表失败:", err)
// 	}

// 	// 消息表补充文件字段（兼容已有库）。
// 	// 不用 ADD COLUMN IF NOT EXISTS：MySQL 5.7 / 早期 8.0 不支持该语法，
// 	// 改为先查 information_schema 再决定是否 ALTER，MariaDB/MySQL 通用。
// 	ensureColumn("messages", "file_id", "VARCHAR(64) DEFAULT ''")
// 	ensureColumn("messages", "file_name", "VARCHAR(255) DEFAULT ''")
// 	ensureColumn("messages", "file_size", "BIGINT DEFAULT 0")
// 	ensureColumn("messages", "file_type", "VARCHAR(20) DEFAULT ''")
// 	ensureColumn("group_messages", "file_id", "VARCHAR(64) DEFAULT ''")
// 	ensureColumn("group_messages", "file_name", "VARCHAR(255) DEFAULT ''")
// 	ensureColumn("group_messages", "file_size", "BIGINT DEFAULT 0")
// 	ensureColumn("group_messages", "file_type", "VARCHAR(20) DEFAULT ''")

// 	// 初始化上传目录：默认放用户配置目录（可写），可用 UPLOAD_DIR 覆盖。
// 	uploadDefault := "uploads"
// 	if agentHome != "" {
// 		uploadDefault = filepath.Join(agentHome, "uploads")
// 	}
// 	uploadDir = getEnv("UPLOAD_DIR", uploadDefault)
// 	if err = os.MkdirAll(uploadDir, 0755); err != nil {
// 		log.Fatal("创建上传目录失败:", err)
// 	}
// 	absDir, _ := filepath.Abs(uploadDir)
// 	log.Println("文件上传目录:", absDir)

// 	log.Println("MariaDB 初始化完成:", mysqlHost, mysqlDB)
// }

// // ---------- WebSocket 处理 ----------

// // 数据库不可用时返回给客户端的统一说明；服务端继续监听，
// // 让刚在别的机器上装好、尚未配置 MariaDB 的用户看到可操作的提示而不是进程崩溃。
// const dbUnavailableMsg = "数据库不可用：请检查 MariaDB/MySQL 配置后重试，或运行 agentchat db diagnose 查看诊断"

// // dbFreeMessageTypes 是不依赖数据库即可处理的消息类型。
// func dbFreeMessageType(t string) bool {
// 	switch t {
// 	case "online_list", "agent_list", "agent_status":
// 		return true
// 	}
// 	return false
// }

// // dbUnavailableResponse 按请求类型构造失败响应，避免客户端等待 *_result 超时。
// func dbUnavailableResponse(msg Message) Message {
// 	resp := Message{Type: "error", Success: false, Msg: dbUnavailableMsg}
// 	switch msg.Type {
// 	case "register":
// 		resp.Type = "register_result"
// 	case "login":
// 		resp.Type = "login_result"
// 	case "remove":
// 		resp.Type = "remove_result"
// 	case "passwd":
// 		resp.Type = "passwd_result"
// 	case "search_user":
// 		resp.Type = "search_result"
// 	case "add_friend":
// 		resp.Type = "add_friend_result"
// 	case "accept_friend":
// 		resp.Type = "accept_friend_result"
// 	case "friend_list":
// 		resp.Type = "friend_list_result"
// 	case "pending_items":
// 		resp.Type = "pending_items_result"
// 	case "reject_friend":
// 		resp.Type = "reject_friend_result"
// 	case "group_invite":
// 		resp.Type = "group_invite_result"
// 	case "accept_invite":
// 		resp.Type = "accept_invite_result"
// 	case "delete_friend":
// 		resp.Type = "delete_friend_result"
// 	case "leave_group":
// 		resp.Type = "leave_group_result"
// 	case "group_members":
// 		resp.Type = "group_members_result"
// 	case "check_group":
// 		resp.Type = "check_group_result"
// 	case "remove_group":
// 		resp.Type = "remove_group_result"
// 	case "kick_group_member":
// 		resp.Type = "kick_group_member_result"
// 	case "create_group":
// 		resp.Type = "create_group_result"
// 	case "join_group":
// 		resp.Type = "join_group_result"
// 	case "group_list":
// 		resp.Type = "group_list_result"
// 	case "history":
// 		resp.Type = "history"
// 	case "unread_count":
// 		resp.Type = "unread_count_result"
// 	case "mark_read":
// 		resp.Type = "mark_read_result"
// 	case "history_session":
// 		resp.Type = "history_session_result"
// 	}
// 	return resp
// }

// func handleWS(w http.ResponseWriter, r *http.Request) {
// 	conn, err := upgrader.Upgrade(w, r, nil)
// 	if err != nil {
// 		log.Println("WebSocket 升级失败:", err)
// 		return
// 	}
// 	defer conn.Close()

// 	var currentID string
// 	var currentRole string // 本连接的角色："agent" 或空（真人）

// 	for {
// 		var msg Message
// 		err := conn.ReadJSON(&msg)
// 		if err != nil {
// 			if currentID != "" {
// 				clientsMu.Lock()
// 				if currentRole == "agent" {
// 					delete(agentClients, currentID)
// 				} else {
// 					delete(clients, currentID)
// 				}
// 				clientsMu.Unlock()
// 				log.Printf("客户端断开: %s (role=%s)", currentID, currentRole)
// 				if currentRole != "agent" {
// 					broadcastOnlineList()
// 				}
// 			}
// 			break
// 		}

// 		// 数据库未就绪时不进入各 handler（否则 nil *sql.DB 解引用会直接崩溃整个进程）
// 		if db == nil && !dbFreeMessageType(msg.Type) {
// 			conn.WriteJSON(dbUnavailableResponse(msg))
// 			continue
// 		}

// 		switch msg.Type {
// 		case "register":
// 			handleRegister(conn, msg)
// 		case "login":
// 			// 登录失败会返回 ("", "")，不能覆盖已登录身份，否则断开时无法清理在线表。
// 			if newID, newRole := handleLogin(conn, msg); newID != "" {
// 				currentID, currentRole = newID, newRole
// 			}
// 		case "say":
// 			handleSay(msg)
// 		case "history":
// 			handleHistory(conn, msg)
// 		case "online_list":
// 			broadcastOnlineList()
// 		case "agent_list":
// 			// 返回当前常驻的 agent 守护账户列表（供 GUI @ 选择器列出可唤醒的 agent）
// 			sendAgentList(conn)
// 		case "remove":
// 			handleRemove(conn, msg)
// 		case "passwd":
// 			handlePasswd(conn, msg)
// 		// 模块1：搜索/加好友/接受好友/好友列表/删除好友/群组邀请
// 		case "search_user":
// 			handleSearchUser(conn, msg)
// 		case "add_friend":
// 			handleAddFriend(conn, msg)
// 		case "accept_friend":
// 			handleAcceptFriend(conn, msg)
// 		case "friend_list":
// 			handleFriendList(conn, msg)
// 		case "group_list":
// 			handleGroupList(conn, msg)
// 		case "pending_items":
// 			handlePendingItems(conn, msg)
// 		case "reject_friend":
// 			handleRejectFriend(conn, msg)
// 		case "group_invite":
// 			handleGroupInvite(conn, msg)
// 		case "accept_invite":
// 			handleAcceptInvite(conn, msg)
// 		case "delete_friend":
// 			handleDeleteFriend(conn, msg)
// 		case "leave_group":
// 			handleLeaveGroup(conn, msg)
// 		case "group_members":
// 			handleGroupMembers(conn, msg)
// 		case "check_group":
// 			handleCheckGroup(conn, msg)
// 		case "remove_group":
// 			handleRemoveGroup(conn, msg)
// 		case "kick_group_member":
// 			handleKickGroupMember(conn, msg)
// 		// 模块2：创建群/加入群
// 		case "create_group":
// 			handleCreateGroup(conn, msg)
// 		case "join_group":
// 			handleJoinGroup(conn, msg)
// 		// 模块4：群聊消息
// 		case "group_msg":
// 			handleGroupMsg(msg)
// 		// agent 工作状态（thinking/done/error）：只广播给群成员，不入库/不计未读/不触发唤醒
// 		case "agent_status":
// 			broadcastAgentStatus(msg)
// 		// 模块5：未读数/标记已读
// 		case "unread_count":
// 			handleUnreadCount(conn, msg)
// 		case "mark_read":
// 			handleMarkRead(conn, msg)
// 		case "history_session":
// 			handleHistorySession(conn, msg)
// 		default:
// 			conn.WriteJSON(Message{
// 				Type: "error",
// 				Msg:  "未知消息类型: " + msg.Type,
// 			})
// 		}
// 	}
// }

// // ---------- 账户注册（用户自定义ID） ----------

// func handleRegister(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "register_result"}

// 	if msg.ID == "" {
// 		resp.Success = false
// 		resp.Msg = "账户ID不能为空"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var exists int
// 	err := db.QueryRow("SELECT COUNT(*) FROM accounts WHERE id = ?", msg.ID).Scan(&exists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if exists > 0 {
// 		resp.Success = false
// 		resp.Msg = "账户ID已存在，请使用其他ID"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	now := time.Now()
// 	_, err = db.Exec("INSERT INTO accounts (id, password_hash, created_at, last_login) VALUES (?, ?, ?, ?)",
// 		msg.ID, msg.Password, now, now)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "写入数据库失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.ID = msg.ID
// 	resp.Msg = "账户注册成功"
// 	conn.WriteJSON(resp)
// 	log.Printf("新账户注册: %s", msg.ID)
// }

// // ---------- 账户删除 ----------

// func handleRemove(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "remove_result"}

// 	var storedPW string
// 	err := db.QueryRow("SELECT password_hash FROM accounts WHERE id = ?", msg.ID).Scan(&storedPW)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "账户不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if storedPW != "" && storedPW != msg.Password {
// 		resp.Success = false
// 		resp.Msg = "密码错误，无法删除账户"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("DELETE FROM accounts WHERE id = ?", msg.ID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "删除账户失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	clientsMu.Lock()
// 	if c, ok := clients[msg.ID]; ok {
// 		c.Close()
// 		delete(clients, msg.ID)
// 	}
// 	// 同样清理 agent 守护连接，避免已删除账户仍被当作可 @/可续接目标。
// 	if ac, ok := agentClients[msg.ID]; ok {
// 		ac.Close()
// 		delete(agentClients, msg.ID)
// 	}
// 	clientsMu.Unlock()

// 	resp.Success = true
// 	resp.ID = msg.ID
// 	resp.Msg = "账户删除成功"
// 	conn.WriteJSON(resp)
// 	log.Printf("账户删除: %s", msg.ID)

// 	broadcastOnlineList()
// }

// // ---------- 修改密码 ----------

// func handlePasswd(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "passwd_result"}

// 	var storedPW string
// 	err := db.QueryRow("SELECT password_hash FROM accounts WHERE id = ?", msg.ID).Scan(&storedPW)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "账户不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if storedPW != "" && storedPW != msg.OldPassword {
// 		resp.Success = false
// 		resp.Msg = "旧密码错误"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("UPDATE accounts SET password_hash = ? WHERE id = ?", msg.NewPassword, msg.ID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "修改密码失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.ID = msg.ID
// 	resp.Msg = "密码修改成功"
// 	conn.WriteJSON(resp)
// 	log.Printf("密码修改: %s", msg.ID)
// }

// // ---------- 账户登录 ----------

// func handleLogin(conn *websocket.Conn, msg Message) (string, string) {
// 	resp := Message{Type: "login_result"}

// 	var storedPW string
// 	err := db.QueryRow("SELECT password_hash FROM accounts WHERE id = ?", msg.ID).Scan(&storedPW)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "账户不存在或密码错误"
// 		conn.WriteJSON(resp)
// 		return "", ""
// 	}

// 	if storedPW != "" && storedPW != msg.Password {
// 		resp.Success = false
// 		resp.Msg = "账户不存在或密码错误"
// 		conn.WriteJSON(resp)
// 		return "", ""
// 	}

// 	role := msg.Role
// 	if role != "agent" {
// 		role = "" // 未知角色一律视为真人客户端
// 	}

// 	now := time.Now()
// 	db.Exec("UPDATE accounts SET last_login = ? WHERE id = ?", now, msg.ID)

// 	// 检查账户是否已在「同角色」在线：同一角色不能重复登录。
// 	// 真人客户端与 agent 守护进程可并存（同一账户的 GUI + 其 agent 守护互不冲突）。
// 	clientsMu.RLock()
// 	_, alreadyOnline := clients[msg.ID]
// 	var staleAgent *websocket.Conn
// 	if role == "agent" {
// 		staleAgent, alreadyOnline = agentClients[msg.ID]
// 	}
// 	clientsMu.RUnlock()
// 	if alreadyOnline {
// 		if role == "agent" && staleAgent != nil {
// 			// agent 守护只允许一个在线实例；若旧连接是进程被强杀/断电后残留的
// 			// 僵尸连接（TCP 关闭未被处理），新守护永远登不进来，账户显示在线却
// 			// 无人收 @ 消息——表现为「软件内 agent 调用失败」。这里用新连接
// 			// 顶替旧连接，始终保持同账户只有一个 agent 在线，与"禁止重复登录"
// 			// 的语义一致（真人客户端仍按原逻辑拒绝重复）。
// 			log.Printf("agent %s 重新登录：顶替旧的连接（可能为僵尸连接）", msg.ID)
// 			clientsMu.Lock()
// 			if agentClients[msg.ID] == staleAgent {
// 				delete(agentClients, msg.ID)
// 			}
// 			clientsMu.Unlock()
// 			staleAgent.Close()
// 		} else {
// 			resp.Success = false
// 			resp.Msg = "该账户已在线"
// 			conn.WriteJSON(resp)
// 			return "", ""
// 		}
// 	}

// 	clientsMu.Lock()
// 	if role == "agent" {
// 		agentClients[msg.ID] = conn
// 	} else {
// 		clients[msg.ID] = conn
// 	}
// 	clientsMu.Unlock()

// 	resp.Success = true
// 	resp.ID = msg.ID
// 	resp.Msg = "登录成功"
// 	conn.WriteJSON(resp)
// 	log.Printf("账户登录: %s (role=%s)", msg.ID, role)

// 	// agent 守护进程不计入在线列表，无需广播；真人上下线才广播。
// 	if role != "agent" {
// 		broadcastOnlineList()
// 	}

// 	// 发送待处理好友申请列表（给接收者看）
// 	rows, err := db.Query(
// 		"SELECT request_id, from_id FROM friend_requests WHERE to_id = ? AND status = 'pending'",
// 		msg.ID,
// 	)
// 	if err == nil {
// 		defer rows.Close()
// 		var reqIDs []int
// 		var fromIDs []string
// 		for rows.Next() {
// 			var rid int
// 			var fid string
// 			rows.Scan(&rid, &fid)
// 			reqIDs = append(reqIDs, rid)
// 			fromIDs = append(fromIDs, fid)
// 		}
// 		if len(reqIDs) > 0 {
// 			conn.WriteJSON(Message{
// 				Type:      "pending_requests",
// 				From:      msg.ID,
// 				Requests:  reqIDs,
// 				FromUsers: fromIDs,
// 				Msg:       fmt.Sprintf("你有 %d 条待处理好友申请", len(reqIDs)),
// 				Time:      nowStr(),
// 			})
// 		}
// 	}

// 	// 发送待处理群组邀请列表
// 	inviteRows, err := db.Query(
// 		"SELECT invite_id, from_id, group_id FROM group_invitations WHERE to_id = ? AND status = 'pending'",
// 		msg.ID,
// 	)
// 	if err == nil {
// 		defer inviteRows.Close()
// 		var inviteIDs []int
// 		var inviteFromIDs []string
// 		var inviteGroupIDs []string
// 		for inviteRows.Next() {
// 			var iid int
// 			var fid string
// 			var gid string
// 			inviteRows.Scan(&iid, &fid, &gid)
// 			inviteIDs = append(inviteIDs, iid)
// 			inviteFromIDs = append(inviteFromIDs, fid)
// 			inviteGroupIDs = append(inviteGroupIDs, gid)
// 		}
// 		if len(inviteIDs) > 0 {
// 			conn.WriteJSON(Message{
// 				Type:      "pending_invites",
// 				From:      msg.ID,
// 				Requests:  inviteIDs,
// 				FromUsers: inviteFromIDs,
// 				GroupIDs:  inviteGroupIDs,
// 				Msg:       fmt.Sprintf("你有 %d 条待处理群组邀请", len(inviteIDs)),
// 				Time:      nowStr(),
// 			})
// 		}
// 	}

// 	return msg.ID, role
// }

// // ---------- 模块1：搜索账户 ----------

// func handleSearchUser(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "search_result"}

// 	keyword := msg.Keyword
// 	if keyword == "" {
// 		resp.Success = false
// 		resp.Msg = "搜索关键词不能为空"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	rows, err := db.Query(
// 		"SELECT id FROM accounts WHERE id LIKE ? AND id != ? LIMIT 20",
// 		"%"+keyword+"%", msg.From,
// 	)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "搜索失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	defer rows.Close()

// 	var users []string
// 	for rows.Next() {
// 		var id string
// 		err := rows.Scan(&id)
// 		if err != nil {
// 			continue
// 		}
// 		users = append(users, id)
// 	}

// 	resp.Success = true
// 	resp.Users = users
// 	resp.Msg = fmt.Sprintf("找到 %d 个用户", len(users))
// 	conn.WriteJSON(resp)
// }

// // ---------- 模块1：发送好友申请 ----------

// func handleAddFriend(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "add_friend_result"}

// 	fromID := msg.From
// 	toID := msg.TargetID

// 	if fromID == "" || toID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if fromID == toID {
// 		resp.Success = false
// 		resp.Msg = "不能添加自己为好友"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var exists int
// 	err := db.QueryRow("SELECT COUNT(*) FROM accounts WHERE id = ?", toID).Scan(&exists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if exists == 0 {
// 		resp.Success = false
// 		resp.Msg = "目标用户不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var friendExists int
// 	err = db.QueryRow("SELECT COUNT(*) FROM friends WHERE user_id = ? AND friend_id = ?", fromID, toID).Scan(&friendExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if friendExists > 0 {
// 		resp.Success = false
// 		resp.Msg = "已经是好友"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var reqExists int
// 	err = db.QueryRow("SELECT COUNT(*) FROM friend_requests WHERE from_id = ? AND to_id = ? AND status = 'pending'", fromID, toID).Scan(&reqExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if reqExists > 0 {
// 		resp.Success = false
// 		resp.Msg = "好友申请已发送，等待对方确认"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("INSERT INTO friend_requests (from_id, to_id, status) VALUES (?, ?, 'pending')", fromID, toID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "发送申请失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 获取新插入的申请ID
// 	var newRequestID int64
// 	err = db.QueryRow("SELECT LAST_INSERT_ID()").Scan(&newRequestID)
// 	if err != nil {
// 		newRequestID = 0
// 	}

// 	resp.Success = true
// 	resp.Msg = "好友申请已发送"
// 	conn.WriteJSON(resp)
// 	log.Printf("好友申请: %s -> %s", fromID, toID)

// 	// 写入未读消息表，供 GUI 的“查看未读”模块显示
// 	db.Exec(`INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1)
// 		ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP`,
// 		toID, fromID, toID)

// 	clientsMu.RLock()
// 	targetConn, ok := clients[toID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		err := targetConn.WriteJSON(Message{
// 			Type:      "friend_request_notify",
// 			From:      fromID,
// 			To:        toID,
// 			Msg:       fmt.Sprintf("用户 %s 发送好友申请", fromID),
// 			Time:      nowStr(),
// 			RequestID: int(newRequestID),
// 		})
// 		if err != nil {
// 			log.Printf("好友申请通知发送失败 [%s -> %s]: %v", fromID, toID, err)
// 		} else {
// 			log.Printf("好友申请通知已发送 [%s -> %s, requestID=%d]", fromID, toID, newRequestID)
// 		}
// 	} else {
// 		log.Printf("好友申请通知失败：目标用户不在线 [%s -> %s]", fromID, toID)
// 	}
// }

// // ---------- 模块1：接受好友申请 ----------

// func handleAcceptFriend(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "accept_friend_result"}

// 	requestID := msg.RequestID
// 	fromID := msg.From

// 	if requestID == 0 {
// 		resp.Success = false
// 		resp.Msg = "申请ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var reqFromID, reqToID, reqStatus string
// 	err := db.QueryRow("SELECT from_id, to_id, status FROM friend_requests WHERE request_id = ?", requestID).Scan(&reqFromID, &reqToID, &reqStatus)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "申请不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if reqToID != fromID {
// 		resp.Success = false
// 		resp.Msg = "无权处理此申请"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if reqStatus != "pending" {
// 		resp.Success = false
// 		resp.Msg = "申请已处理"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("UPDATE friend_requests SET status = 'accepted' WHERE request_id = ?", requestID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "处理失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("INSERT IGNORE INTO friends (user_id, friend_id, status) VALUES (?, ?, 'accepted')", reqFromID, reqToID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "建立好友关系失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	_, err = db.Exec("INSERT IGNORE INTO friends (user_id, friend_id, status) VALUES (?, ?, 'accepted')", reqToID, reqFromID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "建立好友关系失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "已接受好友申请"
// 	resp.TargetID = reqFromID
// 	conn.WriteJSON(resp)
// 	log.Printf("接受好友: %s <- %s", reqToID, reqFromID)

// 	// 处理完成后，从数据库删除好友申请记录，不保留
// 	db.Exec("DELETE FROM friend_requests WHERE request_id = ?", requestID)
// 	// 清除该账户对该申请人的未读计数
// 	db.Exec("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
// 		reqToID, reqFromID, reqToID)

// 	clientsMu.RLock()
// 	reqConn, ok := clients[reqFromID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		reqConn.WriteJSON(Message{
// 			Type: "friend_accepted_notify",
// 			From: fromID,
// 			To:   reqFromID,
// 			Msg:  fmt.Sprintf("用户 %s 接受了你的好友申请", fromID),
// 			Time: nowStr(),
// 		})
// 	}
// }

// // ---------- 模块1：发送群组邀请（只能邀请好友） ----------

// func handleGroupInvite(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "group_invite_result"}
// 	fromID := msg.From
// 	toID := msg.To
// 	groupID := msg.GroupID

// 	if fromID == "" || toID == "" || groupID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if fromID == toID {
// 		resp.Success = false
// 		resp.Msg = "不能邀请自己"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查目标是否是好友
// 	var friendExists int
// 	err := db.QueryRow("SELECT COUNT(*) FROM friends WHERE status = 'accepted' AND ((user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?))", fromID, toID, toID, fromID).Scan(&friendExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if friendExists == 0 {
// 		resp.Success = false
// 		resp.Msg = "只能邀请好友入群"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查群组是否存在，不存在则创建（群名=群ID）
// 	var groupExists int
// 	err = db.QueryRow("SELECT COUNT(*) FROM groups WHERE group_id = ?", groupID).Scan(&groupExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if groupExists == 0 {
// 		_, err = db.Exec("INSERT INTO groups (group_id, group_name, owner_id) VALUES (?, ?, ?)", groupID, groupID, fromID)
// 		if err != nil {
// 			resp.Success = false
// 			resp.Msg = "创建群组失败: " + err.Error()
// 			conn.WriteJSON(resp)
// 			return
// 		}
// 		// 邀请人自动成为群主
// 		_, err = db.Exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'owner')", groupID, fromID)
// 		if err != nil {
// 			resp.Success = false
// 			resp.Msg = "加入群组失败: " + err.Error()
// 			conn.WriteJSON(resp)
// 			return
// 		}
// 		log.Printf("创建群组: %s (群名=%s) 由 %s 创建", groupID, groupID, fromID)
// 	}

// 	// 检查是否已有待处理邀请
// 	var inviteExists int
// 	err = db.QueryRow("SELECT COUNT(*) FROM group_invitations WHERE from_id = ? AND to_id = ? AND group_id = ? AND status = 'pending'", fromID, toID, groupID).Scan(&inviteExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if inviteExists > 0 {
// 		resp.Success = false
// 		resp.Msg = "已发送群组邀请，等待对方确认"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 插入邀请
// 	_, err = db.Exec("INSERT INTO group_invitations (from_id, to_id, group_id, status) VALUES (?, ?, ?, 'pending')", fromID, toID, groupID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "发送邀请失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 获取新邀请ID
// 	var newInviteID int64
// 	err = db.QueryRow("SELECT LAST_INSERT_ID()").Scan(&newInviteID)
// 	if err != nil {
// 		newInviteID = 0
// 	}

// 	resp.Success = true
// 	resp.Msg = "群组邀请已发送"
// 	resp.RequestID = int(newInviteID)
// 	conn.WriteJSON(resp)
// 	log.Printf("群组邀请: %s -> %s 群组:%s", fromID, toID, groupID)

// 	// 写入未读消息表，供 GUI 的“查看未读”模块显示
// 	db.Exec(`INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1)
// 		ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP`,
// 		toID, fromID, groupID)

// 	// 如果目标在线，实时通知
// 	clientsMu.RLock()
// 	targetConn, ok := clients[toID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		err := targetConn.WriteJSON(Message{
// 			Type:      "group_invite_notify",
// 			From:      fromID,
// 			GroupID:   groupID,
// 			RequestID: int(newInviteID),
// 			Msg:       fmt.Sprintf("用户 %s 邀请你加入群聊 %s", fromID, groupID),
// 			Time:      nowStr(),
// 		})
// 		if err != nil {
// 			log.Printf("群组邀请通知发送失败 [%s -> %s]: %v", fromID, toID, err)
// 		} else {
// 			log.Printf("群组邀请通知已发送 [%s -> %s, inviteID=%d]", fromID, toID, newInviteID)
// 		}
// 	} else {
// 		log.Printf("群组邀请通知失败：目标用户不在线 [%s -> %s]", fromID, toID)
// 	}
// }

// // ---------- 模块1：接受/拒绝群组邀请 ----------

// func handleAcceptInvite(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "accept_invite_result"}
// 	inviteID := msg.RequestID
// 	fromID := msg.From
// 	accept := msg.Status // "accept" 或 "reject"

// 	if inviteID == 0 {
// 		resp.Success = false
// 		resp.Msg = "邀请ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if accept != "accept" && accept != "reject" {
// 		resp.Success = false
// 		resp.Msg = "参数错误：需使用 accept 或 reject"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var reqFromID, reqToID, reqGroupID, reqStatus string
// 	err := db.QueryRow("SELECT from_id, to_id, group_id, status FROM group_invitations WHERE invite_id = ?", inviteID).Scan(&reqFromID, &reqToID, &reqGroupID, &reqStatus)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "邀请不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if reqToID != fromID {
// 		resp.Success = false
// 		resp.Msg = "无权处理此邀请"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if reqStatus != "pending" {
// 		resp.Success = false
// 		resp.Msg = "邀请已处理"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if accept == "reject" {
// 		// 处理完成后，从数据库删除群组邀请记录，不保留
// 		_, err = db.Exec("DELETE FROM group_invitations WHERE invite_id = ?", inviteID)
// 		if err != nil {
// 			resp.Success = false
// 			resp.Msg = "拒绝失败: " + err.Error()
// 			conn.WriteJSON(resp)
// 			return
// 		}
// 		// 清除该账户对该邀请的未读计数
// 		db.Exec("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
// 			reqToID, reqFromID, reqGroupID)

// 		resp.Success = true
// 		resp.Msg = "已拒绝群组邀请"
// 		resp.TargetID = reqFromID
// 		conn.WriteJSON(resp)
// 		log.Printf("拒绝群组邀请: %s <- %s 群组:%s", reqToID, reqFromID, reqGroupID)

// 		clientsMu.RLock()
// 		reqConn, ok := clients[reqFromID]
// 		clientsMu.RUnlock()
// 		if ok {
// 			reqConn.WriteJSON(Message{
// 				Type:      "group_invite_rejected_notify",
// 				From:      fromID,
// 				GroupID:   reqGroupID,
// 				RequestID: inviteID,
// 				Msg:       fmt.Sprintf("用户 %s 拒绝了你的群组邀请 %s", fromID, reqGroupID),
// 				Time:      nowStr(),
// 			})
// 		}
// 		return
// 	}

// 	// accept
// 	_, err = db.Exec("DELETE FROM group_invitations WHERE invite_id = ?", inviteID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "处理失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	// 清除该账户对该邀请的未读计数
// 	db.Exec("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
// 		reqToID, reqFromID, reqGroupID)

// 	// 加入群组
// 	_, err = db.Exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'member')", reqGroupID, fromID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "加入群组失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "已接受群组邀请"
// 	resp.GroupID = reqGroupID
// 	resp.TargetID = reqFromID
// 	conn.WriteJSON(resp)
// 	log.Printf("接受群组邀请: %s <- %s 群组:%s", reqToID, reqFromID, reqGroupID)

// 	clientsMu.RLock()
// 	reqConn, ok := clients[reqFromID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		reqConn.WriteJSON(Message{
// 			Type:      "group_invite_accepted_notify",
// 			From:      fromID,
// 			GroupID:   reqGroupID,
// 			RequestID: inviteID,
// 			Msg:       fmt.Sprintf("用户 %s 接受了你的群组邀请 %s", fromID, reqGroupID),
// 			Time:      nowStr(),
// 		})
// 	}
// }

// // ---------- 模块1：删除好友 ----------

// func handleDeleteFriend(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "delete_friend_result"}
// 	userID := msg.From
// 	friendID := msg.To

// 	if userID == "" || friendID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 删除双向好友关系
// 	_, err := db.Exec("DELETE FROM friends WHERE (user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?)",
// 		userID, friendID, friendID, userID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "删除好友失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "已删除好友"
// 	resp.TargetID = friendID
// 	conn.WriteJSON(resp)
// 	log.Printf("删除好友: %s <-> %s", userID, friendID)

// 	// 通知对方（如果在线）
// 	clientsMu.RLock()
// 	targetConn, ok := clients[friendID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		targetConn.WriteJSON(Message{
// 			Type: "friend_deleted_notify",
// 			From: userID,
// 			To:   friendID,
// 			Msg:  fmt.Sprintf("用户 %s 删除了你的好友关系", userID),
// 			Time: nowStr(),
// 		})
// 	}
// }

// // ---------- 模块2：退出群聊 ----------

// func handleLeaveGroup(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "leave_group_result"}
// 	userID := msg.From
// 	groupID := msg.GroupID

// 	if userID == "" || groupID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查是否是群主
// 	var role string
// 	err := db.QueryRow("SELECT role FROM group_members WHERE group_id = ? AND user_id = ?", groupID, userID).Scan(&role)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "你不是该群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if role == "owner" {
// 		resp.Success = false
// 		resp.Msg = "群主不能退出群聊，请先转让群主或解散群聊"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 退出群组
// 	_, err = db.Exec("DELETE FROM group_members WHERE group_id = ? AND user_id = ?", groupID, userID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "退出群聊失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "已退出群聊"
// 	resp.GroupID = groupID
// 	conn.WriteJSON(resp)
// 	log.Printf("退出群聊: %s <- %s", groupID, userID)
// }

// // ---------- 模块1：查看好友列表 ----------

// func handleFriendList(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "friend_list_result"}
// 	userID := msg.From

// 	if userID == "" {
// 		resp.Success = false
// 		resp.Msg = "用户ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 查询双向好友关系：user_id = userID 或者 friend_id = userID
// 	rows, err := db.Query(
// 		"SELECT user_id, friend_id FROM friends WHERE status = 'accepted' AND (user_id = ? OR friend_id = ?)",
// 		userID, userID,
// 	)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "查询好友列表失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	defer rows.Close()

// 	var friends []string
// 	seen := make(map[string]bool)
// 	for rows.Next() {
// 		var uid, fid string
// 		if err := rows.Scan(&uid, &fid); err != nil {
// 			continue
// 		}
// 		friendID := fid
// 		if uid == userID {
// 			friendID = fid
// 		} else {
// 			friendID = uid
// 		}
// 		if !seen[friendID] {
// 			friends = append(friends, friendID)
// 			seen[friendID] = true
// 		}
// 	}

// 	resp.Success = true
// 	resp.Friends = friends
// 	resp.ID = userID
// 	if len(friends) == 0 {
// 		resp.Msg = "暂无好友"
// 	} else {
// 		resp.Msg = fmt.Sprintf("共有 %d 位好友", len(friends))
// 	}
// 	conn.WriteJSON(resp)
// 	log.Printf("好友列表查询: %s -> %d 位好友", userID, len(friends))
// }

// // ---------- 模块1：查询所有待处理项（好友申请 + 群组邀请） ----------

// func handlePendingItems(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "pending_items_result"}
// 	userID := msg.From
// 	if userID == "" {
// 		resp.Success = false
// 		resp.Msg = "用户ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	type pendingItem struct {
// 		ItemType  string `json:"item_type"` // "friend" 或 "group_invite"
// 		ID        int    `json:"id"`        // request_id 或 invite_id
// 		FromID    string `json:"from_id"`
// 		ToID      string `json:"to_id"`
// 		GroupID   string `json:"group_id,omitempty"`
// 		GroupName string `json:"group_name,omitempty"`
// 		Msg       string `json:"msg"`
// 		Time      string `json:"time"`
// 		Status    string `json:"status"`
// 	}

// 	var items []pendingItem

// 	// 查询待处理好友申请
// 	rows, err := db.Query(
// 		"SELECT request_id, from_id, created_at, status FROM friend_requests WHERE to_id = ? AND status = 'pending'",
// 		userID,
// 	)
// 	if err == nil {
// 		defer rows.Close()
// 		for rows.Next() {
// 			var rid int
// 			var fid, ttime, status string
// 			if err := rows.Scan(&rid, &fid, &ttime, &status); err != nil {
// 				continue
// 			}
// 			items = append(items, pendingItem{
// 				ItemType: "friend",
// 				ID:       rid,
// 				FromID:   fid,
// 				ToID:     userID,
// 				Msg:      fmt.Sprintf("用户 %s 发送好友申请", fid),
// 				Time:     ttime,
// 				Status:   status,
// 			})
// 		}
// 	}

// 	// 查询待处理群组邀请
// 	inviteRows, err := db.Query(
// 		"SELECT invite_id, from_id, group_id, created_at, status FROM group_invitations WHERE to_id = ? AND status = 'pending'",
// 		userID,
// 	)
// 	if err == nil {
// 		defer inviteRows.Close()
// 		for inviteRows.Next() {
// 			var iid int
// 			var fid, gid, ttime, status string
// 			if err := inviteRows.Scan(&iid, &fid, &gid, &ttime, &status); err != nil {
// 				continue
// 			}
// 			// 查询群组名称
// 			var gname string
// 			db.QueryRow("SELECT group_name FROM groups WHERE group_id = ?", gid).Scan(&gname)
// 			items = append(items, pendingItem{
// 				ItemType:  "group_invite",
// 				ID:        iid,
// 				FromID:    fid,
// 				ToID:      userID,
// 				GroupID:   gid,
// 				GroupName: gname,
// 				Msg:       fmt.Sprintf("用户 %s 邀请你加入群聊 %s", fid, gid),
// 				Time:      ttime,
// 				Status:    status,
// 			})
// 		}
// 	}

// 	resp.Success = true
// 	resp.Msg = fmt.Sprintf("共有 %d 条待处理项", len(items))
// 	// 将 items 序列化为 JSON 字符串放在 Content 字段，或者用自定义结构
// 	// 这里用 Users 字段不合适，需要把 items 放到一个可序列化的字段
// 	// 为了简化，我们将 items 转换为 JSON 字符串放在 Content 中
// 	itemsJSON, _ := json.Marshal(items)
// 	resp.Content = string(itemsJSON)
// 	resp.Requests = nil // 不用
// 	conn.WriteJSON(resp)
// 	log.Printf("待处理项查询: %s -> %d 项", userID, len(items))
// }

// // ---------- 模块1：拒绝好友申请 ----------

// func handleRejectFriend(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "reject_friend_result"}
// 	requestID := msg.RequestID
// 	fromID := msg.From

// 	if requestID == 0 {
// 		resp.Success = false
// 		resp.Msg = "申请ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var reqFromID, reqToID, reqStatus string
// 	err := db.QueryRow("SELECT from_id, to_id, status FROM friend_requests WHERE request_id = ?", requestID).Scan(&reqFromID, &reqToID, &reqStatus)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "申请不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if reqToID != fromID {
// 		resp.Success = false
// 		resp.Msg = "无权处理此申请"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if reqStatus != "pending" {
// 		resp.Success = false
// 		resp.Msg = "申请已处理"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 删除好友申请记录，不保留
// 	_, err = db.Exec("DELETE FROM friend_requests WHERE request_id = ?", requestID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "拒绝失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 清除未读计数
// 	db.Exec("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
// 		fromID, reqFromID, fromID)

// 	resp.Success = true
// 	resp.Msg = "已拒绝好友申请"
// 	conn.WriteJSON(resp)
// 	log.Printf("拒绝好友申请: %s <- %s (requestID=%d)", reqToID, reqFromID, requestID)

// 	// 通知申请人
// 	clientsMu.RLock()
// 	reqConn, ok := clients[reqFromID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		reqConn.WriteJSON(Message{
// 			Type: "friend_rejected_notify",
// 			From: fromID,
// 			To:   reqFromID,
// 			Msg:  fmt.Sprintf("用户 %s 拒绝了你的好友申请", fromID),
// 			Time: nowStr(),
// 		})
// 	}
// }

// // ---------- 模块2：查询群组列表 ----------

// func handleGroupList(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "group_list_result"}
// 	userID := msg.From

// 	if userID == "" {
// 		resp.Success = false
// 		resp.Msg = "用户ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 查询用户加入的群组
// 	rows, err := db.Query(
// 		"SELECT group_id FROM group_members WHERE user_id = ?",
// 		userID,
// 	)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "查询群组列表失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	defer rows.Close()

// 	var groups []string
// 	for rows.Next() {
// 		var gid string
// 		if err := rows.Scan(&gid); err != nil {
// 			continue
// 		}
// 		groups = append(groups, gid)
// 	}

// 	resp.Success = true
// 	resp.Users = groups
// 	resp.ID = userID
// 	if len(groups) == 0 {
// 		resp.Msg = "暂未加入任何群组"
// 	} else {
// 		resp.Msg = fmt.Sprintf("共有 %d 个群组", len(groups))
// 	}
// 	conn.WriteJSON(resp)
// 	log.Printf("群组列表查询: %s -> %d 个群组", userID, len(groups))
// }

// // ---------- 模块2：查询群组成员 ----------

// func handleGroupMembers(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "group_members_result"}
// 	userID := msg.From
// 	groupID := msg.GroupID

// 	if userID == "" || groupID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查是否是群组成员
// 	var memberExists int
// 	err := db.QueryRow("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupID, userID).Scan(&memberExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if memberExists == 0 {
// 		resp.Success = false
// 		resp.Msg = "你不是该群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 查询群组名称和群主
// 	var groupName, ownerID string
// 	err = db.QueryRow("SELECT group_name, owner_id FROM groups WHERE group_id = ?", groupID).Scan(&groupName, &ownerID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "群组信息不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 查询群组所有成员
// 	rows, err := db.Query("SELECT user_id FROM group_members WHERE group_id = ?", groupID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "查询群组成员失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	defer rows.Close()

// 	var members []string
// 	for rows.Next() {
// 		var uid string
// 		if err := rows.Scan(&uid); err != nil {
// 			continue
// 		}
// 		members = append(members, uid)
// 	}

// 	resp.Success = true
// 	resp.Users = members
// 	resp.GroupID = groupID
// 	resp.ID = userID
// 	resp.GroupName = groupName
// 	resp.TargetID = ownerID
// 	resp.Msg = fmt.Sprintf("共有 %d 个群成员", len(members))
// 	conn.WriteJSON(resp)
// 	log.Printf("群组成员查询: %s -> %s -> %d 个成员", userID, groupID, len(members))
// }

// // ---------- 模块2：查询群组信息（check_group） ----------

// func handleCheckGroup(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "check_group_result"}
// 	keyword := msg.GroupID // 支持群组名称或群组ID

// 	if keyword == "" {
// 		resp.Success = false
// 		resp.Msg = "群组名称不能为空"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 先按 group_name 查询，再按 group_id 查询
// 	var groupID, groupName, ownerID string
// 	err := db.QueryRow("SELECT group_id, group_name, owner_id FROM groups WHERE group_name = ?", keyword).Scan(&groupID, &groupName, &ownerID)
// 	if err != nil {
// 		// 按 group_name 未找到，尝试按 group_id 查询
// 		err = db.QueryRow("SELECT group_id, group_name, owner_id FROM groups WHERE group_id = ?", keyword).Scan(&groupID, &groupName, &ownerID)
// 		if err != nil {
// 			resp.Success = false
// 			resp.Msg = "群组不存在"
// 			conn.WriteJSON(resp)
// 			return
// 		}
// 	}

// 	resp.Success = true
// 	resp.GroupID = groupID
// 	resp.GroupName = groupName
// 	resp.TargetID = ownerID
// 	resp.Msg = fmt.Sprintf("群组：%s (ID：%s, 群主：%s)", groupName, groupID, ownerID)
// 	conn.WriteJSON(resp)
// 	log.Printf("查询群组: %s -> %s (群主:%s)", msg.From, groupID, ownerID)
// }

// // ---------- 模块2：群主解散群聊 ----------

// func handleRemoveGroup(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "remove_group_result"}
// 	userID := msg.From
// 	groupID := msg.GroupID

// 	if userID == "" || groupID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查是否是群主
// 	var role string
// 	err := db.QueryRow("SELECT role FROM group_members WHERE group_id = ? AND user_id = ?", groupID, userID).Scan(&role)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "你不是该群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if role != "owner" {
// 		resp.Success = false
// 		resp.Msg = "只有群主可以解散群聊"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 删除群组成员
// 	_, err = db.Exec("DELETE FROM group_members WHERE group_id = ?", groupID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "解散群聊失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 删除群组
// 	_, err = db.Exec("DELETE FROM groups WHERE group_id = ?", groupID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "解散群聊失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "群聊已解散"
// 	resp.GroupID = groupID
// 	conn.WriteJSON(resp)
// 	log.Printf("群主解散群聊: %s <- %s", groupID, userID)

// 	// 通知所有在线成员
// 	clientsMu.RLock()
// 	var targets []*websocket.Conn
// 	for uid, c := range clients {
// 		if uid == userID {
// 			continue
// 		}
// 		var memberExists int
// 		db.QueryRow("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupID, uid).Scan(&memberExists)
// 		if memberExists > 0 {
// 			targets = append(targets, c)
// 		}
// 	}
// 	clientsMu.RUnlock()

// 	for _, c := range targets {
// 		c.WriteJSON(Message{
// 			Type:    "group_dissolved_notify",
// 			From:    userID,
// 			GroupID: groupID,
// 			Msg:     fmt.Sprintf("群主 %s 已解散群聊 %s", userID, groupID),
// 			Time:    nowStr(),
// 		})
// 	}
// }

// // ---------- 模块2：群主踢出群成员 ----------

// func handleKickGroupMember(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "kick_group_member_result"}
// 	userID := msg.From
// 	groupID := msg.GroupID
// 	targetID := msg.To

// 	if userID == "" || groupID == "" || targetID == "" {
// 		resp.Success = false
// 		resp.Msg = "参数缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查操作者是否是群主
// 	var role string
// 	err := db.QueryRow("SELECT role FROM group_members WHERE group_id = ? AND user_id = ?", groupID, userID).Scan(&role)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "你不是该群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	if role != "owner" {
// 		resp.Success = false
// 		resp.Msg = "只有群主可以踢出群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 不能踢出自己
// 	if targetID == userID {
// 		resp.Success = false
// 		resp.Msg = "不能踢出自己"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 检查目标是否是群成员
// 	var memberExists int
// 	err = db.QueryRow("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupID, targetID).Scan(&memberExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if memberExists == 0 {
// 		resp.Success = false
// 		resp.Msg = "目标用户不是该群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	// 踢出群成员
// 	_, err = db.Exec("DELETE FROM group_members WHERE group_id = ? AND user_id = ?", groupID, targetID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "踢出失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "已踢出群成员"
// 	resp.TargetID = targetID
// 	resp.GroupID = groupID
// 	conn.WriteJSON(resp)
// 	log.Printf("群主踢出群成员: %s <- %s 群组:%s", userID, targetID, groupID)

// 	// 通知被踢出的用户（如果在线）
// 	clientsMu.RLock()
// 	targetConn, ok := clients[targetID]
// 	clientsMu.RUnlock()
// 	if ok {
// 		targetConn.WriteJSON(Message{
// 			Type:    "kicked_from_group_notify",
// 			From:    userID,
// 			GroupID: groupID,
// 			Msg:     fmt.Sprintf("群主 %s 将你踢出了群聊 %s", userID, groupID),
// 			Time:    nowStr(),
// 		})
// 	}

// 	// 通知群内其他成员（除了被踢者和操作者）
// 	clientsMu.RLock()
// 	var notifyTargets []*websocket.Conn
// 	for uid, c := range clients {
// 		if uid == userID || uid == targetID {
// 			continue
// 		}
// 		var memberExists int
// 		db.QueryRow("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupID, uid).Scan(&memberExists)
// 		if memberExists > 0 {
// 			notifyTargets = append(notifyTargets, c)
// 		}
// 	}
// 	clientsMu.RUnlock()

// 	for _, c := range notifyTargets {
// 		c.WriteJSON(Message{
// 			Type:     "group_member_kicked_notify",
// 			From:     userID,
// 			GroupID:  groupID,
// 			TargetID: targetID,
// 			Msg:      fmt.Sprintf("群主 %s 踢出了成员 %s", userID, targetID),
// 			Time:     nowStr(),
// 		})
// 	}
// }

// // ---------- 模块2：创建群聊 ----------

// func handleCreateGroup(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "create_group_result"}
// 	groupID := msg.GroupID
// 	groupName := msg.GroupName
// 	ownerID := msg.From

// 	if groupID == "" || groupName == "" {
// 		resp.Success = false
// 		resp.Msg = "群组ID和群名称不能为空"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var exists int
// 	err := db.QueryRow("SELECT COUNT(*) FROM groups WHERE group_id = ?", groupID).Scan(&exists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if exists > 0 {
// 		resp.Success = false
// 		resp.Msg = "群组ID已存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("INSERT INTO groups (group_id, group_name, owner_id) VALUES (?, ?, ?)", groupID, groupName, ownerID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "创建群组失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'owner')", groupID, ownerID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "加入群组失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.GroupID = groupID
// 	resp.GroupName = groupName
// 	resp.Msg = "群组创建成功"
// 	conn.WriteJSON(resp)
// 	log.Printf("创建群组: %s (%s) 由 %s 创建", groupID, groupName, ownerID)
// }

// // ---------- 模块2：加入群聊 ----------

// func handleJoinGroup(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "join_group_result"}
// 	groupID := msg.GroupID
// 	userID := msg.From

// 	if groupID == "" {
// 		resp.Success = false
// 		resp.Msg = "群组ID不能为空"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var exists int
// 	err := db.QueryRow("SELECT COUNT(*) FROM groups WHERE group_id = ?", groupID).Scan(&exists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if exists == 0 {
// 		resp.Success = false
// 		resp.Msg = "群组不存在"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	var memberExists int
// 	err = db.QueryRow("SELECT COUNT(*) FROM group_members WHERE group_id = ? AND user_id = ?", groupID, userID).Scan(&memberExists)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "数据库查询失败"
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	if memberExists > 0 {
// 		resp.Success = false
// 		resp.Msg = "已经是群成员"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err = db.Exec("INSERT IGNORE INTO group_members (group_id, user_id, role) VALUES (?, ?, 'member')", groupID, userID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "加入群组失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.GroupID = groupID
// 	resp.Msg = "成功加入群组"
// 	conn.WriteJSON(resp)
// 	log.Printf("用户 %s 加入群组 %s", userID, groupID)
// }

// // ---------- 模块4：群聊消息 ----------

// func handleGroupMsg(msg Message) {
// 	now := time.Now()
// 	groupID := msg.GroupID
// 	fromID := msg.From

// 	msgType := msg.MsgType
// 	if msgType == "" {
// 		msgType = "text"
// 	}
// 	_, err := db.Exec(`INSERT INTO group_messages
// 		(group_id, from_agent, content, timestamp, msg_type, file_id, file_name, file_size, file_type)
// 		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
// 		groupID, fromID, msg.Content, now, msgType, msg.FileID, msg.FileName, msg.FileSize, msg.FileType)
// 	if err != nil {
// 		log.Println("群消息持久化失败:", err)
// 		return
// 	}

// 	rows, err := db.Query("SELECT user_id FROM group_members WHERE group_id = ? AND user_id != ?", groupID, fromID)
// 	if err != nil {
// 		log.Println("查询群成员失败:", err)
// 		return
// 	}
// 	defer rows.Close()

// 	var memberIDs []string
// 	for rows.Next() {
// 		var uid string
// 		rows.Scan(&uid)
// 		memberIDs = append(memberIDs, uid)
// 	}

// 	for _, uid := range memberIDs {
// 		db.Exec(`INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1)
// 			ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP`,
// 			uid, fromID, groupID)
// 	}

// 	out := Message{
// 		Type:       "group_msg",
// 		From:       fromID,
// 		To:         groupID,
// 		Content:    msg.Content,
// 		Time:       now.Format("2006-01-02 15:04:05"),
// 		Room:       groupID,
// 		GroupID:    groupID,
// 		Mentions:   msg.Mentions,
// 		MsgType:    msgType,
// 		ChainLimit: msg.ChainLimit,
// 		ChainPath:  msg.ChainPath,
// 		FileID:     msg.FileID,
// 		FileName:   msg.FileName,
// 		FileSize:   msg.FileSize,
// 		FileType:   msg.FileType,
// 		FileURL:    msg.FileURL,
// 	}

// 	clientsMu.RLock()
// 	var targets []*websocket.Conn
// 	var targetIDs []string
// 	for _, uid := range memberIDs {
// 		// 真人客户端与 agent 守护进程都可接收群消息（后者据此被 @ 唤醒）。
// 		// 同一账户若两类连接并存则都投递；正常部署下每个账户只保留一类。
// 		if c, ok := clients[uid]; ok {
// 			targets = append(targets, c)
// 			targetIDs = append(targetIDs, uid)
// 		}
// 		if c, ok := agentClients[uid]; ok {
// 			targets = append(targets, c)
// 			targetIDs = append(targetIDs, uid+"(agent)")
// 		}
// 	}
// 	clientsMu.RUnlock()

// 	for i, c := range targets {
// 		err := c.WriteJSON(out)
// 		if err != nil {
// 			log.Printf("群消息发送失败 [%s]: %v", targetIDs[i], err)
// 			c.Close()
// 		}
// 	}

// 	// B 模式（服务端按需拉起）：对被 @ 但当前离线、且本机有绑定的账户，
// 	// 拉起一次性 worker 调用 agent。daemon 模式下由常驻守护处理，这里跳过。
// 	if readWakeMode() == "ondemand" {
// 		mentioned := mentionedAccounts(msg.Content)
// 		for _, uid := range msg.Mentions {
// 			if uid != "" {
// 				mentioned[uid] = true
// 			}
// 		}
// 		if len(mentioned) > 0 {
// 			chainDepth := parseChainDepth(msgType)
// 			clientsMu.RLock()
// 			for uid := range mentioned {
// 				if uid == fromID || uid == "" {
// 					continue
// 				}
// 				// 在线（真人/守护）则交给客户端唤醒，避免双响
// 				if _, ok := clients[uid]; ok {
// 					continue
// 				}
// 				if _, ok := agentClients[uid]; ok {
// 					continue
// 				}
// 				// 防环（编排感知）：路径中已出现默认跳过，但允许「执行者回报协调者」
// 				// 和「协调者重新派活」两类链内往来，避免多轮协作在第一次接力后断掉。
// 				if !chainRevisitAllowed(uid, msg.ChainPath, fromID) {
// 					continue
// 				}
// 				if !hasLocalBinding(uid) {
// 					continue
// 				}
// 				spawnOnDemandWorker(uid, groupID, fromID, msg.Content,
// 					msg.ChainPath, chainDepth, msg.ChainLimit, out.Time)
// 			}
// 			clientsMu.RUnlock()
// 		}
// 	}

// 	// 长对话看门狗：维护本群状态机（人类停轮 / agent 未@且无人思考则 10s 后续接）。
// 	// 放在入库与广播之后，不影响本条消息的即时投递。
// 	watchdogOnGroupMessage(msg, fromID)
// }

// // broadcastAgentStatus 把 agent 的工作状态（thinking/done/error）广播给群成员的在线连接。
// // 纯运行时提示：不入库、不计未读、不触发任何唤醒，仅用于 GUI 展示"正在思考/已完成/失败"。
// func broadcastAgentStatus(msg Message) {
// 	groupID := msg.GroupID
// 	status := msg.Status
// 	if status != "thinking" && status != "done" && status != "error" {
// 		return
// 	}

// 	// 长对话看门狗：记录谁在思考，新的 thinking 会取消待续接倒计时。
// 	watchdogOnStatus(groupID, msg.From, status)

// 	out := Message{
// 		Type:    "agent_status",
// 		From:    msg.From,
// 		GroupID: groupID,
// 		Room:    groupID,
// 		Status:  status,
// 		Content: msg.Content,
// 		MsgType: msg.MsgType,
// 		Time:    time.Now().Format("2006-01-02 15:04:05"),
// 	}

// 	if groupID != "" {
// 		// 群聊状态：向该群的成员投递（GUI 端按 agent 名去重）
// 		rows, err := db.Query("SELECT user_id FROM group_members WHERE group_id = ?", groupID)
// 		if err != nil {
// 			log.Println("agent_status 查询群成员失败:", err)
// 			return
// 		}
// 		memberSet := map[string]bool{}
// 		for rows.Next() {
// 			var uid string
// 			rows.Scan(&uid)
// 			memberSet[uid] = true
// 		}
// 		rows.Close()
// 		clientsMu.RLock()
// 		var targets []*websocket.Conn
// 		for uid := range memberSet {
// 			if c, ok := clients[uid]; ok {
// 				targets = append(targets, c)
// 			}
// 		}
// 		clientsMu.RUnlock()
// 		for _, c := range targets {
// 			if err := c.WriteJSON(out); err != nil {
// 				c.Close()
// 			}
// 		}
// 		return
// 	}

// 	// 私聊状态：无 group_id，用 To 指定私聊对方（真人），只投递给该连接。
// 	if msg.To == "" {
// 		return
// 	}
// 	out.To = msg.To
// 	clientsMu.RLock()
// 	pc, pOK := clients[msg.To]
// 	clientsMu.RUnlock()
// 	if pOK && pc != nil {
// 		if err := pc.WriteJSON(out); err != nil {
// 			pc.Close()
// 		}
// 	}
// }

// // parseChainDepth 从 msg_type 的 "chain:N" 解析跳数；非链式返回 0。
// func parseChainDepth(msgType string) int {
// 	if !strings.HasPrefix(msgType, "chain:") {
// 		return 0
// 	}
// 	n, err := strconv.Atoi(strings.TrimPrefix(msgType, "chain:"))
// 	if err != nil || n < 0 {
// 		return 0
// 	}
// 	return n
// }

// // ---------- 模块3：私聊消息（仅点对点，无广播） ----------

// func handleSay(msg Message) {
// 	now := time.Now()

// 	if msg.To == "" || msg.To == "all" {
// 		log.Printf("拒绝非法消息目标: from=%s to=%s", msg.From, msg.To)
// 		return
// 	}

// 	msgType := msg.MsgType
// 	if msgType == "" {
// 		msgType = "text"
// 	}
// 	_, err := db.Exec(`INSERT INTO messages
// 		(from_agent, to_agent, content, timestamp, room, msg_type, file_id, file_name, file_size, file_type)
// 		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
// 		msg.From, msg.To, msg.Content, now, msg.Room, msgType, msg.FileID, msg.FileName, msg.FileSize, msg.FileType)
// 	if err != nil {
// 		log.Println("消息持久化失败:", err)
// 		return
// 	}

// 	db.Exec(`INSERT INTO unread_count (user_id, from_id, room, count) VALUES (?, ?, ?, 1)
// 		ON DUPLICATE KEY UPDATE count = count + 1, updated_at = CURRENT_TIMESTAMP`,
// 		msg.To, msg.From, msg.To)

// 	out := Message{
// 		Type:     "msg",
// 		From:     msg.From,
// 		To:       msg.To,
// 		Content:  msg.Content,
// 		Time:     now.Format("2006-01-02 15:04:05"),
// 		Room:     msg.Room,
// 		MsgType:  msgType,
// 		FileID:   msg.FileID,
// 		FileName: msg.FileName,
// 		FileSize: msg.FileSize,
// 		FileType: msg.FileType,
// 		FileURL:  msg.FileURL,
// 	}

// 	clientsMu.RLock()
// 	c, cOK := clients[msg.To]          // 真人客户端
// 	ac, acOK := agentClients[msg.To]   // agent 守护连接
// 	clientsMu.RUnlock()

// 	// 私聊同样投递给 agent 守护连接（C/daemon 模式）：agent 收到后按私聊唤醒逻辑
// 	// 驱动本账户绑定的 agent，并把回复以私聊发回。与群聊一致，双连接并存时都投递。
// 	if cOK && c != nil {
// 		if err := c.WriteJSON(out); err != nil {
// 			log.Printf("私聊发送失败 [%s]: %v", msg.To, err)
// 			c.Close()
// 			clientsMu.Lock()
// 			delete(clients, msg.To)
// 			clientsMu.Unlock()
// 		}
// 	}
// 	if acOK && ac != nil {
// 		if err := ac.WriteJSON(out); err != nil {
// 			log.Printf("私聊发送失败(agent) [%s]: %v", msg.To, err)
// 			ac.Close()
// 			clientsMu.Lock()
// 			delete(agentClients, msg.To)
// 			clientsMu.Unlock()
// 		}
// 	}
// 	if !cOK && !acOK {
// 		log.Printf("目标用户不在线: %s", msg.To)
// 	}

// 	// 防自环：agent 自己发出的回复（msg_type=agent_private_reply）不再触发唤醒。
// 	if msg.MsgType == "agent_private_reply" {
// 		return
// 	}

// 	// B 模式（服务端按需拉起）：私聊目标离线（真人/守护都不在线）、
// 	// 本机有绑定时，拉起一次性私聊 worker 调用 agent 并回私聊。
// 	// 与群聊 ondemand 一致，要求 agent 与服务端同机。
// 	if !cOK && !acOK && readWakeMode() == "ondemand" && msg.To != "" && msg.From != msg.To {
// 		if hasLocalBinding(msg.To) {
// 			spawnOnDemandPrivateWorker(msg.To, msg.From, msg.Content, out.Time)
// 		}
// 	}
// }

// // ---------- 模块5：查询未读消息数 ----------

// func handleUnreadCount(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "unread_count_result"}
// 	userID := msg.From
// 	if userID == "" {
// 		resp.Success = false
// 		resp.Msg = "用户ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	rows, err := db.Query("SELECT from_id, room, count FROM unread_count WHERE user_id = ? AND count > 0", userID)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "查询失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	defer rows.Close()

// 	type unreadItem struct {
// 		FromID string `json:"from_id"`
// 		Room   string `json:"room"`
// 		Count  int    `json:"count"`
// 	}
// 	var unreads []unreadItem
// 	total := 0
// 	for rows.Next() {
// 		var item unreadItem
// 		rows.Scan(&item.FromID, &item.Room, &item.Count)
// 		unreads = append(unreads, item)
// 		total += item.Count
// 	}

// 	resp.Success = true
// 	resp.UnreadCount = total
// 	resp.Msg = fmt.Sprintf("共有 %d 条未读消息", total)
// 	conn.WriteJSON(resp)
// }

// // ---------- 模块5：标记已读 ----------

// func handleMarkRead(conn *websocket.Conn, msg Message) {
// 	resp := Message{Type: "mark_read_result"}
// 	userID := msg.From
// 	fromID := msg.To
// 	room := msg.Room

// 	if userID == "" {
// 		resp.Success = false
// 		resp.Msg = "用户ID缺失"
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	_, err := db.Exec("UPDATE unread_count SET count = 0 WHERE user_id = ? AND from_id = ? AND room = ?",
// 		userID, fromID, room)
// 	if err != nil {
// 		resp.Success = false
// 		resp.Msg = "标记失败: " + err.Error()
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	resp.Success = true
// 	resp.Msg = "已标记为已读"
// 	conn.WriteJSON(resp)
// }

// // ---------- 历史记录 ----------

// func handleHistory(conn *websocket.Conn, msg Message) {
// 	limit := msg.Limit
// 	if limit <= 0 {
// 		limit = 100
// 	}

// 	rows, err := db.Query(
// 		`SELECT from_agent, to_agent, content, DATE_FORMAT(timestamp, '%Y-%m-%d %H:%i:%s') AS timestamp,
// 			room, msg_type, file_id, file_name, file_size, file_type
// 		 FROM messages ORDER BY msg_id DESC LIMIT ?`,
// 		limit,
// 	)
// 	if err != nil {
// 		log.Println("查询历史失败:", err)
// 		return
// 	}
// 	defer rows.Close()

// 	var msgs []ChatMsg
// 	for rows.Next() {
// 		var m ChatMsg
// 		var fileID, fileName, fileType sql.NullString
// 		var fileSize sql.NullInt64
// 		var msgType sql.NullString
// 		err := rows.Scan(&m.From, &m.To, &m.Content, &m.Time, &m.Room, &msgType, &fileID, &fileName, &fileSize, &fileType)
// 		if err != nil {
// 			continue
// 		}
// 		m.MsgType = msgType.String
// 		m.FileID = fileID.String
// 		m.FileName = fileName.String
// 		m.FileSize = fileSize.Int64
// 		m.FileType = fileType.String
// 		if m.FileID != "" {
// 			m.FileURL = "/file/" + m.FileID
// 		}
// 		msgs = append(msgs, m)
// 	}

// 	resp := Message{
// 		Type:     "history",
// 		Messages: msgs,
// 	}
// 	conn.WriteJSON(resp)
// }

// // ---------- 会话历史记录：按对方ID或群组ID查询 ----------

// func handleHistorySession(conn *websocket.Conn, msg Message) {
// 	userID := msg.From
// 	targetID := msg.To
// 	room := msg.Room
// 	limit := msg.Limit
// 	if limit <= 0 {
// 		limit = 100
// 	}

// 	var query string
// 	var args []interface{}

// 	cols := `from_agent, to_agent, content, DATE_FORMAT(timestamp, '%Y-%m-%d %H:%i:%s') AS timestamp,
// 		room, msg_type, file_id, file_name, file_size, file_type`
// 	if room != "" && room != "main" {
// 		// 群聊会话：群消息实际存 group_messages 表（不是 messages），按 group_id 查询。
// 		// to_agent 用 group_id 填充，room 也用 group_id，保持与私聊返回结构一致。
// 		query = `SELECT from_agent, group_id, content,
// 			DATE_FORMAT(timestamp, '%Y-%m-%d %H:%i:%s') AS timestamp,
// 			group_id, msg_type, file_id, file_name, file_size, file_type
// 			FROM group_messages WHERE group_id = ? ORDER BY msg_id DESC LIMIT ?`
// 		args = append(args, room, limit)
// 	} else if targetID != "" {
// 		// 私聊会话：双向查询
// 		query = "SELECT " + cols + " FROM messages WHERE (from_agent = ? AND to_agent = ?) OR (from_agent = ? AND to_agent = ?) ORDER BY msg_id DESC LIMIT ?"
// 		args = append(args, userID, targetID, targetID, userID, limit)
// 	} else {
// 		resp := Message{Type: "history_session_result", Success: false, Msg: "缺少会话目标"}
// 		conn.WriteJSON(resp)
// 		return
// 	}

// 	rows, err := db.Query(query, args...)
// 	if err != nil {
// 		log.Printf("查询会话历史失败: %v", err)
// 		resp := Message{Type: "history_session_result", Success: false, Msg: "查询失败: " + err.Error()}
// 		conn.WriteJSON(resp)
// 		return
// 	}
// 	defer rows.Close()

// 	var msgs []ChatMsg
// 	for rows.Next() {
// 		var m ChatMsg
// 		var fileID, fileName, fileType sql.NullString
// 		var fileSize sql.NullInt64
// 		var msgType sql.NullString
// 		if err := rows.Scan(&m.From, &m.To, &m.Content, &m.Time, &m.Room, &msgType, &fileID, &fileName, &fileSize, &fileType); err != nil {
// 			continue
// 		}
// 		m.MsgType = msgType.String
// 		m.FileID = fileID.String
// 		m.FileName = fileName.String
// 		m.FileSize = fileSize.Int64
// 		m.FileType = fileType.String
// 		if m.FileID != "" {
// 			m.FileURL = "/file/" + m.FileID
// 		}
// 		msgs = append(msgs, m)
// 	}

// 	resp := Message{
// 		Type:     "history_session_result",
// 		Messages: msgs,
// 		Success:  true,
// 		Msg:      fmt.Sprintf("共 %d 条记录", len(msgs)),
// 		Room:     room, // 回带 room，供被@自动唤醒时异步匹配对应请求
// 		To:       targetID,
// 	}
// 	conn.WriteJSON(resp)
// 	log.Printf("会话历史查询: user=%s target=%s room=%s -> %d 条", userID, targetID, room, len(msgs))
// }

// // ---------- 在线列表广播 ----------

// func broadcastOnlineList() {
// 	clientsMu.RLock()
// 	users := make([]string, 0, len(clients))
// 	var targets []*websocket.Conn
// 	for id, c := range clients {
// 		users = append(users, id)
// 		targets = append(targets, c)
// 	}
// 	clientsMu.RUnlock()

// 	resp := Message{
// 		Type:  "online_list",
// 		Users: users,
// 	}

// 	for _, c := range targets {
// 		err := c.WriteJSON(resp)
// 		if err != nil {
// 			log.Printf("广播在线列表失败: %v", err)
// 			c.Close()
// 		}
// 	}
// }

// // sendAgentList 返回当前常驻的 agent 守护账户，供 GUI 的 @ 选择器列出「可被 @ 唤醒的 agent」。
// // 只回给请求方，不做广播，避免打扰其他客户端。
// func sendAgentList(conn *websocket.Conn) {
// 	clientsMu.RLock()
// 	agents := make([]string, 0, len(agentClients))
// 	for id := range agentClients {
// 		agents = append(agents, id)
// 	}
// 	clientsMu.RUnlock()
// 	sort.Strings(agents)

// 	resp := Message{
// 		Type:  "agent_list_result",
// 		Users: agents,
// 		Msg:   fmt.Sprintf("当前有 %d 个 agent 守护进程在线", len(agents)),
// 	}
// 	if err := conn.WriteJSON(resp); err != nil {
// 		log.Printf("发送 agent 列表失败: %v", err)
// 	}
// }

// // ---------- 文件传输 HTTP 接口 ----------

// // 根据 MIME/扩展名推断文件类型分类：image / video / file
// func classifyFileType(mimeType, filename string) string {
// 	m := strings.ToLower(mimeType)
// 	if strings.HasPrefix(m, "image/") {
// 		return "image"
// 	}
// 	if strings.HasPrefix(m, "video/") {
// 		return "video"
// 	}
// 	ext := strings.ToLower(filepath.Ext(filename))
// 	switch ext {
// 	case ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".heic":
// 		return "image"
// 	case ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv":
// 		return "video"
// 	default:
// 		return "file"
// 	}
// }

// // 生成文件 ID（时间前缀 + 随机后缀，避免冲突且便于排序）
// func genFileID() string {
// 	return fmt.Sprintf("%d_%d", time.Now().UnixNano(), os.Getpid())
// }

// // handleUpload: POST /upload?from=<id>
// // multipart 字段名 "file"，落盘到 uploadDir，元信息写入 files 表。
// // 返回 JSON: {success, file_id, file_name, file_size, file_type, file_url, mime_type}
// func handleUpload(w http.ResponseWriter, r *http.Request) {
// 	w.Header().Set("Content-Type", "application/json; charset=utf-8")
// 	if db == nil {
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": dbUnavailableMsg})
// 		return
// 	}
// 	if r.Method != http.MethodPost {
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": "仅支持 POST"})
// 		return
// 	}
// 	uploader := r.URL.Query().Get("from")

// 	// 不限制文件大小：直接用 ParseMultipartForm，内存部分用 32MB，其余落临时文件
// 	if err := r.ParseMultipartForm(32 << 20); err != nil {
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": "解析上传失败: " + err.Error()})
// 		return
// 	}
// 	file, header, err := r.FormFile("file")
// 	if err != nil {
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": "缺少 file 字段: " + err.Error()})
// 		return
// 	}
// 	defer file.Close()

// 	fileID := genFileID()
// 	originalName := header.Filename
// 	storedName := fileID + filepath.Ext(originalName)
// 	storedPath := filepath.Join(uploadDir, storedName)

// 	dst, err := os.Create(storedPath)
// 	if err != nil {
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": "创建文件失败: " + err.Error()})
// 		return
// 	}
// 	written, err := io.Copy(dst, file)
// 	dst.Close()
// 	if err != nil {
// 		os.Remove(storedPath)
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": "写入文件失败: " + err.Error()})
// 		return
// 	}

// 	// 探测 MIME（取前 512 字节）
// 	mimeType := header.Header.Get("Content-Type")
// 	if mimeType == "" || mimeType == "application/octet-stream" {
// 		buf := make([]byte, 512)
// 		if n, _ := file.ReadAt(buf, 0); n > 0 {
// 			mimeType = http.DetectContentType(buf[:n])
// 		}
// 	}
// 	fileType := classifyFileType(mimeType, originalName)

// 	_, err = db.Exec(`INSERT INTO files (file_id, original_name, stored_name, file_size, mime_type, file_type, uploader)
// 		VALUES (?, ?, ?, ?, ?, ?, ?)`, fileID, originalName, storedName, written, mimeType, fileType, uploader)
// 	if err != nil {
// 		os.Remove(storedPath)
// 		json.NewEncoder(w).Encode(map[string]interface{}{"success": false, "msg": "记录文件失败: " + err.Error()})
// 		return
// 	}

// 	fileURL := "/file/" + fileID
// 	log.Printf("文件上传: id=%s name=%s size=%d type=%s from=%s", fileID, originalName, written, fileType, uploader)
// 	json.NewEncoder(w).Encode(map[string]interface{}{
// 		"success": true, "file_id": fileID, "file_name": originalName,
// 		"file_size": written, "file_type": fileType, "file_url": fileURL, "mime_type": mimeType,
// 	})
// }

// // handleFileDownload: GET /file/<file_id>
// func handleFileDownload(w http.ResponseWriter, r *http.Request) {
// 	if db == nil {
// 		http.Error(w, dbUnavailableMsg, http.StatusServiceUnavailable)
// 		return
// 	}
// 	fileID := strings.TrimPrefix(r.URL.Path, "/file/")
// 	fileID = strings.TrimSpace(fileID)
// 	if fileID == "" {
// 		http.Error(w, "缺少文件 ID", http.StatusBadRequest)
// 		return
// 	}
// 	var storedName, originalName string
// 	var mimeType string
// 	err := db.QueryRow("SELECT stored_name, original_name, mime_type FROM files WHERE file_id = ?", fileID).
// 		Scan(&storedName, &originalName, &mimeType)
// 	if err != nil {
// 		http.Error(w, "文件不存在", http.StatusNotFound)
// 		return
// 	}
// 	storedPath := filepath.Join(uploadDir, storedName)
// 	f, err := os.Open(storedPath)
// 	if err != nil {
// 		http.Error(w, "文件读取失败", http.StatusInternalServerError)
// 		return
// 	}
// 	defer f.Close()
// 	stat, err := f.Stat()
// 	if err != nil {
// 		http.Error(w, "文件状态读取失败", http.StatusInternalServerError)
// 		return
// 	}
// 	if mimeType == "" {
// 		mimeType = "application/octet-stream"
// 	}
// 	w.Header().Set("Content-Type", mimeType)
// 	w.Header().Set("Content-Disposition", fmt.Sprintf("inline; filename*=UTF-8''%s", url.PathEscape(originalName)))
// 	w.Header().Set("Content-Length", strconv.FormatInt(stat.Size(), 10))
// 	http.ServeContent(w, r, originalName, stat.ModTime(), f)
// }

// // ---------- HTTP 路由 ----------

// func wsHandler(w http.ResponseWriter, r *http.Request) {
// 	handleWS(w, r)
// }

// func main() {
// 	// 默认监听所有网卡（0.0.0.0），这样既可用 127.0.0.1 本地连接，
// 	// 也可用本机真实网卡 IP 或局域网内其他机器访问。
// 	// 仍可通过命令行参数覆盖，例如：chat-server 192.168.1.10:8765
// 	addr := "0.0.0.0:8765"
// 	if len(os.Args) > 1 {
// 		addr = os.Args[1]
// 	}
// 	listenAddr = addr

// 	// 先解析路径配置（agentHome/agentPython/agentProject），initDB 才能把默认
// 	// 上传目录放到用户可写目录下；数据库连接失败时 db 保持 nil，handler 返回明确错误。
// 	initOnDemandConfig()
// 	initDB()
// 	if db != nil {
// 		defer db.Close()
// 	}

// 	http.HandleFunc("/ws", wsHandler)
// 	http.HandleFunc("/upload", handleUpload)
// 	http.HandleFunc("/file/", handleFileDownload)

// 	log.Printf("聊天服务器启动，监听地址: %s", addr)
// 	log.Printf("数据库: MariaDB %s:%s/%s", getEnv("MYSQL_HOST", "localhost"), getEnv("MYSQL_PORT", "3306"), getEnv("MYSQL_DB", "agentchat"))
// 	log.Printf("唤醒模式: %s（ondemand=服务端按需拉起；daemon=agent 常驻守护）", readWakeMode())
// 	err := http.ListenAndServe(addr, nil)
// 	if err != nil {
// 		log.Fatal("服务器启动失败:", err)
// 	}
// }
