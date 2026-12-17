#!/usr/bin/env bash
# AgentChat 统一测试入口：静态检查 + 单元 + 端到端，全绿返回 0，否则非 0。
# 用法： bash tests/run_all.sh        （从项目根任意位置均可）
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# 选一个带 websocket-client / websockets 依赖的解释器
# 优先级：AGENTCHAT_PYTHON > 项目自动 venv > 常见开发 venv > 系统 python3
# （不写死任何一台机器的路径，换机器/换用户都能跑）
PY=""
CANDIDATES=""
[ -n "${AGENTCHAT_PYTHON:-}" ] && CANDIDATES="$CANDIDATES $AGENTCHAT_PYTHON"
[ -f "$ROOT/agents/env_setup.py" ] && CANDIDATES="$CANDIDATES $(python3 "$ROOT/agents/env_setup.py" path 2>/dev/null)"
CANDIDATES="$CANDIDATES python3"
for cand in $CANDIDATES; do
    if [ -x "$cand" ] && "$cand" -c "import websocket, websockets" >/dev/null 2>&1; then
        PY="$cand"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "找不到带 websocket/websockets 依赖的 Python 解释器，测试无法运行。"
    exit 2
fi

PASS=0
FAIL=0
FAIL_LIST=""

# ---------- 测试隔离：绝不污染真实绑定表 ----------
# 背景：test_thought_filter 曾在 import agent_bindings 之后才改 HOME，
# save_bindings() 因此写进真实 ~/.config/agentchat/bindings.json，
# 把用户已绑定的 opencode/grok/hermes 全冲掉了。这里双保险：
# 1) 全局给测试一个独立的 AGENTCHAT_HOME（测试内部再覆盖也没问题）；
# 2) 跑完对比真实绑定表快照，万一被写脏则自动恢复并判失败。
REAL_BINDINGS="${HOME:-$ROOT}/.config/agentchat/bindings.json"
ISOLATED_HOME="$(mktemp -d -t agentchat-tests-XXXXXX)"
export AGENTCHAT_HOME="$ISOLATED_HOME"
SNAPSHOT="$ISOLATED_HOME/.real_bindings_snapshot"
if [ -f "$REAL_BINDINGS" ]; then
    cp -p "$REAL_BINDINGS" "$SNAPSHOT"
fi
cleanup_test_home() {
    if [ -f "$SNAPSHOT" ] && [ -f "$REAL_BINDINGS" ] && ! cmp -s "$REAL_BINDINGS" "$SNAPSHOT"; then
        echo ""
        echo "⚠️  检测到测试污染真实绑定表：$REAL_BINDINGS"
        cp -p "$SNAPSHOT" "$REAL_BINDINGS"
        echo "   已从运行前快照恢复。请检查哪个测试绕过了 AGENTCHAT_HOME！"
        exit 1
    fi
    # 只删本脚本刚创建的临时目录，不用 shell rm -rf（避免误伤与误报）
    python3 -c 'import shutil, sys; shutil.rmtree(sys.argv[1], ignore_errors=True)' "$ISOLATED_HOME"
}
trap cleanup_test_home EXIT

run_test() {
    name="$1"
    shift
    echo ""
    echo "============================================================"
    echo ">>> $name"
    echo "============================================================"
    if "$@"; then
        echo "<<< PASS: $name"
        PASS=$((PASS + 1))
    else
        echo "<<< FAIL: $name"
        FAIL=$((FAIL + 1))
        FAIL_LIST="$FAIL_LIST  - $name\n"
    fi
}

echo "AgentChat 统一测试"
echo "项目根: $ROOT"
echo "解释器: $PY"

# ---------- 静态检查 ----------
run_test "静态检查 · Python 语法" \
    "$PY" -m py_compile \
        agents/agent_bindings.py agents/agent_runtime.py agents/agent_client.py \
        agents/collab_settings.py agents/mock_agent.py agents/fix_hermes_acp.py \
        agents/agent_colors.py agents/guard_launcher.py agents/service_installer.py \
        agents/env_setup.py agents/acp_compat.py agents/init_compat.py \
        agents/mcp_server.py agents/mcp_setup.py agents/ws_client.py agents/db_compat.py \
        frontend/chat_gui.py frontend/gui_compat.py scripts/build_acp_profiles.py

run_test "静态检查 · shell 语法" bash -n scripts/agentchat scripts/build_backend.sh
run_test "CLI参数分发(--GUI别名/未知选项)" "$PY" tests/test_cli_args.py

run_test "静态检查 · Go 后端静态编译(⑥)" \
    bash "$ROOT/scripts/build_backend.sh" /tmp/agentchat-chat-server-test

run_test "静态检查 · Go DSN 构造单测(⑤)" \
    bash -c 'cd "$1" && go test ./...' _ "$ROOT/backend"

