#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""静态检查：GUI / agent 客户端已接入私聊唤醒与私聊状态显示。

无 GTK 桌面会话时无法 import chat_gui，故读取源码做等价校验，
与 test_thinking_format.py / test_agent_colors.py 风格一致。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUI = os.path.join(ROOT, "frontend", "chat_gui.py")
CLIENT = os.path.join(ROOT, "agents", "agent_client.py")
gui_src = open(GUI, encoding="utf-8").read()
cli_src = open(CLIENT, encoding="utf-8").read()

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + detail) if detail else ""))


# agent 客户端：私聊唤醒闭环接入点
check("msg 分支触发私聊唤醒", "auto_wake_private_reply(from_id, content, t)" in cli_src)
check("防自环标记判断", 'pmsg_type != "agent_private_reply"' in cli_src)
check("私聊唤醒函数存在", "def auto_wake_private_reply" in cli_src)
check("私聊 worker 存在", "def _auto_wake_private_worker" in cli_src)
check("私聊历史拉取存在", "def _fetch_private_history" in cli_src)
check("私聊回复带防环标记", '"agent_private_reply"' in cli_src and "def send_private_message" in cli_src)
check("私聊状态上报存在", "def send_private_status" in cli_src)

# GUI：私聊状态会话 key 用对方账户
check("状态 key 支持私聊 from 回退", "if not group_id and agent_id:" in gui_src
      and "group_id = agent_id" in gui_src)
check("思考条会话 key 含私聊", "gid = self.current_session if self.current_session else \"\"" in gui_src)
check("私聊发给 agent 显示等待占位", "peer_is_agent" in gui_src)

passed = sum(1 for _, ok in results if ok)
print(f"\n私聊 GUI/客户端静态检查: {passed}/{len(results)} 通过")
sys.exit(0 if passed == len(results) else 1)
