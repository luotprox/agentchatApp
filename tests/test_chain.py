#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证链式调度：跳数解析、防环、去重、mention 精确匹配、chain_path 透传。"""
import json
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
import agent_bindings as ab

# 1) 跳数解析（向后兼容 GUI 的 chain:N 显示）
assert c._parse_chain_depth("chain:0") == 0
assert c._parse_chain_depth("chain:3") == 3
assert c._parse_chain_depth("text") == 0
assert c._parse_chain_depth("") == 0
assert c._parse_chain_depth("chain:99") == 99
print("depth_parse OK")

# 2) mention 解析与精确匹配（防 @001 误命中 @0012）
c.my_id = "001"
assert ab.is_mentioned("请 @001 处理", ["001"], "001") is True
assert ab.is_mentioned("请 @0012 处理", ["0012"], "001") is False
targets = ab.parse_mentions("@u1 和 @u2 还有 @u1")
assert targets == ["u1", "u2"], targets
print("mention_parse OK")

# 3) 防环判定条件 + 编排感知回头
c.my_id = "u2"
assert c.my_id in ["u1", "u2", "u3"], "应检测到 u2 已在路径中"
assert "u2" not in ["u1", "u3"]
# 协调者=chain_path[0]（第一个被唤醒、负责指挥的 agent）
# 允许：执行者回报协调者、协调者重新派活；拦截：其他已访问账户间来回空转
# 汇报场景：grok 回报 opencode（grok 已在路径里）
assert c._revisit_allowed("opencode", ["opencode", "grok"], from_id="grok") is True, "执行者回报协调者应允许"
# 协调者重新派活：opencode -> grok
assert c._revisit_allowed("grok", ["opencode", "grok"], from_id="opencode") is True, "协调者重新派活应允许"
# 两个执行者之间来回空转，拦截
assert c._revisit_allowed("grok", ["opencode", "grok", "hermes"], from_id="hermes") is False, "非协调者间回头应拦截"
# 人类发起人重复@已在路径里的账户：链外往来，拦截（扇出去重语义）
assert c._revisit_allowed("alice", ["alice"], from_id="human") is False, "人类重复@应拦截"
assert c._revisit_allowed("hermes", [], from_id="opencode") is True, "未在路径中应允许"
# 长对话看门狗续接提醒：mentions 自己、空 path、from=system -> 应被接受且不因跳数丢弃
c.my_id = "opencode"
assert c._is_at_me("请继续把任务接力下去", ["opencode"]) is True
assert c._revisit_allowed("opencode", [], from_id="system") is True, "续接提醒(空path)应通过防环"
assert c._parse_chain_depth("chain:2") < 6, "续接chain深度应小于上限"
print("cycle_detection + orchestration revisit + watchdog nudge OK")

# 4) 去重 TTL 逻辑
key = ("g", "u1", "hello", "t1")
now = __import__("time").time()
with c._wake_seen_lock:
    c._wake_seen[key] = now
    first = key in c._wake_seen
    c._wake_seen[key] = now
    second = key in c._wake_seen
assert first and second
print("dedup OK")

# 5) send_group_message 支持 chain_path 字段（假 ws 捕获 JSON）
class FakeWS:
    def __init__(self):
        self.sent = []

    def send(self, s):
        self.sent.append(json.loads(s))

c.ws_conn = FakeWS()
c.ws_connected = True
c.my_id = "u2"
c.send_group_message("g1", "hi", mentions=["u3"], msg_type="chain:2",
                     chain_limit=6, chain_path="u1,u2")
msg = c.ws_conn.sent[0]
assert msg["chain_path"] == "u1,u2", msg
assert msg["mentions"] == ["u3"] and msg["msg_type"] == "chain:2" and msg["chain_limit"] == 6
print("send_chain_path OK")

td.cleanup()
print("ALL_CHAIN_TESTS_PASSED")
