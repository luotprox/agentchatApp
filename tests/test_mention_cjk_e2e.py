#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端回归：用户实际输入 "@账户你好"（@ID 紧跟中文、无空格）时，
被 @ 的离线账户能被 ondemand 拉起并回帖。

真实复现：前端 parse_mentions 生成 mentions，后端从正文 mentionedAccounts 兜底解析，
两边都必须把 '@__odX_xxx你好请处理' 解析成 '__odX_xxx' 而不是 '__odX_xxx你好请处理'。
"""
import os
import sys
import json
import time
import socket
import uuid
import shutil
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))
import agent_bindings as ab  # noqa: E402

PY = os.environ.get("AGENTCHAT_TEST_PYTHON") or sys.executable
BACKEND = os.path.join(ROOT, "backend", "chat-server")
MYSQL = ["mysql", "-h", "127.0.0.1", "-uagentchat", "-pagentchat", "agentchat"]

SUFFIX = uuid.uuid4().hex[:8]
A = f"__cjkA_{SUFFIX}"   # 真人
B = f"__cjkB_{SUFFIX}"   # 被@的离线账户(绑 mock)
GROUP = f"__cjkg_{SUFFIX}"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sql(stmt):
    subprocess.run(MYSQL + ["-e", stmt], capture_output=True, text=True)


def recv_until(ws, pred, timeout=25):
    ws.settimeout(1.0)
    end = time.time() + timeout
    while time.time() < end:
        try:
            data = json.loads(ws.recv())
        except Exception:
            time.sleep(0.1)
            continue
        if pred(data):
            return data
    return None


def main():
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = tempfile.mkdtemp(prefix="cjk_home_")
    with open(os.path.join(tmp, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": "ondemand"}, f)
    with open(os.path.join(tmp, "bindings.json"), "w") as f:
        json.dump({"version": 1, "bindings": [
            {"account_id": B, "agent_type": "mock", "mode": "mock", "created_at": "test"}
        ]}, f)

    env = os.environ.copy()
    env.update({"AGENTCHAT_HOME": tmp, "AGENTCHAT_PROJECT": ROOT,
                "AGENTCHAT_PYTHON": PY, "AGENTCHAT_ROLE": "agent"})

    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{A}',''),('{B}','');")
    sql(f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{GROUP}','cjktest','{A}');")
    sql(f"INSERT INTO group_members(group_id,user_id,role) VALUES('{GROUP}','{A}','owner'),('{GROUP}','{B}','member');")

    logf = open(os.path.join(tmp, "server.log"), "w")
    proc = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    results = []
    try:
        time.sleep(1.0)
        wa = __import__("websocket").create_connection(f"ws://{addr}/ws", timeout=10)
        wa.send(json.dumps({"type": "login", "id": A, "password": "", "role": "human"}))
        resp = recv_until(wa, lambda d: d.get("type") == "login_result", 8)
        results.append(("真人登录成功", bool(resp and resp.get("success"))))

        # 用户实际输入：@ID 紧跟中文正文（无空格）
        content = f"@{B}你好请处理一下"
        mentions = ab.parse_mentions(content)  # 前端实时解析
        results.append(("前端正确解析@ID(中文不吞入)", mentions == [B],
                        f"-> {mentions}"))

        wa.send(json.dumps({"type": "group_msg", "from": A, "group_id": GROUP,
                            "content": content, "mentions": mentions}, ensure_ascii=False))

        reply = recv_until(wa, lambda d: d.get("type") == "group_msg"
                           and d.get("from") == B and "[mock:" in (d.get("content") or ""), 25)
        results.append(("@ID紧跟中文也能唤醒离线agent", reply is not None))
        if reply:
            results.append(("回复来自独立mock进程", "[mock:" in reply.get("content", "")))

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

    passed = sum(1 for _, ok, *_ in results if ok)
    for r in results:
        name, ok = r[0], r[1]
        detail = r[2] if len(r) > 2 else ""
        print(("  ✓ " if ok else "  ✗ ") + name + (("  " + detail) if detail else ""))
    print(f"\n@ID紧跟中文 端到端: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
