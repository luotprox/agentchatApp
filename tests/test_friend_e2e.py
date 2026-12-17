#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""好友模块端到端实测：搜索用户 + 发好友申请 + 接受，验证落库后清理。

前置：Go 后端在 127.0.0.1:8765 运行，MariaDB 可用。
用两个临时探针账户，测完删除账户/好友关系/申请/未读，不污染真实数据。
用法：python3 tests/test_friend_e2e.py
"""
import json
import sys
import time
import websocket

ADDR = "ws://127.0.0.1:8765/ws"
SUFFIX = str(int(time.time()))[-6:]
A = f"__probeA_{SUFFIX}"
B = f"__probeB_{SUFFIX}"
PW = "probe123"


class Client:
    def __init__(self, acct):
        self.acct = acct
        self.ws = websocket.create_connection(ADDR, timeout=5)
        self.inbox = []

    def send(self, obj):
        self.ws.send(json.dumps(obj))

    def recv_until(self, typ, timeout=6):
        """收消息直到拿到指定 type（期间缓存其它消息）。"""
        end = time.time() + timeout
        while time.time() < end:
            self.ws.settimeout(max(0.1, end - time.time()))
            try:
                data = json.loads(self.ws.recv())
            except Exception:
                return None
            if data.get("type") == typ:
                return data
            self.inbox.append(data)
        return None

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def check(cond, label):
    print(("  PASS  " if cond else "  FAIL  ") + label)
    return bool(cond)


def backend_available():
    """后端未启动则跳过本测试（不依赖外部服务时才不算失败）。"""
    try:
        ws = websocket.create_connection(ADDR, timeout=2)
        ws.close()
        return True
    except Exception:
        return False


def main():
    if not backend_available():
        print("  SKIP  后端未在 127.0.0.1:8765 运行，跳过好友端到端测试")
        return 0
    results = []
    try:
        ca, cb = Client(A), Client(B)

        # 1. 注册两个探针账户
        ca.send({"type": "register", "id": A, "password": PW})
        ra = ca.recv_until("register_result")
        cb.send({"type": "register", "id": B, "password": PW})
        rb = cb.recv_until("register_result")
        results.append(check(ra and ra.get("success"), f"注册探针账户 {A}"))
        results.append(check(rb and rb.get("success"), f"注册探针账户 {B}"))

        # 2. 登录
        ca.send({"type": "login", "id": A, "password": PW})
        la = ca.recv_until("login_result")
        cb.send({"type": "login", "id": B, "password": PW})
        lb = cb.recv_until("login_result")
        results.append(check(la and la.get("success"), f"登录 {A}"))
        results.append(check(lb and lb.get("success"), f"登录 {B}"))

        # 3. 搜索用户：A 搜 B 的部分 ID，应返回 search_result 且包含 B
        kw = f"probeB_{SUFFIX[:4]}"
        ca.send({"type": "search_user", "from": A, "keyword": kw})
        sr = ca.recv_until("search_result")
        users = (sr or {}).get("users", [])
        results.append(check(bool(sr and sr.get("success") and B in users),
                             f"搜索用户命中 {B}（关键词 {kw}，返回 {users}）"))

        # 4. 发好友申请 A -> B
        ca.send({"type": "add_friend", "from": A, "target_id": B})
        ar = ca.recv_until("add_friend_result")
        results.append(check(bool(ar and ar.get("success")), f"A 向 B 发好友申请：{ (ar or {}).get('msg') }"))

        # 5. B 应收到实时申请通知，拿到 request_id
        notify = cb.recv_until("friend_request_notify")
        req_id = (notify or {}).get("request_id", 0)
        results.append(check(bool(notify and req_id > 0), f"B 收到好友申请通知（request_id={req_id}）"))

        # 6. B 接受申请
        if req_id:
            cb.send({"type": "accept_friend", "from": B, "request_id": req_id})
            acc = cb.recv_until("accept_friend_result")
            results.append(check(bool(acc and acc.get("success")), f"B 接受好友申请：{(acc or {}).get('msg')}"))
        else:
            results.append(check(False, "B 接受好友申请（跳过：无 request_id）"))

        # 7. 验证好友关系落库：A 的好友列表应包含 B
        time.sleep(0.3)
        ca.send({"type": "friend_list", "from": A})
        fl = ca.recv_until("friend_list_result")
        friends = (fl or {}).get("friends", [])
        results.append(check(B in friends, f"A 的好友列表包含 B（好友列表={friends}）"))

        ca.close()
        cb.close()
    except Exception as e:
        print(f"  FAIL  端到端异常：{e}")
        results.append(False)
    finally:
        # 清理：删除好友关系、申请、未读、账户（用独立连接， sulfix 已知）
        cleanup(A, B)

    passed = sum(results)
    print(f"\n结果：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


def cleanup(a, b):
    import os
    import subprocess

    def mysql_creds():
        return [
            "mysql",
            "-h", os.getenv("MYSQL_HOST", "127.0.0.1"),
            "-P", os.getenv("MYSQL_PORT", "3306"),
            "-u" + os.getenv("MYSQL_USER", "agentchat"),
            "-p" + os.getenv("MYSQL_PASSWORD", "agentchat"),
            os.getenv("MYSQL_DB", "agentchat"),
        ]

    sql = (
        f"DELETE FROM friends WHERE (user_id='{a}' AND friend_id='{b}') OR (user_id='{b}' AND friend_id='{a}');"
        f"DELETE FROM friend_requests WHERE (from_id='{a}' AND to_id='{b}') OR (from_id='{b}' AND to_id='{a}');"
        f"DELETE FROM unread_count WHERE user_id IN ('{a}','{b}');"
        f"DELETE FROM accounts WHERE id IN ('{a}','{b}');"
    )
    r = subprocess.run(mysql_creds() + ["-e", sql], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"  清理完成：探针账户 {a}/{b} 及关联数据已删除")
    else:
        print("  【警告】清理失败，请手动删除探针账户：" + a + ", " + b + "；原因：" + r.stderr.strip())


if __name__ == "__main__":
    sys.exit(main())
