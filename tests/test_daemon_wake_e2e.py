#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""daemon 模式端到端测试：新消息唤醒全部 agent、@ 专一指派。

验证底层投递：群聊新消息会投递给所有在线的 role=agent 客户端，
这是 daemon 模式「新消息唤醒全部 agent」机制的前提。
同时验证 @ 只作为任务指派标记，不影响底层投递（所有在线 agent 守护
都会收到群消息，@ 仅决定哪个 agent 专一处理）。

流程：
  1. 在空闲端口启动新编译的 chat-server（连同一 MariaDB）。
  2. 注册 A(真人)、B(agent 守护)、C(agent 守护)。
  3. A 登录；B、C 以 role=agent 登录。
  4. A 建群并拉 B、C 入群。
  5. A 发群消息（不带 @）：验证 B、C 的守护连接都收到 group_msg。
  6. A 发群消息（@B）：验证 B、C 都收到，mentions 含 B。
  7. 清理：关闭连接、停服务、删探针账户/群/消息。

用法：python3 tests/test_daemon_wake_e2e.py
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
A = f"__dwA_{SUFFIX}"   # 真人
B = f"__dwB_{SUFFIX}"   # agent 守护 1
C = f"__dwC_{SUFFIX}"   # agent 守护 2
G = f"__dwg_{SUFFIX}"   # 测试群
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
    ca = cb = cc = None
    try:
        time.sleep(1.0)  # 等服务起来
        ws = websocket.create_connection(f"ws://{addr}/ws", timeout=5)

        # 注册 A/B/C
        for acct in (A, B, C):
            ws.send(json.dumps({"type": "register", "id": acct, "password": PW}))
            r = recv(ws, "register_result")
            results.append(check(bool(r and r.get("success")), f"注册 {acct}"))
        ws.close()

        # A 真人登录，B/C 以 agent 守护登录（daemon 模式常驻）
        ca = Client(addr, A)              # 真人（无 role）
        la = ca.recv_until("login_result")
        cb = Client(addr, B, role="agent")
        lb = cb.recv_until("login_result")
        cc = Client(addr, C, role="agent")
        lc = cc.recv_until("login_result")
        results.append(check(bool(la and la.get("success")), "A 真人登录"))
        results.append(check(bool(lb and lb.get("success")), "B agent 守护登录"))
        results.append(check(bool(lc and lc.get("success")), "C agent 守护登录"))

        # online_list：应含 A，不含 B/C（守护不计入在线好友）
        ca.send({"type": "online_list"})
        online = ca.recv_until("online_list")
        users = (online or {}).get("users", [])
        results.append(check(A in users and B not in users and C not in users,
                             f"在线列表含真人 A 且不含守护 B/C（online={users}）"))

        # agent_list：应含 B、C
        ca.send({"type": "agent_list"})
        ags = ca.recv_until("agent_list_result")
        agents = (ags or {}).get("users", [])
        results.append(check(B in agents and C in agents,
                             f"agent 列表含守护 B/C（agents={agents}）"))

        # 建群并拉 B、C 入群（直接写库，绕过邀请流程）
        mysql_exec(
            f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{G}','daemon唤醒测试群','{A}') "
            f"ON DUPLICATE KEY UPDATE group_name=VALUES(group_name);"
            f"INSERT IGNORE INTO group_members(group_id,user_id) VALUES('{G}','{A}'),('{G}','{B}'),('{G}','{C}');"
        )
        time.sleep(0.2)

        # ---- 场景1：群聊新消息（不带 @），应投递给 B、C 两个 agent 守护 ----
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": "大家都在吗？这是一条不带 @ 的群消息", "room": G,
                 "mentions": [], "chain_limit": 1})
        gm_b = cb.recv_until("group_msg")
        gm_c = cc.recv_until("group_msg")
        mentions_b = (gm_b or {}).get("mentions") or []
        mentions_c = (gm_c or {}).get("mentions") or []
        results.append(check(bool(gm_b and gm_b.get("content") == "大家都在吗？这是一条不带 @ 的群消息"),
                             f"B 守护收到不带 @ 的群消息（content={(gm_b or {}).get('content')}）"))
        results.append(check(bool(gm_c and gm_c.get("content") == "大家都在吗？这是一条不带 @ 的群消息"),
                             f"C 守护收到不带 @ 的群消息（content={(gm_c or {}).get('content')}）"))
        results.append(check(mentions_b == [],
                             f"不带 @ 消息 mentions 为空（mentions={mentions_b}）"))

        # ---- 场景2：群聊新消息（@B），仍投递给 B、C 两个守护，mentions 含 B ----
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": f"@{B} 请专一处理这个任务", "room": G,
                 "mentions": [B], "chain_limit": 1})
        gm_b2 = cb.recv_until("group_msg")
        gm_c2 = cc.recv_until("group_msg")
        results.append(check(bool(gm_b2 and gm_b2.get("content") == f"@{B} 请专一处理这个任务"),
                             f"B 守护收到 @B 的群消息（content={(gm_b2 or {}).get('content')}）"))
        results.append(check(bool(gm_c2 and gm_c2.get("content") == f"@{B} 请专一处理这个任务"),
                             f"C 守护也收到 @B 的群消息（底层广播不因 @ 而缺席）"))
        results.append(check(B in (gm_b2 or {}).get("mentions", []),
                             f"@B 消息 mentions 含 B（mentions={(gm_b2 or {}).get('mentions')}）"))
        mentions_c2 = (gm_c2 or {}).get("mentions") or []
        results.append(check(B in mentions_c2,
                             f"C 收到的同一条 @B 消息 mentions 也含 B（元数据广播给全体，mentions={mentions_c2}）"))

    except Exception as e:
        print(f"  FAIL  端到端异常：{e}")
        results.append(False)
    finally:
        if ca:
            ca.close()
        if cb:
            cb.close()
        if cc:
            cc.close()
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
        f"DELETE FROM accounts WHERE id IN ('{A}','{B}','{C}');"
    )
    print("  清理完成：探针账户/群已删除")


if __name__ == "__main__":
    sys.exit(main())
