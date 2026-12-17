#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""软件内工具调用端到端测试。

验证 agent 在被唤醒后，能识别并调用软件内工具，客户端能拦截并真正执行。

流程：
  1. 在空闲端口启动新编译的 chat-server（连同一 MariaDB）。
  2. 注册 A(真人)、B(agent 守护)。
  3. A 登录；B 以 role=agent 登录。
  4. 为 B 添加 mock 绑定，command 指向 tests/mock_agent_tool_call.py（CLI 模式）。
  5. A 建群 G 并拉 B 入群。
  6. A 发群消息，内容包含 [TOOL_INSTRUCTION:send_group:G:工具测试内容]。
  7. B 的守护连接收到消息，唤醒 mock agent，mock agent 输出 [TOOL_CALL] 发送群消息。
  8. B 客户端拦截工具调用，真正向群 G 发送消息。
  9. 验证 A 收到 B 工具执行后发回的群消息。
  10. 清理：关闭连接、停服务、删探针账户/群/消息。

用法：python3 tests/test_tool_call_e2e.py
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
MOCK_TOOL = os.path.join(ROOT, "tests", "mock_agent_tool_call.py")
SUFFIX = str(int(time.time()))[-6:]
A = f"__tcA_{SUFFIX}"   # 真人
B = f"__tcB_{SUFFIX}"   # agent 守护
G = f"__tcg_{SUFFIX}"   # 测试群
PW = "probe123"

AGENTS = os.path.join(ROOT, "agents")
if AGENTS not in sys.path:
    sys.path.insert(0, AGENTS)
import agent_bindings as ab
import agent_client as agent_client
import wake_mode as wm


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

        # 将 B 的 WebSocket 连接挂到 agent_client 模块，以便 _auto_wake_worker
        # 在唤醒后能通过 send_group_message 等发送消息
        agent_client.my_id = B
        agent_client.ws_conn = cb.ws
        agent_client.ws_connected = True
        agent_client.running = True

        # 设置唤醒模式为 daemon，确保 B 收到群消息后会被唤醒（不需要 @）
        wm.set_mode("daemon")
        results.append(check(wm.get_mode() == "daemon", "唤醒模式已设为 daemon"))

        # 为 B 添加 mock 绑定，command 指向 mock_agent_tool_call.py
        bindings_path = os.path.expanduser("~/.config/agentchat/bindings.json")
        import agent_bindings as ab
        ok, msg = ab.bind_agent(B, "mock", "", mode="cli",
                                command=f"{sys.executable} {MOCK_TOOL}", force=True)
        results.append(check(ok, f"为 B 添加 mock 绑定（{msg}）"))

        # 建群并拉 B 入群
        mysql_exec(
            f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{G}','工具调用测试群','{A}') "
            f"ON DUPLICATE KEY UPDATE group_name=VALUES(group_name);"
            f"INSERT IGNORE INTO group_members(group_id,user_id) VALUES('{G}','{A}'),('{G}','{B}');"
        )
        time.sleep(0.2)

        # A 发群消息，包含工具调用指令
        content = f"[TOOL_INSTRUCTION:send_group:{G}:这是通过软件内工具发送的测试消息]"
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": content, "room": G,
                 "mentions": [], "chain_limit": 1})

        # B 守护连接应收到 A 的原始消息
        gm_b = cb.recv_until("group_msg")
        results.append(check(bool(gm_b and gm_b.get("content") == content),
                             f"B 守护收到带工具指令的群消息（content={(gm_b or {}).get('content')}）"))

        # 手动触发 B 的 on_message 唤醒流程（守护进程模式下，收到群消息会自动唤醒 agent）
        raw_msg = json.dumps({
            "type": "group_msg",
            "from": A,
            "to": G,
            "group_id": G,
            "content": content,
            "room": G,
            "mentions": [],
            "chain_limit": 1,
            "role": "",
        })
        agent_client.on_message(cb.ws, raw_msg)
        time.sleep(5.0)  # 等待唤醒、agent 调用、工具执行完成

        # B 唤醒 mock agent 后，mock agent 输出 [TOOL_CALL]，B 客户端拦截并执行，
        # 向群 G 发送工具执行后的消息。A 应能收到。
        gm_a = ca.recv_until("group_msg")
        results.append(check(bool(gm_a and gm_a.get("content") == "这是通过软件内工具发送的测试消息"),
                             f"A 收到 B 工具执行后的群消息（content={(gm_a or {}).get('content')}）"))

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
