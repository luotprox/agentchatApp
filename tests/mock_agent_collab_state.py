#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
协作状态测试用 mock agent（仅用于测试，不供生产使用）。

行为：
  第一次调用（prompt 中包含 [COLLAB_INSTRUCTION:set:GID:KEY:VALUE]）：
    输出 [COLLAB_STATE_SET]{"KEY": "VALUE"}[/COLLAB_STATE_SET]
  后续调用（prompt 中包含 [COLLAB_INSTRUCTION:get:GID:KEY]）：
    根据 ENV_META 中的 collab_state 读取状态，输出读取结果。
  其他情况 -> 原样回显 prompt
"""
import sys
import os
import json

PID = os.getpid()


def make_reply(prompt):
    text = (prompt or "").strip()

    import re as _re

    # set 指令：[COLLAB_INSTRUCTION:set:GID:KEY:VALUE]
    m_set = _re.search(
        r'\[COLLAB_INSTRUCTION:set:([^:]+):([^:]+):(.+)\]', text
    )
    # get 指令：[COLLAB_INSTRUCTION:get:GID:KEY]
    m_get = _re.search(
        r'\[COLLAB_INSTRUCTION:get:([^:]+):([^:]+)\]', text
    )

    # 检测是否包含 ENV_META（即是否是客户端注入的环境信息）
    has_env_meta = "[ENV_META]" in text

    if m_set:
        gid = m_set.group(1)
        key = m_set.group(2)
        value = m_set.group(3)
        # 输出 COLLAB_STATE_SET 块，供客户端持久化
        return (f"[mock:{PID}] [COLLAB_STATE_SET]{{\"{key}\": \"{value}\"}}[/COLLAB_STATE_SET] "
                f"已设置协作状态：{key}={value}")

    if m_get:
        gid = m_get.group(1)
        key = m_get.group(2)
        # 尝试从 ENV_META 中读取 collab_state
        stored = ""
        if has_env_meta:
            m_meta = _re.search(
                r'"collab_state"\s*:\s*(\{.*?\})', text, _re.DOTALL
            )
            if m_meta:
                try:
                    state = json.loads(m_meta.group(1))
                    stored = state.get(key, "(未设置)")
                except json.JSONDecodeError:
                    stored = "(解析失败)"
        if not stored:
            stored = "(未设置)"
        return f"[mock:{PID}] 读取协作状态：{key}={stored}"

    # 默认原样回显
    return f"[mock:{PID}] 已处理你的请求：{text}"


def run_cli():
    prompt = sys.stdin.read()
    sys.stdout.write(make_reply(prompt) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    run_cli()
