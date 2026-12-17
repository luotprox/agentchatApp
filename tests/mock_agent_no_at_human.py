#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
禁止 agent @ 人类测试用 mock agent（仅用于测试，不供生产使用）。

行为：从 prompt 中提取 @ 账户ID，输出 [TOOL_CALL] send_group_message 工具调用，
mentions 包含解析出的所有账户ID（包括人类和 agent），让客户端过滤掉人类。
"""
import sys
import os
import json
import re as _re

PID = os.getpid()


def make_reply(prompt):
    text = (prompt or "").strip()

    import re as _re

    # 从 ENV_META 中提取 group_id
    group_id = ""
    m_meta = _re.search(r'"group_id"\s*:\s*"([^"]+)"', text)
    if m_meta:
        group_id = m_meta.group(1)

    # 提取所有 @ 账户ID（包括人类和 agent）
    mentions = _re.findall(r'@([A-Za-z0-9_.-]+|[一-鿿]+)', text)
    cleaned = []
    for m in mentions:
        m2 = _re.match(r'^[A-Za-z0-9_.-]+', m)
        if m2:
            cleaned.append(m2.group(0))

    mentions_list = list(dict.fromkeys(cleaned))  # 去重保序

    # 输出 send_group_message 工具调用
    payload = {
        "name": "send_group_message",
        "arguments": {
            "group_id": group_id,
            "content": "这是 agent 基于 @ 指令自动发送的协作消息",
            "mentions": mentions_list,
        },
    }
    return f"[mock:{PID}] [TOOL_CALL]{json.dumps(payload, ensure_ascii=False)}[/TOOL_CALL] 已通过工具发送协作消息。"


def run_cli():
    prompt = sys.stdin.read()
    sys.stdout.write(make_reply(prompt) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    run_cli()
