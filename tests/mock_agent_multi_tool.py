#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多轮工具调用测试用 mock agent（仅用于测试，不供生产使用）。

行为：
  第一次调用（prompt 中包含 [TOOL_INSTRUCTION:multi:...]）：
    根据指令输出多个 [TOOL_CALL] 块。
  后续调用（prompt 中包含 [工具执行结果]）：
    根据之前的指令继续输出下一轮 [TOOL_CALL]，
    最终输出普通文本结束。

支持的指令（在 prompt 中）：
  [TOOL_INSTRUCTION:multi:send_group:GID:CONTENT]
    -> 输出 send_group_message 工具调用
  [TOOL_INSTRUCTION:multi:accept_friend:N]
    -> 输出 accept_friend 工具调用，request_id=N
  [TOOL_INSTRUCTION:multi:send_private:PEER:CONTENT]
    -> 输出 send_private_message 工具调用
  其他情况 -> 原样回显 prompt
"""
import sys
import os
import json

PID = os.getpid()


def make_reply(prompt):
    text = (prompt or "").strip()

    import re as _re

    # 检测是否是工具结果反馈轮次（含 [工具执行结果]）
    is_result_round = "[工具执行结果]" in text

    # 第一轮：多个 send_group / accept_friend / send_private
    m_group = _re.search(
        r'\[TOOL_INSTRUCTION:multi:send_group:([^:]+):(.+)\]', text
    )
    m_friend = _re.search(
        r'\[TOOL_INSTRUCTION:multi:accept_friend:(\d+)\]', text
    )
    m_private = _re.search(
        r'\[TOOL_INSTRUCTION:multi:send_private:([^:]+):(.+)\]', text
    )

    calls = []

    if m_group:
        gid = m_group.group(1)
        content = m_group.group(2)
        calls.append({
            "name": "send_group_message",
            "arguments": {"group_id": gid, "content": content, "mentions": []},
        })

    if m_friend:
        rid = int(m_friend.group(1))
        calls.append({
            "name": "accept_friend",
            "arguments": {"request_id": rid},
        })

    if m_private:
        peer = m_private.group(1)
        content = m_private.group(2)
        calls.append({
            "name": "send_private_message",
            "arguments": {"peer_id": peer, "content": content},
        })

    if is_result_round:
        # 第二轮及以后：看到工具执行结果，基于结果输出结束文本
        summaries = []
        for c in calls:
            name = c.get("name", "")
            args = c.get("arguments", {})
            if name == "send_group_message":
                summaries.append(f"已向群 {args.get('group_id')} 发送消息：{args.get('content', '')[:40]}")
            elif name == "accept_friend":
                summaries.append(f"已接受好友申请 ID={args.get('request_id')}")
            elif name == "send_private_message":
                summaries.append(f"已向 {args.get('peer_id')} 发送私聊：{args.get('content', '')[:40]}")
        if summaries:
            summary = "；".join(summaries)
            return f"[mock:{PID}] 基于工具执行结果，任务已完成：{summary}"
        else:
            # 看到工具结果但没有新指令，直接结束
            return f"[mock:{PID}] 工具执行结果已收到，任务完成。"

    if calls and not is_result_round:
        # 第一轮：输出所有工具调用
        blocks = ""
        for c in calls:
            blocks += f"[TOOL_CALL]{json.dumps(c, ensure_ascii=False)}[/TOOL_CALL]\n"
        return f"[mock:{PID}] 第一轮工具调用：\n{blocks}"

    # 默认原样回显
    return f"[mock:{PID}] 已处理你的请求：{text}"


def run_cli():
    prompt = sys.stdin.read()
    sys.stdout.write(make_reply(prompt) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    run_cli()
