#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端：长对话看门狗三条规则（真实后端 + WebSocket）。

- 规则3：agent 发无@消息、无人 thinking -> 短延迟后该 agent 连接收到「续接提醒」合成消息（带 role=agent 语义、mentions 指向自己、chain:N）。
- thinking 取消：agent 无@后若有 agent 上报 thinking -> 不触发续接。
- 规则1：人类消息停止上一轮 -> 不触发续接。
用 AGENTCHAT_WATCHDOG_DELAY_MS 缩短等待，避免测试变慢。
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

SUFFIX = uuid.uuid4().hex[:8]
AG = f"__wdA_{SUFFIX}"     # agent 账户
HU = f"__wdH_{SUFFIX}"     # 人类账户
GROUP = f"__wdg_{SUFFIX}"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def sql(stmt):
    return subprocess.run(MYSQL + ["-e", stmt], capture_output=True, text=True)


def recv_until(ws, pred, timeout=3):
    ws.settimeout(0.3)
    end = time.time() + timeout
    while time.time() < end:
        try:
            data = json.loads(ws.recv())
        except Exception:
            continue
        if pred(data):
            return data
    return None


def drain(ws, seconds=0.2):
    ws.settimeout(0.1)
    end = time.time() + seconds
    while time.time() < end:
        try:
            ws.recv()
        except Exception:
            pass


def cleanup():
    sql(f"DELETE FROM group_messages WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM unread_count WHERE user_id IN ('{AG}','{HU}') OR from_id IN ('{AG}','{HU}');")
    sql(f"DELETE FROM group_members WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM groups WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM accounts WHERE id IN ('{AG}','{HU}');")


def login(ws, uid, role):
    ws.send(json.dumps({"type": "login", "id": uid, "password": "", "role": role}))
    recv_until(ws, lambda d: d.get("type") == "login_result", 8)


def main():
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = f"/tmp/agentchat_wd_home_{SUFFIX}"
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": "daemon"}, f)
    env = os.environ.copy()
    env.update({
        "AGENTCHAT_HOME": tmp, "AGENTCHAT_PROJECT": ROOT, "AGENTCHAT_PYTHON": PY,
        "AGENTCHAT_WATCHDOG": "1", "AGENTCHAT_WATCHDOG_DELAY_MS": "1500",
    })

    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{AG}',''),('{HU}','');")
    sql(f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{GROUP}','wdtest','{HU}');")
    sql(f"INSERT INTO group_members(group_id,user_id,role) VALUES('{GROUP}','{HU}','owner'),('{GROUP}','{AG}','member');")

    results = []
    logf = open(os.path.join(tmp, "server.log"), "w")
    proc = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    try:
        time.sleep(1.0)
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)  # agent
        wh = websocket.create_connection(f"ws://{addr}/ws", timeout=10)  # human
        login(wa, AG, "agent")
        login(wh, HU, "human")

        def agent_msg(content, mentions=None, chain_limit=6, chain_path=""):
            wa.send(json.dumps({"type": "group_msg", "from": AG, "to": GROUP, "group_id": GROUP,
                                "room": GROUP, "content": content, "role": "agent",
                                "mentions": mentions or [], "chain_limit": chain_limit,
                                "chain_path": chain_path}, ensure_ascii=False))

        def is_nudge(d):
            return (d.get("type") == "group_msg"
                    and "续接提醒" in d.get("content", "")
                    and AG in d.get("mentions", []))

        # --- 场景1：agent 无@ + 无人思考 -> 收到续接提醒 ---
        drain(wa, 0.2)
        agent_msg("我已经做了第一部分", chain_path=AG)
        nudge = recv_until(wa, is_nudge, 4)
        results.append(("agent无@触发续接提醒", nudge is not None))
        if nudge:
            results.append(("续接提醒mentions自己", AG in nudge.get("mentions", [])))
            results.append(("续接提醒带chain:N", str(nudge.get("msg_type", "")).startswith("chain:")))

        # --- 场景2：thinking 取消续接 ---
        drain(wa, 0.3)
        agent_msg("这次也不会@", chain_path=AG)
        wa.send(json.dumps({"type": "agent_status", "from": HU, "group_id": GROUP,
                            "status": "thinking", "content": "处理中"}, ensure_ascii=False))
        nudge2 = recv_until(wa, is_nudge, 2)
        results.append(("thinking取消续接", nudge2 is None))

        # --- 场景3：人类消息停止上一轮 ---
        # 清掉 thinking 以便如果看门狗没被人类消息取消就会触发
        wa.send(json.dumps({"type": "agent_status", "from": HU, "group_id": GROUP,
                            "status": "done", "content": ""}, ensure_ascii=False))
        time.sleep(0.2)
        drain(wa, 0.2)
        agent_msg("agent最后一句", chain_path=AG)
        time.sleep(0.25)  # 确保 agent 消息先被服务端处理（两条不同连接无先后保证），排定定时器
        # 紧接着人类发言，应停止上一轮
        wh.send(json.dumps({"type": "group_msg", "from": HU, "to": GROUP, "group_id": GROUP,
                            "room": GROUP, "content": "停一下", "mentions": []}, ensure_ascii=False))
        time.sleep(0.2)
        drain(wa, 0.2)
        nudge3 = recv_until(wa, is_nudge, 2)
        results.append(("人类消息停止上一轮", nudge3 is None))

        wa.close(); wh.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        logf.close()
        cleanup()
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for r in results if r[1])
    for r in results:
        print(("  ✓ " if r[1] else "  ✗ ") + r[0])
    print(f"\n长对话看门狗端到端: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
