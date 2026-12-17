#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
B 模式（服务端按需拉起）端到端：
  起独立端口新后端(AGENTCHAT_HOME=临时目录, wake_mode=ondemand, bindings 里 mock 账户)，
  真人 A 登录后发群消息 @mock账户B（B 全程离线），验证后端 exec worker → worker 调
  mock agent(独立进程) → 回复带 [mock:PID] 标记发回群，A 收到该回复。
  测完清理探针账户/群/绑定。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import websocket

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("AGENTCHAT_TEST_PYTHON") or sys.executable
BACKEND = os.path.join(PROJ, "backend", "chat-server")

SUFFIX = uuid.uuid4().hex[:8]
A = f"__odA_{SUFFIX}"   # 真人
B = f"__odB_{SUFFIX}"   # 被@的离线账户(绑 mock)
GROUP = f"__odg_{SUFFIX}"

MYSQL = ["mysql", "-h", "127.0.0.1", "-uagentchat", "-pagentchat", "agentchat"]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sql(statement):
    subprocess.run(MYSQL + ["-e", statement], capture_output=True, text=True)


def recv_until(ws, pred, timeout=20):
    ws.settimeout(1.0)
    end = time.time() + timeout
    seen = []
    while time.time() < end:
        try:
            raw = ws.recv()
        except Exception:
            time.sleep(0.1)
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        seen.append(data)
        if pred(data):
            return data, seen
    return None, seen


def main():
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = tempfile.mkdtemp(prefix="od_home_")
    # 隔离的 AGENTCHAT_HOME：wake_mode=ondemand，bindings 里 B->mock
    with open(os.path.join(tmp, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": "ondemand"}, f)
    with open(os.path.join(tmp, "bindings.json"), "w") as f:
        json.dump({"version": 1, "bindings": [
            {"account_id": B, "agent_type": "mock", "mode": "mock", "created_at": "test"}
        ]}, f)

    env = os.environ.copy()
    env["AGENTCHAT_HOME"] = tmp
    env["AGENTCHAT_PROJECT"] = PROJ
    env["AGENTCHAT_PYTHON"] = PY
    env["AGENTCHAT_ROLE"] = "agent"

    # 建探针账户、群、成员
    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{A}',''),('{B}','');")
    sql(f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{GROUP}','odtest','{A}');")
    sql(f"INSERT INTO group_members(group_id,user_id,role) VALUES('{GROUP}','{A}','owner'),('{GROUP}','{B}','member');")

    logf = open(os.path.join(tmp, "server.log"), "w")
    proc = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    results = []
    try:
        time.sleep(1.0)
        # A 登录
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wa.send(json.dumps({"type": "login", "id": A, "password": "", "role": "human"}))
        resp, _ = recv_until(wa, lambda d: d.get("type") == "login_result", 8)
        ok_login = bool(resp and resp.get("success"))
        results.append(("真人A登录成功", ok_login))
        if not ok_login:
            return finish(results, proc, logf, tmp)

        # A 发群消息 @B（B 全程离线）
        wa.send(json.dumps({"type": "group_msg", "from": A, "group_id": GROUP,
                            "content": f"@{B} 你好，请处理", "mentions": [B]}, ensure_ascii=False))

        # 等 A 收到 B 的回复（来自 ondemand worker，带 [mock:PID]）
        reply, seen = recv_until(
            wa,
            lambda d: d.get("type") == "group_msg" and d.get("from") == B
            and "[mock:" in (d.get("content") or ""),
            timeout=25,
        )
        results.append(("离线B被服务端拉起并回帖", reply is not None))
        if reply:
            content = reply.get("content", "")
            results.append(("回复来自独立mock进程", "[mock:" in content))
            results.append(("回复带原群消息上下文", "你好，请处理" in content or "处理" in content))

        # 确认后端日志有 ondemand 拉起记录
        logf.flush()
        logtext = open(os.path.join(tmp, "server.log"), encoding="utf-8", errors="ignore").read()
        results.append(("后端记录了按需拉起", "[ondemand]" in logtext and "已拉起" in logtext))
        wa.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        logf.close()
        cleanup()

    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    for name, ok in results:
        print(("  ✓ " if ok else "  ✗ ") + name)
    print(f"\nB模式端到端: {passed}/{total} 通过")
    return 0 if passed == total else 1


def finish(results, proc, logf, tmp):
    for name, ok in results:
        print(("  ✓ " if ok else "  ✗ ") + name)
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    logf.close()
    cleanup()
    return 1


def cleanup():
    sql(f"DELETE FROM group_members WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM groups WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM unread_count WHERE user_id IN ('{A}','{B}') OR from_id IN ('{A}','{B}');")
    sql(f"DELETE FROM group_messages WHERE group_id='{GROUP}';")
    sql(f"DELETE FROM accounts WHERE id IN ('{A}','{B}');")


if __name__ == "__main__":
    sys.exit(main())
