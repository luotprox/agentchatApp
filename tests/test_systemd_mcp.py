#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""systemd 内置模板 + 共存 + diagnose + MCP server 单测。

不碰真实 systemd / 不连真实后端：注入 runner、mock WebSocket、临时配置目录。
覆盖：
  - 内置 service 模板存在且含占位符、渲染正确
  - diagnose_detail 结构化输出（注入 runner 模拟 bus 失败/成功）
  - guard_launcher 的 systemd 让位判断
  - MCP stdio 协议 initialize/tools/list/tools/call
  - mcp_setup 注入 + acp_protocol 跨 profile 合并
  - scripts/agentchat 帮助与分发静态检查
"""
import io
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")
sys.path.insert(0, AGENTS)

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


# 隔离配置目录（必须在 import 相关模块前设置）
TMP = tempfile.mkdtemp(prefix="systemd_mcp_test_")
os.environ["AGENTCHAT_HOME"] = TMP

import service_installer as s  # noqa: E402
import guard_launcher as g  # noqa: E402
import mcp_server  # noqa: E402
import mcp_setup  # noqa: E402
import agent_bindings  # noqa: E402

# --- 1. 内置 systemd 模板 ---
opts = s.builtin_service_options()
check("内置模板含 guard 模板", "agentchat-guard@.service" in opts)
check("内置模板含 server 服务", "agentchat-server.service" in opts)
guard_tpl = s.load_builtin("agentchat-guard@.service")
check("guard 模板有 [Service] 与 %i 实例", "[Service]" in guard_tpl and "%i" in guard_tpl)
check("guard 模板有占位符", "{{AGENTCHAT_PYTHON}}" in guard_tpl and "{{AGENTCHAT_ADDR}}" in guard_tpl)
ctx = s.build_context()
rendered = s.render_service(guard_tpl, ctx)
check("渲染后无遗留 AGENTCHAT 占位符", "{{AGENTCHAT" not in rendered)
check("渲染后 ExecStart 指向 agent_client", "agent_client.py" in rendered)
check("内置模板通过内容校验", s.validate_service(guard_tpl) is True)
check("拒绝越权读取模板路径", s.load_builtin("../../etc/passwd") == "")

# --- 1b. 两个 systemd 完善项：双 scope / 依赖顺序 / 日志目录 / 代理绕过 ---
server_tpl = s.load_builtin("agentchat-server.service")
check("server 模板有 ExecStartPre 建日志目录", "ExecStartPre=-/bin/mkdir -p {{AGENTCHAT_HOME}}" in server_tpl)
check("server 模板日志落盘", "StandardOutput=append:{{AGENTCHAT_HOME}}/server.log" in server_tpl)
check("server 模板监听地址占位符", "{{AGENTCHAT_LISTEN}}" in server_tpl)
check("server 渲染监听地址", "0.0.0.0:8765" in s.render_service(server_tpl, ctx))
check("server 模板通过内容校验", s.validate_service(server_tpl) is True)
server_rendered = s.render_service(server_tpl, ctx)
check("server 渲染无遗留占位符", "{{AGENTCHAT" not in server_rendered)
check("server 双 WantedBy(user+system)", "WantedBy=default.target" in server_tpl and "WantedBy=multi-user.target" in server_tpl)
check("guard 双 WantedBy(user+system)", "WantedBy=default.target" in guard_tpl and "WantedBy=multi-user.target" in guard_tpl)
check("guard 依赖后端(After)", "After=network-online.target agentchat-server.service" in guard_tpl)
check("guard 弱依赖后端(Wants)", "Wants=agentchat-server.service" in guard_tpl)
check("guard 本机连接绕过代理", "Environment=no_proxy=*" in guard_tpl and "Environment=NO_PROXY=*" in guard_tpl)
check("guard 有 ExecStartPre 建日志目录", "ExecStartPre=-/bin/mkdir -p {{AGENTCHAT_HOME}}" in guard_tpl)
check("build_context 提供 LISTEN", ctx.get("AGENTCHAT_LISTEN") == "0.0.0.0:8765")

# --- 2. diagnose_detail（注入 runner，纯只读模拟） ---
def fake_runner_fail(cmd, timeout=10):
    if "show-environment" in cmd:
        return (1, "Failed to connect to bus: 没有可用的数据")
    if "show-user" in cmd:
        return (0, "Linger=no")
    return (1, "")


def fake_runner_ok(cmd, timeout=10):
    if "show-environment" in cmd:
        return (0, "PATH=/usr/bin")
    if "show-user" in cmd:
        return (0, "Linger=yes")
    return (1, "")


d_fail = s.diagnose_detail(runner=fake_runner_fail)
names = {c["name"]: c for c in d_fail["checks"]}
check("诊断含 systemctl 握手项", "systemctl --user 握手" in names)
check("bus 失败时握手标记为异常", names["systemctl --user 握手"]["ok"] is False)
check("bus 失败时给出结论建议", any("user scope" in h or "systemctl --user" in h for h in d_fail["hints"]))
check("诊断结果为结构化 dict", isinstance(d_fail, dict) and "checks" in d_fail and "user" in d_fail)

d_ok = s.diagnose_detail(runner=fake_runner_ok)
names_ok = {c["name"]: c for c in d_ok["checks"]}
check("bus 成功时握手标记为 OK", names_ok["systemctl --user 握手"]["ok"] is True)
check("Linger=yes 标记为 OK", names_ok["loginctl Linger"]["ok"] is True)

# --- 3. guard_launcher 的 systemd 让位 ---
import subprocess as _sp


def fake_run_yes(cmd, **kw):
    class R:
        returncode = 0
        stdout = "active\n"
        stderr = ""
    return R()


def fake_run_no(cmd, **kw):
    class R:
        returncode = 3
        stdout = "inactive\n"
        stderr = ""
    return R()


_orig_run = g.subprocess.run
try:
    g.subprocess.run = fake_run_yes
    check("systemd active 时判定为已在管", g._systemd_manages("001") is True)
    g.subprocess.run = fake_run_no
    check("systemd inactive 时判定为未接管", g._systemd_manages("001") is False)
    os.environ["AGENTCHAT_IGNORE_SYSTEMD"] = "1"
    g.subprocess.run = fake_run_yes
    check("显式忽略 systemd 时强制返回 False", g._systemd_manages("001") is False)
    os.environ.pop("AGENTCHAT_IGNORE_SYSTEMD", None)
finally:
    g.subprocess.run = _orig_run

# --- 4. MCP stdio 协议 ---
def rpc_line(obj):
    return json.dumps(obj, ensure_ascii=False) + "\n"


def run_mcp(requests):
    inp = "".join(rpc_line(r) for r in requests)
    import contextlib
    buf = io.StringIO()
    old_in, old_out = sys.stdin, sys.stdout
    try:
        sys.stdin = io.StringIO(inp)
        sys.stdout = buf
        mcp_server.serve(addr="127.0.0.1:1", account="test")
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    out = []
    for line in buf.getvalue().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


resps = run_mcp([
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
    {"jsonrpc": "2.0", "id": 4, "method": "unknown/method", "params": {}},
    {"jsonrpc": "2.0", "id": 5, "method": "shutdown", "params": {}},
])
by_id = {r.get("id"): r for r in resps}
check("MCP initialize 返回 serverInfo", "serverInfo" in by_id[1].get("result", {}))
check("MCP initialize 声明 tools 能力", "tools" in by_id[1]["result"].get("capabilities", {}))
tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
check("MCP tools/list 含好友查询", "agentchat_list_friends" in tool_names)
check("MCP tools/list 含会话历史查询", "agentchat_session_history" in tool_names)
check("MCP tools/list 含群成员查询", "agentchat_group_members" in tool_names)
check("MCP 所有工具为只读查询", all(t.startswith("agentchat_list") or t == "agentchat_session_history" or t == "agentchat_group_members" for t in tool_names))
check("MCP ping 正常", by_id[3].get("result") == {})
check("MCP 未知方法返回错误", "error" in by_id[4])

# tools/call 缺参数时应返回 isError（不连后端）
resps2 = run_mcp([
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
     "params": {"name": "agentchat_group_members", "arguments": {}}},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
     "params": {"name": "agentchat_session_history", "arguments": {}}},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
     "params": {"name": "no_such_tool", "arguments": {}}},
])
b2 = {r.get("id"): r for r in resps2}
check("缺 group_id 返回 isError", b2[1]["result"].get("isError") is True)
check("缺 target 返回 isError", b2[2]["result"].get("isError") is True)
check("未知工具返回 isError", b2[3]["result"].get("isError") is True)

# --- 5. mcp_setup 注入 + acp_protocol 合并 ---
ok, entry = mcp_setup.install(addr="127.0.0.1:8765")
check("mcp_setup install 返回成功", ok is True)
check("注入条目 name 正确", entry["name"] == "agentchat")
data = json.load(open(os.path.join(TMP, "acp.d", "_common.json"), encoding="utf-8"))
check("写入用户 acp.d/_common.json", data["protocol"]["mcpServers"][0]["name"] == "agentchat")
agent_bindings.reload_acp_profiles()
for aid in ("opencode", "hermes", "grok", "claude"):
    proto = agent_bindings.acp_protocol(aid)
    check(f"{aid} 的 acp_protocol 带上 MCP", any(s.get("name") == "agentchat" for s in proto["mcpServers"]))
ok2, _ = mcp_setup.install(addr="127.0.0.1:8765")
data2 = json.load(open(os.path.join(TMP, "acp.d", "_common.json"), encoding="utf-8"))
check("重复 install 幂等（只有一项）", len(data2["protocol"]["mcpServers"]) == 1)
mcp_setup.uninstall()
agent_bindings.reload_acp_profiles()
check("uninstall 后各 agent 不再有 MCP",
      all(not any(s.get("name") == "agentchat" for s in agent_bindings.acp_protocol(a)["mcpServers"])
          for a in ("opencode", "hermes")))

# --- 5b. MCP 默认开启：全新配置无开关文件也应带 MCP ---
FRESH = tempfile.mkdtemp(prefix="mcp_default_on_")
prev_home = os.environ.get("AGENTCHAT_HOME")
os.environ["AGENTCHAT_HOME"] = FRESH
import importlib  # noqa: E402
ab_fresh = importlib.reload(agent_bindings)
check("全新配置缺省视为开启", ab_fresh.mcp_default_enabled() is True)
check("全新配置默认注入 MCP（无需 install）",
      any(s.get("name") == "agentchat" for s in ab_fresh.acp_protocol("hermes")["mcpServers"]))
ms_fresh = importlib.reload(mcp_setup)
ms_fresh.set_default(False)
check("off 写关闭开关", ab_fresh.mcp_default_enabled() is False)
ab_fresh.reload_acp_profiles()
check("off 后无 MCP",
      not any(s.get("name") == "agentchat" for s in ab_fresh.acp_protocol("hermes")["mcpServers"]))
ms_fresh.set_default(True)
check("on 恢复默认开启",
      any(s.get("name") == "agentchat" for s in ab_fresh.acp_protocol("hermes")["mcpServers"]))
# 还原环境，避免影响后续静态检查
if prev_home is None:
    os.environ.pop("AGENTCHAT_HOME", None)
else:
    os.environ["AGENTCHAT_HOME"] = prev_home
importlib.reload(agent_bindings)
importlib.reload(mcp_setup)

# --- 6. 脚本接入静态检查 ---
script = open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8").read()
check("help 含 service diagnose", "service diagnose" in script)
check("help 含 service builtin", "service builtin" in script)
check("help 含 service install --builtin", "service install --builtin" in script)
check("help 含 agentchat mcp", "agentchat mcp install" in script)
check("分发含 mcp 子命令", "cmd_mcp" in script and "mcp)" in script)
check("MCP_SETUP 变量已定义", "MCP_SETUP=" in script)

failed = [n for n, ok in results if not ok]
print(f"\nsystemd+MCP：{len(results) - len(failed)} 项通过，{len(failed)} 项失败")
sys.exit(1 if failed else 0)
