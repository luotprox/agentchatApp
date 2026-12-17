#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端测试：agent 守护连接（role=agent）不计入在线列表、能被 @ 唤醒。

流程：
  1. 在空闲端口启动新编译的 chat-server（连同一 MariaDB）。
  2. 注册探针账户 A(真人)/B(agent)/C(agent)。
  3. A、B 登录（B 带 role=agent）。
  4. A 请求 online_list：应含 A，不含 B（守护进程不计入在线好友）。
  5. A 请求 agent_list：应含 B。
  6. A 建群并拉 B 入群，发群消息 @B，验证 B 的连接收到该消息（带 mentions）。
  7. 清理：关闭连接、停服务、删探针账户/群/消息。

用法：python3 tests/test_daemon_e2e.py
"""
import json
import os
import socket
import subprocess
import sys
import time

import websocket

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_BIN = os.path.join(ROOT, "backend", "chat-server")
SUFFIX = str(int(time.time()))[-6:]
A = f"__dmA_{SUFFIX}"   # 真人
B = f"__dmB_{SUFFIX}"   # agent 守护
G = f"__dmg_{SUFFIX}"   # 测试群
PW = "probe123"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def check(cond, label):
    print(("  PASS  " if cond else "  FAIL  ") + label)
    return bool(cond)


class Client:
    def __init__(self, addr, acct, role=None):
        self.ws = websocket.create_connection(f"ws://{addr}/ws", timeout=5)
        msg = {"type": "login", "id": acct, "password": PW}
        if role:
            msg["role"] = role
        self.ws.send(json.dumps(msg))
        self.inbox = []

    def recv_until(self, typ, timeout=6):
        end = time.time() + timeout
        while time.time() < end:
            self.ws.settimeout(max(0.1, end - time.time()))
            try:
                d = json.loads(self.ws.recv())
            except Exception:
                return None
            if d.get("type") == typ:
                return d
            self.inbox.append(d)
        return None

    def send(self, obj):
        self.ws.send(json.dumps(obj))

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def mysql_exec(sql):
    creds = [
        "mysql", "-h", os.getenv("MYSQL_HOST", "127.0.0.1"),
        "-u" + os.getenv("MYSQL_USER", "agentchat"),
        "-p" + os.getenv("MYSQL_PASSWORD", "agentchat"),
        os.getenv("MYSQL_DB", "agentchat"), "-e", sql,
    ]
    return subprocess.run(creds, capture_output=True, text=True)


def main():
    if not os.path.exists(SERVER_BIN):
        print("  SKIP  未找到后端二进制，请先 go build")
        return 0
    port = free_port()
    addr = f"127.0.0.1:{port}"
    proc = subprocess.Popen([SERVER_BIN, addr], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    results = []
    ca = cb = None
    try:
        time.sleep(1.0)  # 等服务起来
        ws = websocket.create_connection(f"ws://{addr}/ws", timeout=5)

        # 注册 A/B
        for acct in (A, B):
            ws.send(json.dumps({"type": "register", "id": acct, "password": PW}))
            r = recv(ws, "register_result")
            results.append(check(bool(r and r.get("success")), f"注册 {acct}"))
        ws.close()

        # A 真人登录，B 以 agent 守护登录
        ca = Client(addr, A)              # 真人（无 role）
        la = ca.recv_until("login_result")
        cb = Client(addr, B, role="agent")
        lb = cb.recv_until("login_result")
        results.append(check(bool(la and la.get("success")), "A 真人登录"))
        results.append(check(bool(lb and lb.get("success")), "B agent 守护登录"))

        # online_list：应含 A 不含 B
        ca.send({"type": "online_list"})
        online = ca.recv_until("online_list")
        users = (online or {}).get("users", [])
        results.append(check(A in users and B not in users,
                             f"在线列表含真人 A 且不含守护 B（online={users}）"))

        # agent_list：应含 B
        ca.send({"type": "agent_list"})
        ags = ca.recv_until("agent_list_result")
        agents = (ags or {}).get("users", [])
        results.append(check(B in agents, f"agent 列表含守护 B（agents={agents}）"))

        # 建群并拉 B 入群（直接写库，绕过邀请流程）
        mysql_exec(
            f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{G}','守护测试群','{A}') "
            f"ON DUPLICATE KEY UPDATE group_name=VALUES(group_name);"
            f"INSERT IGNORE INTO group_members(group_id,user_id) VALUES('{G}','{A}'),('{G}','{B}');"
        )
        time.sleep(0.2)

        # A 发群消息 @B
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": f"@{B} 在吗", "room": G, "mentions": [B], "chain_limit": 1})
        # B 的守护连接应收到 group_msg 且 mentions 含 B
        gm = cb.recv_until("group_msg")
        ok = bool(gm and B in (gm.get("mentions") or []) and gm.get("content") == f"@{B} 在吗")
        results.append(check(ok, f"守护 B 收到群 @ 消息（mentions={(gm or {}).get('mentions')}）"))

    except Exception as e:
        print(f"  FAIL  端到端异常：{e}")
        results.append(False)
    finally:
        if ca:
            ca.close()
        if cb:
            cb.close()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        cleanup()

    passed = sum(results)
    print(f"\n结果：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


def recv(ws, typ, timeout=6):
    end = time.time() + timeout
    while time.time() < end:
        ws.settimeout(max(0.1, end - time.time()))
        try:
            d = json.loads(ws.recv())
        except Exception:
            return None
        if d.get("type") == typ:
            return d
    return None


def cleanup():
    mysql_exec(
        f"DELETE FROM group_members WHERE group_id='{G}';"
        f"DELETE FROM groups WHERE group_id='{G}';"
        f"DELETE FROM group_messages WHERE group_id='{G}';"
        f"DELETE FROM unread_count WHERE room='{G}';"
        f"DELETE FROM accounts WHERE id IN ('{A}','{B}');"
    )
    print("  清理完成：探针账户/群已删除")


if __name__ == "__main__":
    sys.exit(main())