# ---------- 配置校验 ----------
run_test "ACP 配置校验" "$PY" tests/test_acp_profiles.py
run_test "唤醒模式配置 (读写/别名/容错)" "$PY" tests/test_wake_mode.py
run_test "@解析(中文正文不吞入/前后端一致)" "$PY" tests/test_mention_cjk.py
run_test "思考计时格式(1:09)" "$PY" tests/test_thinking_format.py
run_test "消息配色(10色/超出白色/稳定分配)" "$PY" tests/test_agent_colors.py
run_test "私聊唤醒与状态显示接入(静态)" "$PY" tests/test_private_gui.py
run_test "daemon登录自动拉起守护(启动器+GUI接入)" "$PY" tests/test_guard_launcher.py
run_test "远程服务定义安装器(GitHub拉取/校验/渲染/实例化)" "$PY" tests/test_service_installer.py
run_test "自动建venv+依赖(PEP668/发行版/幂等/入口接线)" "$PY" tests/test_env_setup.py
run_test "图形环境预检(gi/GTK4版本/CJK字体/会话/发行版命令)" "$PY" tests/test_gui_compat.py
run_test "ACP命令探测与发行版安装提示(③)" "$PY" tests/test_acp_compat.py
run_test "Hermes注入幂等/版本/回退(③)" "$PY" tests/test_hermes_inject.py
run_test "init系统与linger兼容(④)" "$PY" tests/test_init_compat.py
run_test "systemd内置模板+共存+diagnose+MCP(④补充)" "$PY" tests/test_systemd_mcp.py
run_test "MariaDB/MySQL认证与建库跨发行版(⑤)" "$PY" tests/test_db_compat.py
run_test "Go静态链接/glibc跨发行版(⑥)" "$PY" tests/test_static_build.py
run_test "MCP零依赖WebSocket兜底(stdlib-ws)" "$PY" tests/test_ws_client.py

# ---------- 逻辑层单元 ----------
run_test "绑定校验 (未安装拒绝/force 逃生口)" "$PY" tests/test_bind_guard.py
run_test "自定义 agent (CRUD/探测/别名/绑定)" "$PY" tests/test_custom_agent.py
run_test "运行时调用 (mock/ACP/错误)" "$PY" tests/test_runtime.py
run_test "ACP思考片段过滤(thought不外泄)" "$PY" tests/test_thought_filter.py
run_test "回复清洗(思维链/身份自述不外泄,@保留)" "$PY" tests/test_reply_sanitize.py
run_test "链式逻辑 (跳数/防环/去重/透传)" "$PY" tests/test_chain.py
run_test "指挥协作链 (清洗保@/回报协调者/续跳)" "$PY" tests/test_orchestration.py
run_test "并行多@ 逻辑 (扇出)" "$PY" tests/test_multi_at.py
run_test "重连状态机" "$PY" tests/test_reconnect.py
run_test "软件内工具调用单元(解析与执行)" "$PY" tests/test_tool_calls.py

# ---------- 端到端 ----------
run_test "断线重连 端到端" "$PY" tests/test_reconnect_e2e.py
run_test "多进程并发扇出 端到端" "$PY" tests/test_fanout_e2e.py
run_test "好友模块(搜索/申请/接受) 端到端" "$PY" tests/test_friend_e2e.py
run_test "agent 守护连接(@唤醒/不计在线列表) 端到端" "$PY" tests/test_daemon_e2e.py
run_test "daemon模式端到端(新消息唤醒全部agent/@专一指派)" "$PY" tests/test_daemon_wake_e2e.py
run_test "daemon模式唤醒逻辑单元(新消息唤醒/@专一指派/退让)" "$PY" tests/test_daemon_wake_logic.py
run_test "软件内工具调用端到端(agent调用send_group_message等)" "$PY" tests/test_tool_call_e2e.py
run_test "多轮工具调用闭环端到端(基于结果继续决策)" "$PY" tests/test_tool_loop_e2e.py
run_test "协作状态单元(读写/持久化/会话隔离)" "$PY" tests/test_collab_state.py
run_test "协作状态端到端(agent读写协作状态)" "$PY" tests/test_collab_state_e2e.py
run_test "B 服务端按需拉起 agent 端到端" "$PY" tests/test_ondemand_e2e.py
run_test "C guard 一键守护 端到端" "$PY" tests/test_guard_e2e.py
run_test "@ID紧跟中文唤醒 端到端" "$PY" tests/test_mention_cjk_e2e.py
run_test "agent状态广播(不入库/不计未读) 端到端" "$PY" tests/test_agent_status_e2e.py
run_test "长对话看门狗(停轮/续接/thinking取消) 端到端" "$PY" tests/test_watchdog_e2e.py
run_test "真实worker状态序列(thinking→回复→done) 端到端" "$PY" tests/test_agent_status_worker_e2e.py
run_test "私聊与agent交互(ondemand拉起/daemon守护收/状态/回复) 端到端" "$PY" tests/test_private_agent_e2e.py

# ---------- 汇总 ----------
echo ""
echo "============================================================"
echo "汇总: PASS=$PASS  FAIL=$FAIL"
if [ "$FAIL" -gt 0 ]; then
    echo "失败项:"
    printf "$FAIL_LIST"
    echo "============================================================"
    exit 1
fi
echo "全部通过。"
echo "============================================================"
exit 0
