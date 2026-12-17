#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""禁止 agent @ 人类用户，只能 @ 已绑定 agent 用户——端到端测试。

验证：
  1. agent 可以 @ 已绑定的 agent（正常工作）
  2. agent 不能 @ 人类用户（未绑定为 agent 的账户，@ 应被过滤掉）
  3. agent 不能 @ 自己（应被过滤掉）

流程：
  1. 启动 chat-server + MariaDB。
  2. 注册 A(人类)、B(agent 守护)、C(agent 守护)。
  3. 为 B、C 添加 mock 绑定（cli 模式）。
  4. A 建群 G 并拉 B、C 入群。
  5. A 发群消息，内容包含 @A @B @C（混合人类和 agent）。
  6. B 收到消息后唤醒 mock agent，mock agent 输出 [TOOL_CALL] send_group_message。
  7. B 客户端拦截工具调用，执行 send_group_message。
  8. 验证 A 收到的消息中，mentions 只包含 B、C（已绑定 agent），不包含 A（人类）。

用法：python3 tests/test_no_at_human_e2e.py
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
MOCK_NO_AT = os.path.join(ROOT, "tests", "mock_agent_no_at_human.py")
SUFFIX = str(int(time.time()))[-6:]
A = f"__nahA_{SUFFIX}"   # 真人（未绑定 agent）
B = f"__nahB_{SUFFIX}"   # agent 守护（已绑定）
C = f"__nahC_{SUFFIX}"   # agent 守护（已绑定）
G = f"__nahG_{SUFFIX}"   # 测试群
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

        # A 真人登录，B/C 以 agent 守护登录
        ca = Client(addr, A)
        la = ca.recv_until("login_result")
        cb = Client(addr, B, role="agent")
        lb = cb.recv_until("login_result")
        cc = Client(addr, C, role="agent")
        lc = cc.recv_until("login_result")
        results.append(check(bool(la and la.get("success")), "A 真人登录"))
        results.append(check(bool(lb and lb.get("success")), "B agent 守护登录"))
        results.append(check(bool(lc and lc.get("success")), "C agent 守护登录"))

        # 将 B/C 的 WebSocket 连接挂到 agent_client 模块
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

        # 为 B、C 添加 mock 绑定（cli 模式）。A 是人类，不添加绑定。
        ok, msg = ab.bind_agent(B, "mock", "", mode="cli",
                                command=f"{sys.executable} {MOCK_NO_AT}", force=True)
        results.append(check(ok, f"为 B 添加 mock 绑定（{msg}）"))
        ok, msg = ab.bind_agent(C, "mock", "", mode="cli",
                                command=f"{sys.executable} {MOCK_NO_AT}", force=True)
        results.append(check(ok, f"为 C 添加 mock 绑定（{msg}）"))

        # 建群并拉 B、C 入群
        mysql_exec(
            f"INSERT INTO groups(group_id,group_name,owner_id) VALUES('{G}','禁止@人类测试群','{A}') "
            f"ON DUPLICATE KEY UPDATE group_name=VALUES(group_name);"
            f"INSERT IGNORE INTO group_members(group_id,user_id) VALUES('{G}','{A}'),('{G}','{B}'),('{G}','{C}');"
        )
        time.sleep(0.2)

        # A 发群消息，@A @B @C（混合人类和 agent）
        content = f"@{A} @{B} @{C} 请协作处理此任务"
        ca.send({"type": "group_msg", "from": A, "to": G, "group_id": G,
                 "content": content, "room": G,
                 "mentions": [A, B, C], "chain_limit": 1})

        # B 的守护连接应收到 A 的原始消息
        gm_b = cb.recv_until("group_msg")
        results.append(check(bool(gm_b and gm_b.get("content") == content),
                             f"B 守护收到带 @ 的群消息"))

        # 手动触发 B 的 on_message 唤醒流程
        raw_msg = json.dumps({
            "type": "group_msg",
            "from": A,
            "to": G,
            "group_id": G,
            "content": content,
            "room": G,
            "mentions": [A, B, C],
            "chain_limit": 1,
            "role": "",
        })
        agent_client.on_message(cb.ws, raw_msg)
        time.sleep(5.0)  # 等待唤醒和工具调用执行完成

        # A 应该能收到 B 发回的消息，mentions 只包含 B、C（已绑定 agent），不包含 A（人类）
        all_contents = []
        ca.ws.settimeout(5)
        try:
            while True:
                raw = ca.ws.recv()
                if not raw:
                    break
                d = json.loads(raw)
                if d.get("type") == "group_msg":
                    all_contents.append(d)
                    print(f"[DEBUG TEST] A received group_msg: mentions={d.get('mentions')}, content={d.get('content')[:80] if d.get('content') else None}", file=sys.stderr)
        except Exception:
            pass

        # 检查 A 收到的消息中，mentions 不包含 A（人类）
        mentions_contain_A = False
        mentions_contain_B = False
        mentions_contain_C = False
        for d in all_contents:
            m = d.get("mentions", []) or []
            if A in m:
                mentions_contain_A = True
            if B in m:
                mentions_contain_B = True
            if C in m:
                mentions_contain_C = True

        results.append(check(not mentions_contain_A,
                             f"A（人类）不应出现在 mentions 中（当前 mentions 包含 A: {mentions_contain_A}）"))
        # B 是 my_id（发送者自己），不应 @ 自己
        results.append(check(not mentions_contain_B,
                             f"B（自己/my_id）不应出现在 mentions 中，禁止 self-@"))
        results.append(check(mentions_contain_C,
                             f"C（已绑定 agent，不是自己）应出现在 mentions 中"))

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
        f"DELETE FROM accounts WHERE id IN ('{A}','{B}','{C}');"
    )
    print("  清理完成：探针账户/群已删除")


if __name__ == "__main__":
    sys.exit(main())
