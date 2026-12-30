#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""屏幕共享独立通道 + 系统口令鉴权约束 + Agent 周期指令 协议冒烟测试。

用法：python3 tools/screen_share_smoke_test.py [ws://host:8765/ws]
不修改后端源码；测试账户在结束时用 remove 清理。
"""
import json
import subprocess
import sys
import time
import uuid

import requests
import websocket

BASE = sys.argv[1].replace("ws://", "http://").replace("/ws", "").rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8765"
WS = BASE.replace("http://", "ws://") + "/ws"
TAG = uuid.uuid4().hex[:6]
A, B, AG = f"scra_{TAG}", f"scrb_{TAG}", f"scrag_{TAG}"


class Client:
    def __init__(self):
        self.ws = websocket.create_connection(WS, timeout=8)

    def send(self, **kw):
        self.ws.send(json.dumps(kw, ensure_ascii=False))

    def wait(self, typ, timeout=6.0):
        self.ws.settimeout(timeout)
        end = time.time() + timeout
        while time.time() < end:
            try:
                m = json.loads(self.ws.recv())
            except Exception:
                break
            if m.get("type") == typ:
                return m
        return {}

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def unread(sql, user, peer):
    import subprocess
    out = subprocess.check_output(
        ["mysql", "-u", "agentchat", "-pagentchat", "-N", "-B", "-e",
         "SELECT COALESCE(SUM(count),0) FROM agentchat.unread_count WHERE user_id='%s' AND from_id='%s'"
         % (user, peer)], stderr=subprocess.DEVNULL).decode().strip()
    return int(out or 0)


def main():
    passed = 0

    def check(name, cond, detail=""):
        nonlocal passed
        if cond:
            passed += 1
            print(f"  ✓ {name}")
        else:
            print(f"  ✗ {name}  {detail}")
            raise AssertionError(name)

    a, b, ag = Client(), Client(), Client()
    try:
        for c, uid, role in ((a, A, ""), (b, B, ""), (ag, AG, "agent")):
            c.send(type="register", id=uid, password="p")
            check(f"register {uid}", c.wait("register_result").get("success"))
        for c, uid, role in ((a, A, ""), (b, B, ""), (ag, AG, "agent")):
            msg = {"type": "login", "id": uid, "password": "p"}
            if role:
                msg["role"] = role
            c.send(**msg)
            check(f"login {uid}", c.wait("login_result").get("success"))

        # 起始未读数与消息数
        before_msgs = int(subprocess.check_output(
            ["mysql", "-u", "agentchat", "-pagentchat", "-N", "-B", "-e",
             "SELECT COUNT(*) FROM agentchat.messages"], stderr=subprocess.DEVNULL).decode().strip())
        before_unread = unread(None, B, A)

        # 1. 开启共享
        a.send(type="screen_start", **{"from": A, "to": B, "target_id": B,
                                       "target_type": "private", "agent_id": AG, "interval_sec": 2})
        started = a.wait("screen_start_result")
        sid = started.get("share_id", "")
        check("screen_start_result.success", started.get("success") and sid.startswith("scr_"), str(started))
        check("screen_session_notify 到接收端", b.wait("screen_session_notify").get("share_id") == sid)

        # 2. 非法上传被拒（未授权 share_id / 非发起者）
        jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 30000
        bad = requests.post(BASE + "/screen/upload", params={"from": A, "share_id": "scr_fake"},
                            files={"file": ("f.jpg", jpg, "image/jpeg")}, timeout=20).json()
        check("拒绝无效 share_id", bad.get("success") is False, str(bad))
        bad2 = requests.post(BASE + "/screen/upload", params={"from": B, "share_id": sid},
                             files={"file": ("f.jpg", jpg, "image/jpeg")}, timeout=20).json()
        check("拒绝非发起者上传", bad2.get("success") is False, str(bad2))

        # 3. 正常上传一帧
        up = requests.post(BASE + "/screen/upload",
                           params={"from": A, "share_id": sid, "width": "720", "height": "1280"},
                           files={"file": ("screen_1.jpg", jpg, "image/jpeg")}, timeout=30).json()
        check("POST /screen/upload 成功", up.get("success") and up.get("file_type") == "image", str(up))
        check("返回 frame_id / share_id", up.get("frame_id", 0) > 0 and up.get("share_id") == sid, str(up))
        dl = requests.get(BASE + up["file_url"], timeout=20)
        check("GET /file/<id> 字节完整", dl.status_code == 200 and len(dl.content) == len(jpg), str(dl.status_code))

        # 4. 广播给接收端与 Agent，且不污染消息/未读
        fb = b.wait("screen_frame")
        fg = ag.wait("screen_frame")
        check("接收端收到 screen_frame", fb.get("msg_type") == "screen_frame" and fb.get("file_url") == up["file_url"], str(fb))
        check("Agent 收到 screen_frame", fg.get("share_id") == sid, str(fg))
        after_msgs = int(subprocess.check_output(
            ["mysql", "-u", "agentchat", "-pagentchat", "-N", "-B", "-e",
             "SELECT COUNT(*) FROM agentchat.messages"], stderr=subprocess.DEVNULL).decode().strip())
        check("未写入 messages 表", after_msgs == before_msgs, f"{before_msgs} -> {after_msgs}")
        check("未累加 unread_count", unread(None, B, A) == before_unread)

        # 5. Agent 周期性收到「查看截图」指令
        instr = ag.wait("screen_instruction", timeout=12.0)
        check("Agent 收到周期查看指令",
              instr.get("type") == "screen_instruction" and up["file_url"] in instr.get("content", ""),
              str(instr)[:300])

        # 6. screen_frames 独立表与 screen_history
        a.send(type="screen_history", **{"from": A, "share_id": sid, "limit": 10})
        hist = a.wait("screen_history_result")
        check("screen_history_result 返回帧", hist.get("success") and len(hist.get("messages", [])) >= 1, str(hist)[:300])

        # 7. 停止共享后拒绝再上传
        a.send(type="screen_stop", **{"from": A, "share_id": sid})
        check("screen_stop_result.success", a.wait("screen_stop_result").get("success"))
        b.wait("screen_session_end")
        after_stop = requests.post(BASE + "/screen/upload", params={"from": A, "share_id": sid},
                                   files={"file": ("f.jpg", jpg, "image/jpeg")}, timeout=20).json()
        check("停止后拒绝上传", after_stop.get("success") is False, str(after_stop))
        print(f"\n屏幕共享通道冒烟：{passed}/{passed} 通过")
    finally:
        for c, uid in ((a, A), (b, B), (ag, AG)):
            try:
                c.send(type="remove", id=uid, password="p")
            except Exception:
                pass
            c.close()


if __name__ == "__main__":
    main()
