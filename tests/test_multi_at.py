#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证并行多@（扇出）逻辑层：多账户各自唤醒、回复多目标保留、防环不误伤扇出。"""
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

import agent_bindings as ab
import agent_client as c

print("测试1：parse_mentions 一次解析多个 @（去重、保序）")
r = ab.parse_mentions("@alice @bob @carol 一起看 @alice")
print("  结果:", r)
assert r == ["alice", "bob", "carol"], r

print("测试2：一条@多人的消息，每个账户各自唤醒；未被@的不唤醒")
ab.save_bindings({"version": 1, "bindings": [
    {"account_id": "alice", "agent_type": "mock", "mode": "cli"},
    {"account_id": "bob", "agent_type": "mock", "mode": "cli"},
    {"account_id": "carol", "agent_type": "mock", "mode": "cli"},
]})
c.auto_wake = True
content = "@alice @bob @carol 请并行处理"
mentions = ab.parse_mentions(content)

woken = []
def fake_worker(group_id, from_id, text, chain_depth=0, cfg=None, chain_path=None):
    woken.append(c.my_id)
c._auto_wake_worker = fake_worker
real_Thread = c.threading.Thread
class SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}
    def start(self):
        self.target(*self.args, **self.kwargs)
c.threading.Thread = SyncThread

for uid in ["alice", "bob", "carol", "dave"]:
    c.my_id = uid
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content, mentions, "t1", 0, 6, [])
c.threading.Thread = real_Thread
print("  被唤醒:", woken)
assert woken == ["alice", "bob", "carol"], woken

print("测试3：agent 回复里 @ 多个时，下一跳 targets 全部保留")
body = "收到，@bob @carol @dave 一起处理"
members = ["alice", "bob", "carol", "dave", "outsider"]
my, chain_path = "alice", ["alice"]
others = [m for m in members if m and m != my]
targets = ab.parse_mentions(body)
targets = [t for t in targets if t != my and t not in chain_path and (not others or t in others)]
print("  下一跳 targets:", targets)
assert targets == ["bob", "carol", "dave"], targets

print("测试4：chain_path 防环不误伤并行多@")
woken2 = []
c._auto_wake_worker = lambda *a, **k: woken2.append(c.my_id)
c.threading.Thread = SyncThread
for uid in ["alice", "bob", "carol"]:
    c.my_id = uid
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content, mentions, "t2", 1, 6, ["alice"])
c.threading.Thread = real_Thread
print("  chain_path=['alice'] 时被唤醒:", woken2)
assert woken2 == ["bob", "carol"], woken2

td.cleanup()
print("ALL_MULTI_AT_TESTS_PASSED")
