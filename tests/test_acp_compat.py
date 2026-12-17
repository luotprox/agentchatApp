#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""③ ACP 命令跨版本探测与发行版安装提示测试（无真实 agent 依赖）。"""

import json
import os
import shlex
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")
TMP = tempfile.mkdtemp(prefix="agentchat-acp-compat-")
os.environ["AGENTCHAT_HOME"] = TMP
sys.path.insert(0, AGENTS)

import agent_bindings  # noqa: E402
import acp_compat  # noqa: E402

PASSED = []


def check(name, cond):
    if not cond:
        raise AssertionError(name)
    PASSED.append(name)


def write_fake_agent(name, ok=True):
    path = os.path.join(TMP, name + ".py")
    if ok:
        body = (
            "import sys, json\n"
            "req=json.loads(sys.stdin.readline())\n"
            "print(json.dumps({'jsonrpc':'2.0','id':req['id'],"
            "'result':{'protocolVersion':1,'capabilities':{}}}))\n"
        )
    else:
        body = "import sys\nsys.exit(3)\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return f"{shlex.quote(sys.executable)} {shlex.quote(path)}"


# 1. 用户 profile 的候选命令字段能进目录
prof_dir = os.path.join(TMP, "acp.d", "fakeagent")
os.makedirs(prof_dir, exist_ok=True)
with open(os.path.join(prof_dir, "acp.json"), "w", encoding="utf-8") as f:
    json.dump({"id": "fakeagent", "acp_cmd": "definitely-missing-acp",
               "acp_cmd_candidates": ["missing-one", "missing-two"]}, f)
agent_bindings.reload_acp_profiles()
check("profile acp_cmd_candidates 合并进目录",
      agent_bindings.AGENT_CATALOG["fakeagent"]["acp_cmd_candidates"] == ["missing-one", "missing-two"])

# 2. 真握手探测（成功/失败）
good = write_fake_agent("good", True)
bad = write_fake_agent("bad", False)
ok, detail = acp_compat.probe_acp_command("fakeagent", good, timeout=5)
check("标准 initialize 握手成功", ok and "协议版本" in detail)
ok, detail = acp_compat.probe_acp_command("fakeagent", bad, timeout=5)
check("agent 直接退出判为失败", not ok)
ok, detail = acp_compat.probe_acp_command("fakeagent", "definitely-missing-acp", timeout=5)
check("不存在的命令判为失败", not ok and "找不到" in detail)

# 3. 探测成功后固化到用户 profile，并且失败候选不会覆盖
acp_compat.ACP_COMMAND_CANDIDATES["fakeagent"] = [good]
result = acp_compat.verify_or_fix("fakeagent", persist=True, timeout=5)
check("找到可用命令", result["ok"] and result["command"] == good)
check("命令写入用户 profile", result["changed"] and os.path.isfile(result["profile"]))
with open(result["profile"], encoding="utf-8") as f:
    saved = json.load(f)
check("profile 内容为新命令", saved.get("acp_cmd") == good)

acp_compat.ACP_COMMAND_CANDIDATES["fakeagent"] = [bad, "another-missing"]
agent_bindings.AGENT_CATALOG["fakeagent"]["acp_cmd"] = "another-missing"
result2 = acp_compat.verify_or_fix("fakeagent", persist=True, timeout=5)
check("全部失败不写 profile", not result2["ok"] and not result2["changed"])
with open(result2.get("profile") or result["profile"], encoding="utf-8") as f:
    check("旧 profile 未被失败探测破坏", json.load(f).get("acp_cmd") == good)

# 4. 发行版安装提示
hint_npm = acp_compat.install_hint("opencode", family="debian", os_release_path="/nonexistent")
check("Debian npm 前置命令", "apt install nodejs npm" in hint_npm["prerequisite"])
check("opencode 安装提示与候选", "opencode-ai" in hint_npm["install"]
      and "opencode acp" in hint_npm["acp_cmd_candidates"])
hint_known = acp_compat.install_hint("hermes", family="arch", os_release_path="/nonexistent")
check("Hermes 提示包含 fix 命令", "--fix-hermes-acp" in hint_known["install"])
hint_unknown = acp_compat.install_hint("some-unlisted-agent", family="alpine",
                                       os_release_path="/nonexistent")
check("未知 agent 指向官方 ACP 文档", "agentclientprotocol.com" in hint_unknown["official_url"])

# 5. 命令入口接线
with open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8") as f:
    script = f.read()
check("agentchat 接入 acp-check", "acp-check)" in script and "cmd_acp check" in script)
check("agentchat 接入 acp-hint", "acp-hint)" in script and "cmd_acp hint" in script)
check("帮助已更新为 GTK4", "启动 GTK4 图形前端窗口" in script)
check("帮助含自定义 agent 命令", "/custom-agent list|add|remove" in script)
check("帮助含 setup 的 venv-only 选项", "[--venv-only]" in script)
check("帮助含 acp-check --fix 示例", "acp-check opencode --fix" in script)

with open(os.path.join(AGENTS, "agent_client.py"), encoding="utf-8") as f:
    client = f.read()
check("/help 声明只列软件内部命令", "这里只列无GUI软件内部的 / 命令" in client)
check("/help 不再混入终端守护命令", "agentchat guard" not in client)
check("/help 不再混入终端 ACP 修复命令", "agentchat --fix-hermes-acp" not in client)

print(f"ACP 兼容层：{len(PASSED)} 项通过")
