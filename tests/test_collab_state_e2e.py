#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""协作状态端到端测试。

验证 agent 被唤醒后，能通过工具读写协作状态，状态随链路透传。

流程：
  1. 启动 chat-server + MariaDB。
  2. 注册 A(真人)、B(agent 守护)。
  3. 为 B 添加 mock 绑定，command 指向 mock_agent_collab_state.py（CLI 模式）。
  4. A 建群 G 并拉 B 入群。
  5. A 发群消息，内容包含 collab state 指令：
     [COLLAB_INSTRUCTION:set:g1:task:写报告]
     [COLLAB_INSTRUCTION:set:g1:status:进行中]
  6. B 收到消息后唤醒 mock agent，mock agent 输出 [COLLAB_STATE_SET] 块。
  7. B 客户端拦截并持久化状态。
  8. A 再次发消息，B 再次被唤醒，mock agent 读取状态并输出确认。
  9. 验证状态持久化跨跳生效。
  10. 清理。

用法：python3 tests/test_collab_state_e2e.py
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
MOCK_COLLAB = os.path.join(ROOT, "tests", "mock_agent_collab_state.py")
SUFFIX = str(int(time.time()))[-6:]
A = f"__csA_{SUFFIX}"   # 真人
B = f"__csB_{SUFFIX}"   # agent 守护
G = f"__csG_{SUFFIX}"   # 测试群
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

    def recv_until(self, typ, timeout=8):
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
        ca = Client(addr, A)
        la = ca.recv_until("login_result")
        cb = Client(addr, B, role="agent")
        lb = cb.recv_until("login_result")
        results.append(check(bool(la and la.get("success")), "A 真人登录"))
        results.append(check(bool(lb and lb.get("success")), "B agent 守护登录"))

        # 将 B 的 WebSocket 连接挂到 agent_client 模块
        AGENTS = os.path.join(ROOT, "agents")
        if AGENTS not in sys.path:
            sys.path.insert(0, AGENTS)
        import agent_bindings as ab
        import agent_client as agent_client
        import wake_mode as wm
        agent_client.my_id = B
        agent_client.ws_conn = cb.ws
        agent_client.ws_connected = True
        agent_client.running = True

        # 设置唤醒模式为 daemon
        wm.set_mode("daemon")
        results.append(check(wm.get_mode() == "daemon", "唤醒模式已设为 daemon"))

        # 为 B 添加 mock 绑定（cli 模式）
        ok, msg = ab.bind_agent(B, "mock", "", mode="cli",
                                command=f"{sys.executable} {MOCK_COLLAB}", force=True)
        results.append(check(ok, f"为 B 添加 mock 绑定（{msg}）"))

        # 建群并拉 B 入群
        mysql_exec(
            f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{G}','协作状态测试群','{A}') "
            f"ON DUPLICATE KEY UPDATE group_name=VALUES(group_name);"
            f"INSERT IGNORE INTO group_members(group_id,user_id) VALUES('{G}','{A}'),('{G}','{B}');"
        )
        time.sleep(0.2)

        # 第一轮：A 发群消息，包含 set 状态指令
        content1 = (
            "[COLLAB_INSTRUCTION:set:" + G + ":task:写周报]\n"
            "[COLLAB_INSTRUCTION:set:" + G + ":status:进行中]"
        )
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": content1, "room": G,
                 "mentions": [], "chain_limit": 1})

        gm_b = cb.recv_until("group_msg")
        results.append(check(bool(gm_b and gm_b.get("content") == content1),
                             f"B 守护收到第一轮协作状态消息"))

        raw_msg = json.dumps({
            "type": "group_msg",
            "from": A,
            "to": G,
            "group_id": G,
            "content": content1,
            "room": G,
            "mentions": [],
            "chain_limit": 1,
            "role": "",
        })
        agent_client.on_message(cb.ws, raw_msg)
        time.sleep(5.0)

        # 第二轮：A 再次发消息，B 应该能读取到第一轮设置的状态
        content2 = "[COLLAB_INSTRUCTION:get:" + G + ":task]"
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": content2, "room": G,
                 "mentions": [], "chain_limit": 1})

        gm_b2 = cb.recv_until("group_msg")
        results.append(check(bool(gm_b2 and gm_b2.get("content") == content2),
                             f"B 守护收到第二轮状态查询消息"))

        raw_msg2 = json.dumps({
            "type": "group_msg",
            "from": A,
            "to": G,
            "group_id": G,
            "content": content2,
            "room": G,
            "mentions": [],
            "chain_limit": 1,
            "role": "",
        })
        agent_client.on_message(cb.ws, raw_msg2)
        time.sleep(5.0)

        # A 应该能收到包含状态读取结果的消息
        all_contents = []
        ca.ws.settimeout(5)
        try:
            while True:
                raw = ca.ws.recv()
                if not raw:
                    break
                d = json.loads(raw)
                if d.get("type") == "group_msg":
                    all_contents.append((d or {}).get("content", "") or "")
        except Exception:
            pass
        content_a = " | ".join(all_contents)
        results.append(check("周报" in content_a,
                             f"A 收到包含协作状态的消息（内容前200：{content_a[:200]}）"))

    except Exception as e:
        print(f"  FAIL  端到端异常：{e}")
        import traceback
        traceback.print_exc()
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


def recv(ws, typ, timeout=8):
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
