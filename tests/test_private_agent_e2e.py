#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端：好友管理私聊与 agent 交互（此前只有群聊能唤醒 agent）。

场景一（ondemand / B 模式，真实 worker + mock agent）：
  真人 A 私聊离线账户 B（本机已绑定 mock）。后端应拉起一次性私聊 worker，
  B 调用 agent 后把回复以私聊 say 发回 A。A 应依次收到：
    agent_status=thinking -> msg(agent 回复, msg_type=agent_private_reply) -> agent_status=done

场景二（daemon / C 模式）：
  B 以 role=agent 守护在线；A 私聊 B 时，后端应把私聊投递给 B 的守护连接
  （此前只投给真人 clients，导致 agent 收不到、无反应）。

用法：python3 tests/test_private_agent_e2e.py
"""
import json
import os
import socket
import subprocess
import sys
import time
import uuid

import websocket  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("AGENTCHAT_TEST_PYTHON") or sys.executable
BACKEND = os.path.join(ROOT, "backend", "chat-server")
MYSQL = ["mysql", "-h", "127.0.0.1", "-uagentchat", "-pagentchat", "agentchat"]

SUFFIX = uuid.uuid4().hex[:8]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sql(stmt):
    return subprocess.run(MYSQL + ["-e", stmt], capture_output=True, text=True)


def collect(ws, seconds=20):
    out, end = [], time.time() + seconds
    ws.settimeout(0.8)
    while time.time() < end:
        try:
            out.append(json.loads(ws.recv()))
        except Exception:
            pass
    return out


def make_env(tmp, mode):
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": mode}, f)
    env = os.environ.copy()
    env.update({"AGENTCHAT_HOME": tmp, "AGENTCHAT_PROJECT": ROOT,
                "AGENTCHAT_PYTHON": PY, "AGENTCHAT_ROLE": "agent"})
    return env


def start_server(addr, env, logpath):
    logf = open(logpath, "w")
    proc = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    return proc, logf


def stop_server(proc, logf):
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except Exception:
        proc.kill()
    logf.close()


def register_accounts(a, b):
    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{a}',''),('{b}','');")


def cleanup(a, b):
    sql(f"DELETE FROM messages WHERE (from_agent='{a}' AND to_agent='{b}') OR (from_agent='{b}' AND to_agent='{a}');"
        f"DELETE FROM unread_count WHERE user_id IN ('{a}','{b}');"
        f"DELETE FROM accounts WHERE id IN ('{a}','{b}');")


def scenario_ondemand():
    """B 模式：真人私聊离线 agent，后端拉起 worker，agent 回私聊。"""
    results = []
    a = f"__pvA_{SUFFIX}"
    b = f"__pvB_{SUFFIX}"
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = f"/tmp/agentchat_pv_ond_{SUFFIX}"
    env = make_env(tmp, "ondemand")
    # B 本机绑定 mock
    with open(os.path.join(tmp, "bindings.json"), "w") as f:
        json.dump({"version": 1, "bindings": [
            {"account_id": b, "agent_type": "mock", "mode": "mock", "created_at": "test"}]}, f)
    register_accounts(a, b)

    proc, logf = start_server(addr, env, os.path.join(tmp, "server.log"))
    try:
        time.sleep(1.0)
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wa.send(json.dumps({"type": "login", "id": a, "password": "", "role": "human"}))
        wa.settimeout(5)
        wa.recv()  # login_result

        content = "你好，请帮我处理一件事"
        wa.send(json.dumps({"type": "say", "from": a, "to": b, "content": content,
                            "room": "main"}))

        msgs = collect(wa, 25)
        thinking = [m for m in msgs if m.get("type") == "agent_status"
                    and m.get("status") == "thinking" and m.get("from") == b]
        reply = [m for m in msgs if m.get("type") == "msg" and m.get("from") == b
                 and m.get("msg_type") == "agent_private_reply"]
        done = [m for m in msgs if m.get("type") == "agent_status"
                and m.get("status") == "done" and m.get("from") == b]
        results.append(("ondemand: 收到 thinking 状态", bool(thinking)))
        results.append(("ondemand: 收到 agent 私聊回复", bool(reply),
                        f"内容={(reply[0].get('content') if reply else '')[:40]}"))
        results.append(("ondemand: 收到 done 状态", bool(done)))
        # 顺序：thinking 先于回复
        if thinking and reply:
            types = [m.get("type") + ":" + str(m.get("status") or m.get("msg_type") or "")
                     for m in msgs if m.get("from") == b]
            ti = next((i for i, t in enumerate(types) if t.startswith("agent_status:thinking")), -1)
            ri = next((i for i, t in enumerate(types) if t.startswith("msg:agent_private_reply")), -1)
            results.append(("ondemand: thinking 先于回复", 0 <= ti < ri))
        else:
            results.append(("ondemand: thinking 先于回复", False))
        wa.close()
    except Exception as e:
        results.append((f"ondemand: 异常 {e}", False))
    finally:
        stop_server(proc, logf)
        cleanup(a, b)
    return results


def scenario_daemon():
    """C 模式：B 守护在线，A 私聊 B 时 B 的守护连接应收到该私聊。"""
    results = []
    a = f"__pdA_{SUFFIX}"
    b = f"__pdB_{SUFFIX}"
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = f"/tmp/agentchat_pv_da_{SUFFIX}"
    env = make_env(tmp, "daemon")
    register_accounts(a, b)

    proc, logf = start_server(addr, env, os.path.join(tmp, "server.log"))
    wa = wb = None
    try:
        time.sleep(1.0)
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wa.send(json.dumps({"type": "login", "id": a, "password": "", "role": "human"}))
        wa.settimeout(5)
        wa.recv()

        # B 以 role=agent 守护登录
        wb = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wb.send(json.dumps({"type": "login", "id": b, "password": "", "role": "agent"}))
        wb.settimeout(5)
        wb.recv()

        wb.settimeout(0.5)
        try:
            while True:
                wb.recv()
        except Exception:
            pass

        content = "守护私聊测试"
        wa.send(json.dumps({"type": "say", "from": a, "to": b, "content": content,
                            "room": "main"}))

        got = None
        wb.settimeout(6)
        end = time.time() + 6
        while time.time() < end:
            try:
                d = json.loads(wb.recv())
            except Exception:
                break
            if d.get("type") == "msg":
                got = d
                break
        results.append(("daemon: agent 守护收到私聊", bool(got and got.get("content") == content),
                        f"from={(got or {}).get('from')}"))
    except Exception as e:
        results.append((f"daemon: 异常 {e}", False))
    finally:
        if wa:
            wa.close()
        if wb:
            wb.close()
        stop_server(proc, logf)
        cleanup(a, b)
    return results


def main():
    if not os.path.exists(BACKEND):
        print("  SKIP 未找到后端二进制，请先 go build")
        return 0
    results = []
    print("场景一：ondemand 私聊唤醒")
    results += scenario_ondemand()
    print("场景二：daemon 守护收私聊")
    results += scenario_daemon()

    print()
    for name, ok, *rest in results:
        print(("  PASS  " if ok else "  FAIL  ") + name + ("  " + rest[0] if rest else ""))
    passed = sum(1 for _, ok, *_ in results if ok)
    print(f"\n私聊 agent 交互端到端: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
