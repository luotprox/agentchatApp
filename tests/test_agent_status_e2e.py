#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端：agent_status 广播正确、且纯运行时提示（不入库/不计未读）。

场景：真人 A、C 同群且都在线。C 发 agent_status=thinking/done/error，
A 应收到广播；同时校验 group_messages 未新增（状态不入库）、A 的未读未增加。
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
A = f"__stA_{SUFFIX}"
C = f"__stC_{SUFFIX}"
GROUP = f"__stg_{SUFFIX}"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def sql(stmt):
    return subprocess.run(MYSQL + ["-e", stmt], capture_output=True, text=True)


def scalar(stmt):
    out = [ln for ln in sql(stmt).stdout.strip().splitlines() if ln.strip()]
    return out[-1] if out else ""


def recv_until(ws, pred, timeout=10):
    ws.settimeout(0.8)
    end = time.time() + timeout
    while time.time() < end:
        try:
            data = json.loads(ws.recv())
        except Exception:
            continue
        if pred(data):
            return data
    return None


def cleanup():
    sql(f"DELETE FROM group_members WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM groups WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM unread_count WHERE user_id IN ('{A}','{C}') OR from_id IN ('{A}','{C}');")
    sql(f"DELETE FROM group_messages WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM accounts WHERE id IN ('{A}','{C}');")


def main():
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = f"/tmp/agentchat_status_home_{SUFFIX}"
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": "daemon"}, f)
    env = os.environ.copy()
    env.update({"AGENTCHAT_HOME": tmp, "AGENTCHAT_PROJECT": ROOT, "AGENTCHAT_PYTHON": PY})

    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{A}',''),('{C}','');")
    sql(f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{GROUP}','sttest','{A}');")
    sql(f"INSERT INTO group_members(group_id,user_id,role) VALUES('{GROUP}','{A}','owner'),('{GROUP}','{C}','member');")
    base_msgs = int(scalar(f"SELECT COUNT(*) FROM group_messages WHERE group_id='{GROUP}';") or 0)

    logf = open(os.path.join(tmp, "server.log"), "w")
    proc = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    results = []
    try:
        time.sleep(1.0)
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wc = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        for ws in (wa, wc):
            ws.send(json.dumps({"type": "login", "id": A if ws is wa else C, "password": "", "role": "human"}))
        recv_until(wa, lambda d: d.get("type") == "login_result", 8)
        recv_until(wc, lambda d: d.get("type") == "login_result", 8)

        # C 上报 thinking
        wc.send(json.dumps({"type": "agent_status", "from": C, "group_id": GROUP,
                            "status": "thinking", "content": "正在理解上下文"}, ensure_ascii=False))
        th = recv_until(wa, lambda d: d.get("type") == "agent_status"
                        and d.get("status") == "thinking" and d.get("from") == C, 8)
        results.append(("thinking 广播到在线真人", th is not None))
        if th:
            results.append(("thinking 带 group_id", th.get("group_id") == GROUP))

        # C 上报 done
        wc.send(json.dumps({"type": "agent_status", "from": C, "group_id": GROUP,
                            "status": "done", "content": "用时 3.2s"}, ensure_ascii=False))
        dn = recv_until(wa, lambda d: d.get("type") == "agent_status"
                        and d.get("status") == "done" and d.get("from") == C, 8)
        results.append(("done 广播到在线真人", dn is not None))

        # C 上报 error
        wc.send(json.dumps({"type": "agent_status", "from": C, "group_id": GROUP,
                            "status": "error", "content": "调用失败"}, ensure_ascii=False))
        er = recv_until(wa, lambda d: d.get("type") == "agent_status"
                        and d.get("status") == "error" and d.get("from") == C, 8)
        results.append(("error 广播到在线真人", er is not None))

        time.sleep(0.3)
        after_msgs = int(scalar(f"SELECT COUNT(*) FROM group_messages WHERE group_id='{GROUP}';") or 0)
        results.append(("状态消息不入库", after_msgs == base_msgs,
                        f"{base_msgs}->{after_msgs}"))
        # 状态不产生未读（A 作为群成员，from=C）
        unread = scalar(f"SELECT COALESCE(SUM(count),0) FROM unread_count WHERE user_id='{A}';")
        results.append(("状态消息不计未读", unread in ("0", ""),
                        f"unread={unread}"))

        wa.close(); wc.close()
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
        print(("  ✓ " if r[1] else "  ✗ ") + r[0] + (("  " + r[2]) if len(r) > 2 else ""))
    print(f"\nagent_status 广播端到端: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
