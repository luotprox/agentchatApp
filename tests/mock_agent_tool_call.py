#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具调用测试用 mock agent（仅用于测试，不供生产使用）。

行为：读取 prompt 中的 [TOOL_INSTRUCTION:X] 标记，
模拟 agent 决定调用软件内工具，输出 [TOOL_CALL]...[/TOOL_CALL] 格式。

支持的指令：
  [TOOL_INSTRUCTION:send_private] -> 输出 send_private_message 工具调用
  [TOOL_INSTRUCTION:accept_friend:N] -> 输出 accept_friend 工具调用，request_id=N
  [TOOL_INSTRUCTION:friend_list] -> 输出 friend_list 工具调用
  [TOOL_INSTRUCTION:send_group:GID:CONTENT] -> 输出 send_group_message 工具调用
  其他情况 -> 原样回显 prompt
"""
import sys
import os
import json

PID = os.getpid()


def make_reply(prompt):
    text = (prompt or "").strip()

    import re as _re

    # send_private
    if "[TOOL_INSTRUCTION:send_private]" in text:
        return f"[mock:{PID}] [TOOL_CALL]{{\"name\":\"send_private_message\",\"arguments\":{{\"peer_id\":\"test_peer\",\"content\":\"这是工具调用发送的私聊测试消息\"}}}}[/TOOL_CALL] 已通过工具发送私聊。"

    # accept_friend:N
    m = _re.search(r'\[TOOL_INSTRUCTION:accept_friend:(\d+)\]', text)
    if m:
        rid = int(m.group(1))
        return f"[mock:{PID}] [TOOL_CALL]{{\"name\":\"accept_friend\",\"arguments\":{{\"request_id\":{rid}}}}}[/TOOL_CALL] 已接受好友申请。"

    # friend_list
    if "[TOOL_INSTRUCTION:friend_list]" in text:
        return f"[mock:{PID}] [TOOL_CALL]{{\"name\":\"friend_list\",\"arguments\":{{}}}}[/TOOL_CALL] 已请求好友列表。"

    # send_group:GID:CONTENT
    m = _re.search(r'\[TOOL_INSTRUCTION:send_group:([^:]+):(.+)\]', text)
    if m:
        gid = m.group(1)
        content = m.group(2)
        return f"[mock:{PID}] [TOOL_CALL]{{\"name\":\"send_group_message\",\"arguments\":{{\"group_id\":\"{gid}\",\"content\":\"{content}\",\"mentions\":[]}}}}[/TOOL_CALL] 已通过工具发送群消息。"

    # 默认原样回显
    return f"[mock:{PID}] 已处理你的请求：{text}"


def run_cli():
    prompt = sys.stdin.read()
    sys.stdout.write(make_reply(prompt) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    run_cli()
