#!/usr/bin/env python3
"""android-client 协议冒烟测试：直连运行中的 AgentChat 后端，逐项校验第 4 节协议清单。

用法：python3 tools/protocol_smoke_test.py [ws://host:8765/ws]
只读校验 + 临时账户，结束后用 remove 清理临时账户。不修改后端。
"""
import io
import json
import os
import sys
import time
import uuid

import requests
import websocket

WS = sys.argv[1] if len(sys.argv) > 1 else "ws://127.0.0.1:8765/ws"
HTTP = WS.replace("ws://", "http://").replace("wss://", "https://").replace("/ws", "")
SUFFIX = uuid.uuid4().hex[:8]
A, B = f"apk_a_{SUFFIX}", f"apk_b_{SUFFIX}"
GID = f"apk_g_{SUFFIX}"
PASS = "apk-test-pass"
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    print(("  OK  " if ok else " FAIL ") + name + (f"  {detail}" if detail else ""))


class Client:
    def __init__(self, name):
        self.ws = websocket.create_connection(WS, timeout=8)
        self.buf = []
        self.name = name

    def send(self, **kw):
        self.ws.send(json.dumps(kw, ensure_ascii=False))

    def wait(self, types, timeout=8):
        if isinstance(types, str):
            types = (types,)
        deadline = time.time() + timeout
        for i, m in enumerate(self.buf):
            if m.get("type") in types:
                return self.buf.pop(i)
        while time.time() < deadline:
            try:
                raw = self.ws.recv()
            except Exception as e:
                raise AssertionError(f"{self.name} 等待 {types} 超时/异常: {e}")
            if not raw:
                continue
            m = json.loads(raw)
            if m.get("type") in types:
                return m
            self.buf.append(m)
        raise AssertionError(f"{self.name} 等待 {types} 超时")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def main():
    a, b = Client(A), Client(B)
    try:
        # 账户
        a.send(type="register", id=A, password=PASS)
        r = a.wait("register_result")
        check("register -> register_result.success/id", r.get("success") and r.get("id") == A, str(r))
        b.send(type="register", id=B, password=PASS)
        check("register B", b.wait("register_result").get("success") is True)
        a.send(type="login", id=A, password=PASS)
        b.send(type="login", id=B, password=PASS)
        check("login A", a.wait("login_result").get("success") is True)
        check("login B", b.wait("login_result").get("success") is True)

        # 初始化请求
        a.send(type="friend_list", **{"from": A})
        r = a.wait("friend_list_result")
        # 空数组被 omitempty 省略，客户端必须按缺失=空数组处理
        check("friend_list_result.friends[]（缺失=空）", isinstance(r.get("friends") or [], list), str(r))
        a.send(type="group_list", **{"from": A})
        r = a.wait("group_list_result")
        check("group_list_result.users[]（缺失=空）", isinstance(r.get("users") or [], list), str(r))
        a.send(type="pending_items", **{"from": A})
        r = a.wait("pending_items_result")
        items = json.loads(r.get("content", "null") or "null") or []
        check("pending_items_result.content 是 JSON 字符串", isinstance(items, list), str(items)[:100])
        a.send(type="unread_count", **{"from": A})
        check("unread_count_result", "unread_count_result" == a.wait("unread_count_result").get("type"))
        a.send(type="agent_list")
        check("agent_list_result", a.wait("agent_list_result").get("type") == "agent_list_result")
        a.send(type="search_user", **{"from": A}, keyword=B)
        r = a.wait("search_result")
        check("search_result.users[] 包含 B", B in r.get("users", []), str(r.get("users")))

        # 好友（勘误：add_friend 用 target_id，delete_friend 用 to）
        a.send(type="add_friend", **{"from": A}, target_id=B)
        check("add_friend(target_id)", a.wait("add_friend_result").get("success") is True)
        n = b.wait("friend_request_notify")
        rid = n.get("request_id")
        check("friend_request_notify.request_id", bool(rid), str(n))
        b.send(type="pending_items", **{"from": B})
        r = b.wait("pending_items_result")
        items = json.loads(r.get("content") or "null") or []
        check("pending item.item_type=friend", any(i.get("item_type") == "friend" for i in items))
        b.send(type="accept_friend", **{"from": B}, request_id=rid)
        check("accept_friend", b.wait("accept_friend_result").get("success") is True)
        a.wait("friend_accepted_notify")

        # 群组（勘误：create_group 需 group_id + group_name）
        a.send(type="create_group", **{"from": A}, group_id=GID, group_name="临时测试群")
        r = a.wait("create_group_result")
        check("create_group(group_id+group_name)", r.get("success") and r.get("group_id") == GID, str(r))
        b.send(type="join_group", **{"from": B}, group_id=GID)
        check("join_group", b.wait("join_group_result").get("success") is True)
        a.send(type="group_members", **{"from": A}, group_id=GID)
        r = a.wait("group_members_result")
        check("group_members_result.users[]", set(r.get("users", [])) == {A, B}, str(r.get("users")))

        # 私聊：服务端只投递给接收方
        a.send(type="say", **{"from": A, "to": B}, room="main", content="hello-apk", msg_type="text")
        r = b.wait("msg")
        check("say -> 对端收到 msg", r.get("content") == "hello-apk" and r.get("from") == A, str(r))
        check("msg 恒输出 from/to/content/time/room", all(k in r for k in ("from", "to", "content", "time", "room")))
        try:
            echo = a.wait("msg", timeout=1)
            check("say 不回显给发送者（本地乐观追加）", False, f"收到 {echo}")
        except AssertionError:
            check("say 不回显给发送者（本地乐观追加）", True)

        # 群聊
        a.send(type="group_msg", **{"from": A}, to=GID, group_id=GID, room=GID,
               content="hi @%s" % B, msg_type="text", mentions=[B])
        r = b.wait("group_msg")
        check("group_msg 广播 + mentions 透传", r.get("content", "").startswith("hi @") and B in r.get("mentions", []), str(r))

        # 历史（msg_id DESC，UI 需反转）
        b.send(type="history_session", **{"from": B, "to": A}, room="main", limit=100)
        r = b.wait("history_session_result")
        msgs = r.get("messages", [])
        check("history_session_result.messages[]", len(msgs) == 1 and msgs[0].get("content") == "hello-apk", str(msgs)[:160])
        check("history_session_result 回带 room/to", "room" in r and "to" in r)
        b.send(type="history_session", **{"from": B, "to": ""}, room=GID, limit=100)
        r = b.wait("history_session_result")
        check("群会话历史走 group_messages", len(r.get("messages", [])) == 1 and r.get("room") == GID, str(r)[:160])
        b.send(type="mark_read", **{"from": B, "to": A}, room=B)
        check("mark_read_result", b.wait("mark_read_result").get("success") is True)
        b.send(type="unread_count", **{"from": B})
        check("unread_count_result 响应", b.wait("unread_count_result").get("type") == "unread_count_result")

        # HTTP 上传 + 文件消息
        payload = b"agentchat-android-smoke-test\n"
        resp = requests.post(
            HTTP + "/upload", params={"from": A},
            files={"file": ("smoke.txt", io.BytesIO(payload), "text/plain")}, timeout=15)
        up = resp.json()
        check("POST /upload 返回 file_id/file_url/file_type", all(up.get(k) for k in ("file_id", "file_url", "file_type")), str(up))
        dl = requests.get(HTTP + up["file_url"], timeout=15)
        check("GET /file/<id> 可下载", dl.status_code == 200 and dl.content == payload, f"status={dl.status_code}")
        a.send(type="say", **{"from": A, "to": B}, room="main", content="[文件] smoke.txt",
               msg_type=up["file_type"], file_id=up["file_id"], file_name=up["file_name"],
               file_size=up["file_size"], file_type=up["file_type"], file_url=up["file_url"])
        r = b.wait("msg")
        check("文件消息 file_* 透传", r.get("file_id") == up["file_id"], str(r)[:160])

        # 设计文档勘误项：passwd 用 id / kick 用 to / delete_friend 用 to / accept_invite 要 status
        a.send(type="passwd", id=A, old_password=PASS, new_password=PASS)
        check("passwd(id,old_password,new_password)", a.wait("passwd_result").get("success") is True)
        a.send(type="check_group", **{"from": A}, group_id=GID)
        r = a.wait("check_group_result")
        check("check_group(group_id 作关键词)", r.get("success") and r.get("group_id") == GID, str(r))
        a.send(type="kick_group_member", **{"from": A}, group_id=GID, to=B)
        check("kick_group_member(to)", a.wait("kick_group_member_result").get("success") is True)
        b.wait("kicked_from_group_notify")

        GID2 = f"apk_h_{SUFFIX}"
        a.send(type="group_invite", **{"from": A}, to=B, group_id=GID2)
        r = a.wait("group_invite_result")
        check("group_invite 自动建群并回带 request_id", r.get("success") and bool(r.get("request_id")), str(r))
        n = b.wait("group_invite_notify")
        b.send(type="accept_invite", **{"from": B}, request_id=n.get("request_id"), status="accept")
        r = b.wait("accept_invite_result")
        check("accept_invite(status=accept)", r.get("success") and r.get("group_id") == GID2, str(r))

        b.send(type="delete_friend", **{"from": B}, to=A)
        check("delete_friend(to)", b.wait("delete_friend_result").get("success") is True)

        # 在线列表
        a.send(type="online_list")
        r = a.wait("online_list")
        check("online_list.users[] 含 A/B", A in r.get("users", []) and B in r.get("users", []), str(r.get("users")))
    finally:
        for c, uid in ((a, A), (b, B)):
            try:
                c.send(type="remove", id=uid, password=PASS)
                c.wait("remove_result", timeout=3)
            except Exception:
                pass
            c.close()

    bad = [n for n, ok, _ in checks if not ok]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} 项通过")
    if bad:
        print("失败项：" + ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
