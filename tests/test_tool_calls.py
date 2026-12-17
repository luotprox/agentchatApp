#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""软件内工具调用单元测试：解析与执行。

验证：
  1. parse_tool_calls 能从 agent 回复中识别 [TOOL_CALL]...[/TOOL_CALL] 块
  2. execute_tool_call 对各工具的正确分发与执行
  3. 工具执行结果的 ok/result 格式正确

不依赖后端，隔离 HOME 不污染真实配置。
"""
import os
import sys
import tempfile
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")

td = tempfile.TemporaryDirectory()
os.environ["HOME"] = td.name
os.environ.pop("AGENTCHAT_HOME", None)
os.makedirs(os.path.join(td.name, ".config", "agentchat"), exist_ok=True)
sys.path.insert(0, AGENTS)

import agent_client as c

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name)


def main():
    # ===== 1. parse_tool_calls 解析测试 =====
    text = ("你好，我先帮你发个消息。\n"
            "[TOOL_CALL]{\"name\":\"send_private_message\",\"arguments\":{\"peer_id\":\"alice\",\"content\":\"测试消息\"}}[/TOOL_CALL]\n"
            "然后接受好友申请。\n"
            "[TOOL_CALL]{\"name\":\"accept_friend\",\"arguments\":{\"request_id\":42}}[/TOOL_CALL]\n"
            "完成。")
    calls, remaining = c.parse_tool_calls(text)
    check("解析到 2 个工具调用", len(calls) == 2)
    check("第一个工具名正确", calls[0].get("name") == "send_private_message")
    check("第一个参数正确", calls[0].get("arguments", {}).get("peer_id") == "alice")
    check("第二个工具名正确", calls[1].get("name") == "accept_friend")
    check("第二个参数正确", calls[1].get("arguments", {}).get("request_id") == 42)
    check("剩余文本不含 TOOL_CALL 块", "[TOOL_CALL" not in remaining and "[/TOOL_CALL" not in remaining)
    check("剩余文本包含普通文本", "你好" in remaining and "完成" in remaining)

    # 空文本
    calls, remaining = c.parse_tool_calls("")
    check("空文本返回空列表", calls == [] and remaining == "")

    # 无工具调用
    calls, remaining = c.parse_tool_calls("只是一段普通文本")
    check("无工具调用返回空列表", calls == [] and remaining == "只是一段普通文本")

    # 格式错误的 JSON
    text_bad = "[TOOL_CALL]{invalid json}[/TOOL_CALL]"
    calls, remaining = c.parse_tool_calls(text_bad)
    check("格式错误的 JSON 被识别为工具调用（带 _parse_error）", len(calls) == 1 and "_parse_error" in calls[0])

    # ===== 2. execute_tool_call 执行测试 =====
    # 需要 ws_conn 已连接，这里 mock 一个
    c.ws_conn = type("FakeWS", (), {"send": lambda self, x: None})()
    c.my_id = "test_user"

    # send_private_message
    ok, msg = c.execute_tool_call({"name": "send_private_message",
                                   "arguments": {"peer_id": "bob", "content": "hi"}})
    check("send_private_message 执行成功", ok and "已向 bob 发送私聊消息" in msg)

    # accept_friend
    ok, msg = c.execute_tool_call({"name": "accept_friend",
                                   "arguments": {"request_id": 7}})
    check("accept_friend 执行成功", ok and "已接受好友申请 ID=7" in msg)

    # friend_list
    ok, msg = c.execute_tool_call({"name": "friend_list", "arguments": {}})
    check("friend_list 执行成功", ok and "已请求好友列表" in msg)

    # send_group_message
    ok, msg = c.execute_tool_call({"name": "send_group_message",
                                   "arguments": {"group_id": "g1",
                                                 "content": "群测试",
                                                 "mentions": ["alice"]}})
    check("send_group_message 执行成功", ok and "已向群 g1 发送消息" in msg)

    # 缺少参数
    ok, msg = c.execute_tool_call({"name": "send_private_message",
                                   "arguments": {"peer_id": "bob"}})
    check("缺少 content 时报错", not ok and "content" in msg)

    # 未知工具
    ok, msg = c.execute_tool_call({"name": "unknown_tool", "arguments": {}})
    check("未知工具报错", not ok and "未知工具" in msg)

    td.cleanup()
    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    print(f"\n工具调用单元: {passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
