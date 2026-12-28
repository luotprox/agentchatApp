#!/bin/bash
set -e

# 开发/测试辅助脚本：在项目根目录启动 fake MySQL 与 Go 后端。
# 路径按脚本自身位置推断，不依赖特定工作目录或开发机路径。
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== 启动 MySQL 伪装服务器 (3306) ==="
cd "$ROOT"
python3 fake_mysql.py > /tmp/fake_mysql.log 2>&1 &
FAKE_PID=$!
sleep 1
if ss -tlnp 2>/dev/null | grep -q 3306; then
    echo "3306 端口已监听 (PID=$FAKE_PID)"
else
    echo "WARNING: 3306 端口未监听"
    cat /tmp/fake_mysql.log
fi

# [JAVA-MIGRATION 2026-12-28] 假装删除 Go 后端：以下整段启动逻辑已注释停用。
# Go 源码与 backend/chat-server 二进制均保留，供后续 Java/Go 双跑协议对比。
# 恢复方式：还原 start_backend.sh.bak_20261228_java_migration 或取消注释。
# echo "=== 启动 AgentChat 后端 (0.0.0.0:8765) ==="
# cd "$ROOT/backend"
# ./chat-server 0.0.0.0:8765 > /tmp/chat-server.log 2>&1 &
# CHAT_PID=$!
# sleep 3
# if ss -tlnp 2>/dev/null | grep -q 8765; then
#     echo "8765 端口已监听 (PID=$CHAT_PID)"
# else
#     echo "WARNING: 8765 端口未监听"
#     cat /tmp/chat-server.log
# fi
#
# echo "=== 后端日志 ==="
# cat /tmp/chat-server.log 2>/dev/null || echo "无日志"
#
# echo "=== 前台等待后端进程 (PID=$CHAT_PID) ==="
# wait $CHAT_PID 2>/dev/null
# echo "后端已退出"
echo "[JAVA-MIGRATION] Go 后端启动已停用；请运行 backend-java/ 中的 Java 后端"

