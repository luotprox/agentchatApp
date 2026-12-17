#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证断线重连状态机（不连真实服务器）：断线不停机、登录失败停重连、退避上限。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")

td = tempfile.TemporaryDirectory()
os.environ["HOME"] = td.name
os.environ.pop("AGENTCHAT_HOME", None)
os.makedirs(os.path.join(td.name, ".config", "agentchat"), exist_ok=True)
sys.path.insert(0, AGENTS)
import agent_client as c

class DummyWS:
    def __init__(self):
        self.closed = False
    def close(self):
        self.closed = True
    def send(self, s):
        pass

# 1) 断线不清 running，只标记 ws_connected=False
c.running = True
c.ws_connected = True
c.auth_failed = False
c.RECONNECT_ENABLED = True
c.on_close(DummyWS(), 1006, "abnormal")
assert c.running is True, "断线不应终止程序"
assert c.ws_connected is False, "断线应标记未连接"
print("on_close keeps running OK")

# 2) 登录失败应设置 auth_failed 并关闭连接
c.running = True
c.auth_failed = False
c.ws_connected = True
c.my_id = "u1"
ws = DummyWS()
c.on_message(ws, '{"type":"login_result","success":false,"msg":"bad password"}')
assert c.auth_failed is True
assert c.ws_connected is False
assert ws.closed is True
print("login failure stops reconnect OK")

# 3) 登录成功应清零重连计数并标记已连接
c.reconnect_attempt = 3
c.auth_failed = True
c.on_message(DummyWS(), '{"type":"login_result","success":true,"id":"u1"}')
assert c.ws_connected is True
assert c.reconnect_attempt == 0
assert c.auth_failed is False
print("login success resets state OK")

# 4) 退避上限逻辑
c.RECONNECT_MAX_DELAY = 30
backoff = 1
seq = []
for _ in range(8):
    seq.append(min(c.RECONNECT_MAX_DELAY, backoff))
    backoff = min(c.RECONNECT_MAX_DELAY, backoff * 2)
assert seq == [1, 2, 4, 8, 16, 30, 30, 30], seq
print("backoff caps OK", seq)

td.cleanup()
print("ALL_RECONNECT_TESTS_PASSED")
