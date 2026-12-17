#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端：真实 ondemand worker 发出的状态序列 thinking -> done，且伴随 agent 回复。

真人 A 群里 @离线账户 B（绑 mock）。A 应依次收到：
  agent_status=thinking -> group_msg(回复) -> agent_status=done
证明"正在思考"来自真实 agent 调用链路，不是伪造。
"""
import os
import sys
import json
import time
import socket
import uuid
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("AGENTCHAT_TEST_PYTHON") or sys.executable
BACKEND = os.path.join(ROOT, "backend", "chat-server")
MYSQL = ["mysql", "-h", "127.0.0.1", "-uagentchat", "-pagentchat", "agentchat"]
import websocket  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "agents"))
import agent_bindings as ab  # noqa: E402

SUFFIX = uuid.uuid4().hex[:8]
A = f"__swA_{SUFFIX}"; B = f"__swB_{SUFFIX}"; GROUP = f"__swg_{SUFFIX}"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def sql(stmt):
    subprocess.run(MYSQL + ["-e", stmt], capture_output=True, text=True)


def collect(ws, seconds=20):
    """收集一段时间内的所有消息。"""
    ws.settimeout(0.8)
    out, end = [], time.time() + seconds
    while time.time() < end:
        try:
            out.append(json.loads(ws.recv()))
        except Exception:
            pass
    return out


def main():
    port = free_port(); addr = f"127.0.0.1:{port}"
    tmp = f"/tmp/agentchat_sw_{SUFFIX}"; os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": "ondemand"}, f)
    with open(os.path.join(tmp, "bindings.json"), "w") as f:
        json.dump({"version": 1, "bindings": [
            {"account_id": B, "agent_type": "mock", "mode": "mock", "created_at": "test"}]}, f)
    env = os.environ.copy()
    env.update({"AGENTCHAT_HOME": tmp, "AGENTCHAT_PROJECT": ROOT,
                "AGENTCHAT_PYTHON": PY, "AGENTCHAT_ROLE": "agent"})

    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{A}',''),('{B}','');")
    sql(f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{GROUP}','swtest','{A}');")
    sql(f"INSERT INTO group_members(group_id,user_id,role) VALUES('{GROUP}','{A}','owner'),('{GROUP}','{B}','member');")

    logf = open(os.path.join(tmp, "server.log"), "w")
    proc = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    results = []
    try:
        time.sleep(1.0)
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wa.send(json.dumps({"type": "login", "id": A, "password": "", "role": "human"}))
        wa.settimeout(5)
        bac = [json.loads(wa.recv()) for _ in range(1)]
        # 发 @B 紧跟中文
        content = f"@{B}你好请处理"
        mentions = ab.parse_mentions(content)
        wa.send(json.dumps({"type": "group_msg", "from": A, "group_id": GROUP,
                            "content": content, "mentions": mentions}, ensure_ascii=False))

        msgs = collect(wa, 20)
        st_thinking = [m for m in msgs if m.get("type") == "agent_status"
                       and m.get("status") == "thinking" and m.get("from") == B]
        st_done = [m for m in msgs if m.get("type") == "agent_status"
                   and m.get("status") == "done" and m.get("from") == B]
        reply = [m for m in msgs if m.get("type") == "group_msg"
                 and m.get("from") == B and "[mock:" in (m.get("content") or "")]
        results.append(("收到 thinking 状态", bool(st_thinking)))
        results.append(("收到真实 agent 回复", bool(reply)))
        results.append(("收到 done 状态", bool(st_done)))
        if st_done:
            results.append(("done 带用时信息", bool(st_done[-1].get("content"))))
        # 顺序：thinking 在回复之前（按消息到达序）
        seq_thinking = next((i for i, m in enumerate(msgs) if m.get("type") == "agent_status"
                             and m.get("status") == "thinking"), -1)
        seq_reply = next((i for i, m in enumerate(msgs) if m.get("type") == "group_msg"
                          and m.get("from") == B), -1)
        results.append(("thinking 先于回复", 0 <= seq_thinking < seq_reply,
                        f"{seq_thinking}<{seq_reply}"))
        wa.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        logf.close()
        sql(f"DELETE FROM group_members WHERE group_id='{GROUP}';")
        sql(f"DELETE FROM groups WHERE group_id='{GROUP}';")
        sql(f"DELETE FROM unread_count WHERE user_id IN ('{A}','{B}') OR from_id IN ('{A}','{B}');")
        sql(f"DELETE FROM group_messages WHERE group_id='{GROUP}';")
        sql(f"DELETE FROM accounts WHERE id IN ('{A}','{B}');")
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for r in results if r[1])
    for r in results:
        print(("  ✓ " if r[1] else "  ✗ ") + r[0] + (("  " + r[2]) if len(r) > 2 else ""))
    print(f"\n真实worker状态序列 端到端: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
