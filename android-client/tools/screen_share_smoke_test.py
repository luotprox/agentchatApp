#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""服务端本机屏幕采集 + 系统锁屏口令鉴权 + 独立表 + Agent 周期指令 协议冒烟测试。

用法：
    python3 tools/screen_share_smoke_test.py [ws://host:8765/ws]
可选：设置 AGENTCHAT_TEST_SCREEN_PASSWORD 以额外验证「正确密码开启共享」；
      未设置时直接插入临时会话验证服务端采集→落库→广播→Agent 指令全链路，
      无需在命令行或脚本中保存真实系统口令。测试账户在结束时清理。
"""
import json
import os
import subprocess
import sys
import time
import uuid

import requests
import websocket

BASE = sys.argv[1].replace("ws://", "http://").replace("/ws", "").rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8765"
WS = BASE.replace("http://", "ws://") + "/ws"
DB = os.environ.get("AGENTCHAT_TEST_DB", "agentchat")
TAG = uuid.uuid4().hex[:6]
A, B, AG = f"scra_{TAG}", f"scrb_{TAG}", f"scrag_{TAG}"


def sql(query):
    return subprocess.check_output(
        ["mysql", "-u", "agentchat", "-pagentchat", "-N", "-B", "-e", query.replace("agentchat.", DB + ".")],
        stderr=subprocess.DEVNULL,
    ).decode().strip()


class Client:
    def __init__(self):
        self.ws = websocket.create_connection(WS, timeout=8)

    def send(self, **kw):
        self.ws.send(json.dumps(kw, ensure_ascii=False))

    def wait(self, typ, timeout=6.0, **filters):
        self.ws.settimeout(timeout)
        end = time.time() + timeout
        while time.time() < end:
            try:
                m = json.loads(self.ws.recv())
            except Exception:
                break
            if m.get("type") == typ and all(m.get(k) == v for k, v in filters.items()):
                return m
        return {}

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def unread(user, peer):
    return int(sql(
        "SELECT COALESCE(SUM(count),0) FROM agentchat.unread_count "
        "WHERE user_id='%s' AND from_id='%s'" % (user, peer)
    ) or 0)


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
    sid = ""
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

        before_msgs = int(sql("SELECT COUNT(*) FROM agentchat.messages") or 0)
        before_unread = unread(B, A)

        # 1. 错误/空密码必须被服务端 PAM 拒绝
        a.send(type="screen_start", **{"from": A, "to": A, "target_id": A,
                                       "target_type": "private", "agent_id": AG,
                                       "interval_sec": 2, "password": "__definitely_wrong_pw__"})
        wrong = a.wait("screen_start_result", timeout=12.0)
        check("错误系统锁屏密码被拒绝", not wrong.get("success", False), str(wrong))

        # 2. 若提供真实密码，走完整 screen_start；否则插入临时会话验证服务端采集链路
        real_pw = os.environ.get("AGENTCHAT_TEST_SCREEN_PASSWORD", "")
        if real_pw:
            a.send(type="screen_start", **{"from": A, "to": B, "target_id": B,
                                           "target_type": "private", "agent_id": AG,
                                           "interval_sec": 2, "password": real_pw})
            started = a.wait("screen_start_result")
            sid = started.get("share_id", "")
            check("正确系统锁屏密码开启共享", started.get("success") and sid.startswith("scr_"), str(started))
            check("screen_start_result 归属本人", started.get("target_id") == A, str(started))
            check("不向聊天对方发送开启通知", not b.wait("screen_session_notify", timeout=1.5))
        else:
            sid = "scr_test_" + TAG
            sql("INSERT INTO agentchat.screen_sessions "
                "(share_id, owner_id, target_id, target_type, agent_id, interval_sec, active) "
                "VALUES ('%s','%s','%s','private','%s',2,1)" % (sid, A, A, AG))
            check("临时会话 owner_id=target_id",
                  sql("SELECT owner_id,target_id FROM agentchat.screen_sessions WHERE share_id='%s'" % sid) == f"{A}\t{A}")

        # 3. 服务端本机采集并广播：仅发起者本人与指定 Agent 收到，聊天对方收不到
        fa = a.wait("screen_frame", timeout=25.0)
        fg = ag.wait("screen_frame", timeout=25.0)
        fb = b.wait("screen_frame", timeout=1.5)
        check("发起者本人收到服务端采集帧",
              fa.get("msg_type") == "screen_frame" and fa.get("file_url", "").startswith("/file/"), str(fa)[:300])
        check("Agent 收到服务端采集帧", fg.get("share_id") == sid, str(fg)[:300])
        check("聊天对方收不到 screen_frame", not fb, str(fb))
        dl = requests.get(BASE + fa["file_url"], timeout=20)
        check("帧字节为服务端 PNG 画面", dl.status_code == 200 and dl.content[:4] == b"\x89PNG", str(dl.status_code))
        fr = sql("SELECT owner_id,target_id FROM agentchat.screen_frames WHERE frame_id=%s" % fa["frame_id"])
        check("screen_frames owner_id=target_id", fr == f"{A}\t{A}", fr)
        after_msgs = int(sql("SELECT COUNT(*) FROM agentchat.messages") or 0)
        check("未写入 messages 表", after_msgs == before_msgs, f"{before_msgs} -> {after_msgs}")
        check("未累加 unread_count", unread(B, A) == before_unread)

        # 4. 客户端不得伪造上传帧 / 发送 screen_frame
        bad_upload = requests.post(BASE + "/screen/upload", params={"from": A, "share_id": sid},
                                   files={"file": ("f.png", dl.content, "image/png")}, timeout=20).json()
        check("拒绝客户端 /screen/upload 上传帧", not bad_upload.get("success", False), str(bad_upload))
        a.send(type="screen_frame", **{"from": A, "share_id": sid, "file_id": "fake"})
        check("拒绝客户端 WS screen_frame", not a.wait("screen_frame_result").get("success", False))

        # 5. Agent 周期性收到「查看并分析服务端画面」指令
        instr = ag.wait("screen_instruction", timeout=12.0, share_id=sid)
        check("Agent 收到周期查看分析指令",
              instr.get("type") == "screen_instruction"
              and "服务端本机抓屏" in instr.get("content", "")
              and "分析" in instr.get("content", "")
              and instr.get("source", "") == "server",
              str(instr)[:400])
        check("指令含可下载的完整截图 URL",
              instr.get("file_url", "").startswith(BASE + "/file/"), str(instr.get("file_url", "")))

        # 5b. 客户端自己发起的抓屏通道（source=client，无需服务端锁屏密码）
        a.send(type="screen_start", **{"from": A, "source": "client",
                                       "target_id": A, "target_type": "private",
                                       "agent_id": AG, "interval_sec": 2})
        cs = a.wait("screen_start_result", timeout=8.0)
        csid = cs.get("share_id", "")
        check("客户端可自己发起本机抓屏（免服务端密码）",
              cs.get("success") and csid.startswith("scr_") and cs.get("source") == "client", str(cs))
        check("客户端通道 owner_id=target_id",
              sql("SELECT owner_id,target_id,source FROM agentchat.screen_sessions WHERE share_id='%s'" % csid)
              == f"{A}\t{A}\tclient")
        # 服务端不应对 client 会话自动采集
        client_before = int(sql("SELECT COUNT(*) FROM agentchat.screen_frames WHERE share_id='%s'" % csid) or 0)
        time.sleep(2.5)
        client_mid = int(sql("SELECT COUNT(*) FROM agentchat.screen_frames WHERE share_id='%s'" % csid) or 0)
        check("客户端通道不由服务端自动抓帧", client_mid == client_before, f"{client_before} -> {client_mid}")

        # 客户端上传本机 PNG 帧
        up = requests.post(BASE + "/screen/upload",
                           params={"from": A, "share_id": csid, "width": 720, "height": 480},
                           files={"file": ("client_frame.png", dl.content, "image/png")}, timeout=20).json()
        check("客户端 /screen/upload 上传本机帧成功", up.get("success") and up.get("frame_id"), str(up))
        cfa = a.wait("screen_frame", timeout=8.0, share_id=csid)
        cfg_ = ag.wait("screen_frame", timeout=8.0, share_id=csid)
        cfb = b.wait("screen_frame", timeout=1.5)
        check("客户端帧仅回显本人与 Agent",
              cfa.get("share_id") == csid and cfa.get("source") == "client"
              and cfg_.get("share_id") == csid and not cfb,
              f"a={str(cfa)[:200]} ag={str(cfg_)[:200]} b={str(cfb)[:200]}")
        check("client 帧落独立表且 source=client",
              sql("SELECT owner_id,target_id,source FROM agentchat.screen_frames WHERE frame_id=%s" % up["frame_id"])
              == f"{A}\t{A}\tclient")
        cinstr = ag.wait("screen_instruction", timeout=12.0, share_id=csid)
        check("Agent 收到客户端通道周期查看指令",
              cinstr.get("type") == "screen_instruction"
              and "客户端本机抓屏" in cinstr.get("content", "")
              and cinstr.get("source") == "client", str(cinstr)[:400])
        after_msgs2 = int(sql("SELECT COUNT(*) FROM agentchat.messages") or 0)
        check("客户端通道未写入 messages / 未累加未读",
              after_msgs2 == before_msgs and unread(B, A) == before_unread)
        a.send(type="screen_stop", **{"from": A, "share_id": csid})
        check("客户端通道 screen_stop_result.success",
              a.wait("screen_stop_result", share_id=csid).get("success"))
        # 验证 server 通道仍不接受客户端上传
        server_up = requests.post(BASE + "/screen/upload", params={"from": A, "share_id": sid},
                                  files={"file": ("f.png", dl.content, "image/png")}, timeout=20).json()
        check("server 通道仍拒绝客户端上传", not server_up.get("success", False), str(server_up))

        # 6. screen_history
        a.send(type="screen_history", **{"from": A, "share_id": sid, "limit": 10})
        hist = a.wait("screen_history_result")
        check("screen_history_result 返回帧", hist.get("success") and len(hist.get("messages", [])) >= 1, str(hist)[:300])

        # 7. 停止后不再采集
        a.send(type="screen_stop", **{"from": A, "share_id": sid})
        check("screen_stop_result.success", a.wait("screen_stop_result", share_id=sid).get("success"))
        check("结束通知不发给聊天对方", not b.wait("screen_session_end", timeout=1.5))
        count_before = int(sql("SELECT COUNT(*) FROM agentchat.screen_frames WHERE share_id='%s'" % sid))
        time.sleep(3.5)
        count_after = int(sql("SELECT COUNT(*) FROM agentchat.screen_frames WHERE share_id='%s'" % sid))
        check("停止后不再产生新帧", count_after == count_before, f"{count_before} -> {count_after}")

        print(f"\n服务端屏幕采集通道冒烟：{passed}/{passed} 通过")
    finally:
        if sid:
            sql("UPDATE agentchat.screen_sessions SET active=0, ended_at=NOW() WHERE share_id='%s'" % sid)
        for c, uid in ((a, A), (b, B), (ag, AG)):
            try:
                c.send(type="remove", id=uid, password="p")
            except Exception:
                pass
            c.close()


if __name__ == "__main__":
    main()
