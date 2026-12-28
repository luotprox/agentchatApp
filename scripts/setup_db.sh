#!/bin/sh
# AgentChat 自动建库授权脚本（由 deb postinst 调用，以 root 执行）
#
# 依赖 mariadb-server 已安装（deb Depends 保证）。幂等：重复执行不破坏已有数据。
# 连接策略：
#   1) 优先通过 unix socket 免密连接本地 root（Debian/Ubuntu 的 mariadb-server 默认 root 走 unix_socket 认证）；
#   2) 若失败，尝试 CC/环境变量提供的凭据；仍失败则打印指引并返回 0，不阻断 apt 安装。
set -u

DB_NAME="agentchat"
DB_USER="agentchat"
DB_PASSWORD="agentchat"

log() { echo "[agentchat-db] $*"; }

# 找到 mariadb 客户端
MARIADB=""
for c in mariadb mysql; do
    if command -v "$c" >/dev/null 2>&1; then
        MARIADB="$c"
        break
    fi
done
if [ -z "$MARIADB" ]; then
    log "未找到 mariadb/mysql 客户端，跳过自动建库；请手动安装 mariadb-server 后重新运行。"
    exit 0
fi

# 确保 MariaDB 服务运行（systemd 或 sysvinit，兼容容器无 systemd 场景）
start_service() {
    if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
        systemctl start mariadb >/dev/null 2>&1 || systemctl start mysql >/dev/null 2>&1 || true
    elif command -v service >/dev/null 2>&1; then
        service mariadb start >/dev/null 2>&1 || service mysql start >/dev/null 2>&1 || true
    fi
}
start_service

# 等待 socket 就绪（最多约 15 秒）
i=0
while [ "$i" -lt 15 ]; do
    if "$MARIADB" -u root -e "SELECT 1" >/dev/null 2>&1; then
        break
    fi
    sleep 1
    i=$((i + 1))
done

# 用 Unix root 执行建库授权
SQL="
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASSWORD';
CREATE USER IF NOT EXISTS '$DB_USER'@'127.0.0.1' IDENTIFIED BY '$DB_PASSWORD';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'127.0.0.1';
FLUSH PRIVILEGES;
"

if "$MARIADB" -u root -e "$SQL" >/dev/null 2>&1; then
    log "数据库已配置：库 $DB_NAME，用户 $DB_USER@localhost / $DB_USER@127.0.0.1（密码 $DB_PASSWORD）"
    log "Java 后端默认连接 localhost:3306/$DB_NAME，直接运行 agentchat server 即可。"
else
    log "无法通过本地 root 自动建库（可能 root 已设密码或服务未就绪）。"
    log "请手动执行：agentchat db init 查看建库授权 SQL，然后重启后端。"
fi
exit 0
