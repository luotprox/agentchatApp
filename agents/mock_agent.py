#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mock Agent —— 一个真实的独立进程，用来在没有安装任何 agent 的机器上
端到端验证「账户ID -> 绑定 -> 实际拉起 agent 进程 -> 拿到回复」整条链路。

支持两种被驱动方式：
  1) ACP 模式：stdio JSON-RPC（initialize / session/new / session/prompt），
     模拟真实 ACP agent 的握手、会话与流式通知，返回文本回复。
  2) CLI 模式：从 stdin 读入 prompt，处理后打印到 stdout，退出码 0。

用法：
  python3 mock_agent.py --acp        # ACP 子进程模式
  python3 mock_agent.py              # CLI 模式，stdin 读 prompt

回复内容带有 [mock:<pid>] 标记和收到的 prompt，便于测试脚本确认
「确实是这个独立进程被拉起并执行了」，而不是主进程里伪造的字符串。
"""

import sys
import os
import json

PID = os.getpid()
# 测试钩子 MOCK_BROKEN_LOAD=1 时，记录哪些 sessionId 是从 session/load 恢复的
# （这类会话的 prompt 会确定性失败，用于验证驱动层的坏会话自愈逻辑）。
_broken_sessions = set()


def make_reply(prompt, session_id=""):
    text = (prompt or "").strip()
    sid = f" session={session_id}" if session_id else ""
    # 测试钩子：prompt 里含 [MOCK_NEXT:u1,u2] 时，模拟 agent「自己决定下一个@谁」，
    # 在回复里输出对应的 @提及，供链式调度端到端验证（真实 agent 由 LLM 自行决定）。
    import re as _re
    m = _re.search(r'\[MOCK_NEXT:([^\]]+)\]', text)
    chain = ""
    if m:
        targets = [t.strip() for t in m.group(1).split(',') if t.strip()]
        if targets:
            chain = " 下一步 @" + " @".join(targets)
    return f"[mock:{PID}{sid}] 已处理你的请求：{text}{chain}"


def run_cli():
    prompt = sys.stdin.read()
    sys.stdout.write(make_reply(prompt) + "\n")
    sys.stdout.flush()


def run_acp():
    """极简 ACP server：逐行读 JSON-RPC 请求，逐行写响应/通知。"""
    session_counter = 0

    def send(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = req.get("method", "")
        rid = req.get("id")
        params = req.get("params", {}) or {}

        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": 1,
                "capabilities": {},
                "agentInfo": {"name": "mock-agent", "version": "1.0"},
            }})
        elif method == "session/new":
            session_counter += 1
            sid = f"mock-session-{session_counter}-{PID}"
            send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
        elif method == "session/load":
            sid = params.get("sessionId") or f"mock-session-loaded-{PID}"
            # 测试用：标记"从 load 恢复的坏会话"。可复现真实场景——
            # 旧 sessionId 恢复后 prompt 失败，必须清掉旧 id 改走 session/new。
            if os.environ.get("MOCK_BROKEN_LOAD") == "1":
                _broken_sessions.add(sid)
            send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
        elif method == "session/prompt":
            sid = params.get("sessionId", "")
            if os.environ.get("MOCK_BROKEN_LOAD") == "1" and sid in _broken_sessions:
                send({"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32000, "message": "stale session"}})
                continue
            prompt_parts = params.get("prompt", [])
            text = ""
            for part in prompt_parts:
                if isinstance(part, dict) and part.get("type") == "text":
                    text += part.get("text", "")
            reply = make_reply(text, sid)
            # 模拟 ACP 流式文本通知
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "text", "text": reply}},
            }})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        elif method == "session/cancel":
            if rid is not None:
                send({"jsonrpc": "2.0", "id": rid, "result": {}})
        else:
            if rid is not None:
                send({"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32601, "message": f"unknown method: {method}"}})


if __name__ == "__main__":
    if "--acp" in sys.argv:
        run_acp()
    else:
        run_cli()
