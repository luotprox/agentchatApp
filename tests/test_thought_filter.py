#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 ACP session/update 只收集正式回复、过滤思考片段（thought 外泄回归）。

背景：hermes 等真实 agent 会发 agent_thought_chunk（思维链），
旧 _extract_acp_text 无视 sessionUpdate 字段，把思考也当回复发给用户。
mock agent 只发 agent_message_chunk，故此坑此前测试未覆盖。
"""
import os
import sys
import tempfile

# 关键：必须在 import agent_runtime / agent_bindings 之前隔离配置目录。
# agent_bindings 在模块导入时就固定了 BINDINGS_FILE；过去本测试先 import rt、
# 后改 HOME，导致 save_bindings() 写进真实 ~/.config/agentchat/bindings.json，
# 把用户已绑定的 opencode/grok/hermes 全部覆盖掉（已发生过一次）。
_TMP_HOME = tempfile.mkdtemp(prefix="agentchat-thought-")
os.environ["HOME"] = _TMP_HOME
os.environ["AGENTCHAT_HOME"] = os.path.join(_TMP_HOME, ".config", "agentchat")
os.makedirs(os.environ["AGENTCHAT_HOME"], exist_ok=True)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


import agent_runtime as rt


def upd(kind, text, wrap="content"):
    """构造一条 session/update 的 params。"""
    if wrap == "content":
        content = {"type": "text", "text": text}
        return {"update": {"sessionUpdate": kind, "content": content}}
    return {"update": {"sessionUpdate": kind, "text": text}}


# --- 正式回复：必须收集 ---
check("agent_message_chunk(content.text) 收集",
      rt._extract_acp_text(upd("agent_message_chunk", "正式回复")) == "正式回复")
check("agent_message_chunk 顶层 text 收集",
      rt._extract_acp_text(upd("agent_message", "别名回复", wrap="text")) == "别名回复")

# --- 思考片段：必须丢弃（本次修复核心）---
for kind in ("agent_thought_chunk", "agent_reasoning_chunk", "agent_thinking_chunk"):
    check(f"{kind} 丢弃",
          rt._extract_acp_text(upd(kind, "这是思考过程，不能外泄")) == "")

# --- 其他非回复类型：丢弃 ---
for kind in ("tool_call", "tool_call_update", "plan", "available_commands_update"):
    # 即便带了 text 字段，也不该被当成回复
    check(f"{kind} 丢弃",
          rt._extract_acp_text(upd(kind, "工具/计划文本", wrap="text")) == "")

# --- 兼容老 agent / mock：不带 sessionUpdate 字段仍按原逻辑提取 ---
check("无 sessionUpdate 字段(content.text) 兼容",
      rt._extract_acp_text({"update": {"content": {"text": "老agent回复"}}}) == "老agent回复")
check("无 sessionUpdate 字段(顶层text) 兼容",
      rt._extract_acp_text({"update": {"text": "老agent回复2"}}) == "老agent回复2")
check("无 update 字段返回空", rt._extract_acp_text({}) == "")
check("update 非dict返回空", rt._extract_acp_text({"update": "bad"}) == "")

# --- 端到端混合流：mock ACP 同时发 thought + message，回复只应含消息 ---
home = _TMP_HOME
import agent_bindings as ab

# 造一个会发 thought chunk 的 mock agent
mock_path = os.path.join(_TMP_HOME, "thought_agent.py")
with open(mock_path, "w", encoding="utf-8") as f:
    f.write(r'''import sys, json
for line in sys.stdin:
    line=line.strip()
    if not line: continue
    m=json.loads(line)
    method=m.get("method"); rid=m.get("id")
    def send(o): sys.stdout.write(json.dumps(o,ensure_ascii=False)+"\n"); sys.stdout.flush()
    if method=="initialize":
        send({"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":"1","capabilities":{}}})
    elif method=="session/new":
        send({"jsonrpc":"2.0","id":rid,"result":{"sessionId":"s-thought"}})
    elif method=="session/load":
        send({"jsonrpc":"2.0","id":rid,"result":{"sessionId":"s-thought"}})
    elif method=="session/prompt":
        sid=m.get("params",{}).get("sessionId","")
        # 先发一大段思考
        send({"jsonrpc":"2.0","method":"session/update","params":{
            "sessionId":sid,"update":{"sessionUpdate":"agent_thought_chunk",
            "content":{"type":"text","text":"思考：我该如实说明后端未运行……"}}}})
        # 再发正式回复
        send({"jsonrpc":"2.0","method":"session/update","params":{
            "sessionId":sid,"update":{"sessionUpdate":"agent_message_chunk",
            "content":{"type":"text","text":"这是给用户的正式回复"}}}})
        send({"jsonrpc":"2.0","id":rid,"result":{"stopReason":"end_turn"}})
''')

bindings = {"version": 1, "bindings": [{
    "account_id": "u-thought", "agent_type": "mock", "credential_ref": "",
    "session_id": "", "workdir": "", "mode": "acp",
    "command": sys.executable + " " + mock_path,
    "created_at": "2026-12-13 00:00:00",
}]}
ab.save_bindings(bindings)
runtime = rt.AgentRuntime(timeout=15)
ok, reply, meta = runtime.invoke("u-thought", "hi", reuse=False)
check("端到端 ok", ok is True)
check("端到端含正式回复", "这是给用户的正式回复" in reply)
check("端到端不含思考片段", "后端未运行" not in reply and "思考：" not in reply)
runtime.stop_all()
import shutil
shutil.rmtree(_TMP_HOME, ignore_errors=True)

passed = sum(1 for _, c in results if c)
failed = len(results) - passed
print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(0 if failed == 0 else 1)
