#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""daemon 模式唤醒逻辑单元测试：新消息唤醒、@ 专一指派、退让。

不依赖后端，直接驱动 agent_client.auto_wake_reply，隔离 HOME 不污染
真实绑定表。涵盖：
  - daemon：不带 @ -> 本账户绑定 agent 被唤醒（回复）
  - daemon：@ 别人（非我） -> 本账户 agent 退让，不唤醒
  - daemon：@ 我 -> 本账户 agent 被唤醒（专一任务）
  - ondemand（不变）：必须 @ 我才唤醒，不带 @ 不唤醒
  - 私聊：不受本次 daemon 调整影响，任意私聊消息唤醒

用法：python3 tests/test_daemon_wake_logic.py
"""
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
import wake_mode

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name)


def setup_bindings():
    ab.save_bindings({"version": 1, "bindings": [
        {"account_id": "alice", "agent_type": "mock", "mode": "cli"},
        {"account_id": "bob", "agent_type": "mock", "mode": "cli"},
    ]})


woken = []
private_woken = []
def fake_worker(group_id, from_id, text, chain_depth=0, cfg=None, chain_path=None,
                at_me=False, mentions=None):
    woken.append(c.my_id)


def fake_private_worker(peer_id, content, cfg=None):
    private_woken.append(c.my_id)


def main():
    setup_bindings()
    c.auto_wake = True
    content = "大家帮忙看下这个问题"
    mentions_all = ab.parse_mentions(content)
    c._auto_wake_worker = fake_worker
    c._auto_wake_private_worker = fake_private_worker

    # ================= daemon 模式 =================
    wake_mode.set_mode("daemon")
    current_mode = wake_mode.get_mode()
    check("daemon 模式已设置", current_mode == "daemon")

    # 场景1：不带 @，alice 被唤醒（新消息本身即唤醒信号）
    woken.clear()
    c.my_id = "alice"
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content, mentions_all, "t1", 0, 6, [])
    check("daemon 不带 @ -> 本账户 agent 被唤醒", woken == ["alice"], )

    # 场景2：@ bob（非我），alice 退让，不唤醒
    woken.clear()
    c.my_id = "alice"
    c._wake_seen.clear()
    content2 = "@bob 请你处理这个任务"
    mentions2 = ab.parse_mentions(content2)
    c.auto_wake_reply("g1", "human", content2, mentions2, "t2", 0, 6, [])
    check("daemon @ 别人(非我) -> 本账户 agent 退让不唤醒", woken == [])

    # 场景3：@ alice（自己），alice 被唤醒（专一任务）
    woken.clear()
    c.my_id = "alice"
    c._wake_seen.clear()
    content3 = "@alice 请你专一处理"
    mentions3 = ab.parse_mentions(content3)
    c.auto_wake_reply("g1", "human", content3, mentions3, "t3", 0, 6, [])
    check("daemon @ 自己 -> 本账户 agent 被唤醒（专一任务）", woken == ["alice"])

    # 场景4：bob 收到 @ bob（自己），bob 被唤醒
    woken.clear()
    c.my_id = "bob"
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content2, mentions2, "t4", 0, 6, [])
    check("daemon bob 收到 @ bob -> bob 被唤醒", woken == ["bob"])

    # 场景5：bob 收到 @ alice（非自己），bob 退让
    woken.clear()
    c.my_id = "bob"
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content3, mentions3, "t5", 0, 6, [])
    check("daemon bob 收到 @ alice(非自己) -> bob 退让不唤醒", woken == [])

    # ================= ondemand 模式（不受本次调整影响） =================
    wake_mode.set_mode("ondemand")
    check("ondemand 模式已设置", wake_mode.get_mode() == "ondemand")

    # 场景6：ondemand 不带 @ -> 不唤醒（必须 @ 才唤醒）
    woken.clear()
    c.my_id = "alice"
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content, mentions_all, "t6", 0, 6, [])
    check("ondemand 不带 @ -> 不唤醒（必须 @ 才唤醒）", woken == [])

    # 场景7：ondemand @ alice -> 唤醒
    woken.clear()
    c.my_id = "alice"
    c._wake_seen.clear()
    c.auto_wake_reply("g1", "human", content3, mentions3, "t7", 0, 6, [])
    check("ondemand @ alice -> 唤醒", woken == ["alice"])

    # ================= 私聊（不受本次调整影响） =================
    private_woken.clear()
    c.my_id = "alice"
    c._wake_seen.clear()
    c.auto_wake_private_reply("human", "帮我写个脚本", "t8")
    check("私聊新消息 -> 唤醒本账户 agent", private_woken == ["alice"])

    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    print(f"\ndaemon 唤醒逻辑单元: {passed}/{total} 通过")
    td.cleanup()
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
