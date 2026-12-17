#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端验证 agent_runtime.invoke：mock / ACP / 错误路径三种模式。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")

td = tempfile.TemporaryDirectory()
home = td.name
os.environ["HOME"] = home
os.environ.pop("AGENTCHAT_HOME", None)
os.makedirs(os.path.join(home, ".config", "agentchat"), exist_ok=True)

sys.path.insert(0, AGENTS)
import agent_bindings as ab
import agent_runtime as rt

bindings = {"version": 1, "bindings": [{
    "account_id": "u-test", "agent_type": "mock", "credential_ref": "",
    "session_id": "", "workdir": "", "mode": "mock", "created_at": "2026-12-13 00:00:00",
}]}
ab.save_bindings(bindings)
runtime = rt.AgentRuntime(timeout=15)

# 1) mock 模式
ok, reply, meta = runtime.invoke("u-test", "hello chain", reuse=False)
print("MOCK invoke ok=", ok, "mode=", meta.get("mode"))
print("   reply=", repr(reply[:80]))
assert ok and "hello chain" in reply, "mock 调用失败"

# 2) ACP 模式（mock_agent.py --acp）
bindings["bindings"][0]["mode"] = "acp"
bindings["bindings"][0]["command"] = sys.executable + " " + os.path.join(AGENTS, "mock_agent.py") + " --acp"
ab.save_bindings(bindings)
ok, reply, meta = runtime.invoke("u-test", "hello acp", reuse=False)
print("ACP invoke ok=", ok, "mode=", meta.get("mode"), "sid=", meta.get("session_id"))
print("   reply=", repr(reply[:80]))
assert ok and "hello acp" in reply, "ACP 调用失败"
assert meta.get("session_id"), "ACP 未回填 sessionId"

# 3) 错误路径：确定性错误不应返回空串
bindings["bindings"][0]["mode"] = "acp"
bindings["bindings"][0]["command"] = "definitely-not-a-real-binary-xyz"
ab.save_bindings(bindings)
ok, reply, meta = runtime.invoke("u-test", "x", reuse=False)
print("BAD-CMD invoke ok=", ok, "error-msg=", repr(reply[:80]))
assert not ok and reply, "错误路径未返回明确错误信息"
assert "找不到命令" in reply and "acp-check" in reply, "缺命令时应给出可执行的排查提示"

# 4) 坏会话自愈：绑定表里的旧 sessionId 恢复后 prompt 失败，应清掉旧 id 改走
#    session/new 重试成功（复现 grok 恢复旧会话后无输出的真实故障）。
bindings["bindings"][0]["mode"] = "acp"
bindings["bindings"][0]["command"] = sys.executable + " " + os.path.join(AGENTS, "mock_agent.py") + " --acp"
bindings["bindings"][0]["session_id"] = "stale-session-that-will-fail"
ab.save_bindings(bindings)
os.environ["MOCK_BROKEN_LOAD"] = "1"
ok, reply, meta = runtime.invoke("u-test", "recover me", reuse=False)
os.environ.pop("MOCK_BROKEN_LOAD", None)
print("STALE-SESSION invoke ok=", ok, "reply=", repr(reply[:80]))
print("   session_id after recovery=", repr(ab.get_binding("u-test", "mock").get("session_id", "")))
assert ok and "recover me" in reply, "坏会话未自愈：prompt 失败后应清掉旧 sessionId 重试"
assert ab.get_binding("u-test", "mock").get("session_id") != "stale-session-that-will-fail", \
    "坏 sessionId 未被清除"

runtime.stop_all()
td.cleanup()
print("ALL_RUNTIME_TESTS_PASSED")
