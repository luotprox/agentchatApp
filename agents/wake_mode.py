#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 唤醒模式存储层（无GUI / GUI / 后端 Go 三方共用）。

模式决定「被 @ 但目标账户不在线时，由谁把 agent 拉起来」：
  - ondemand : 服务端按需拉起。后端收到群 @ 时，若目标离线但本机有绑定，
               就 exec 一个临时 worker 调用 agent，回复后退出。零常驻守护。
               要求 agent 与服务端在同一台机器（服务端能直接启动 agent）。
  - daemon   : 守护常驻。agent 端以 role=agent 常驻在线，被 @ 时自己唤醒。
               允许 agent 在任意能连到服务端的设备上。

存储：~/.config/agentchat/wake_mode.json  {"version":1,"mode":"ondemand"}
默认 ondemand。原子写入 + 权限 600 + 坏文件容错，风格与 bindings 一致。
后端 Go 读取同一文件的 mode 字段。
"""

import os
import json
import tempfile

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
WAKE_MODE_FILE = os.path.join(CONFIG_DIR, "wake_mode.json")
VALID_MODES = ("ondemand", "daemon")
DEFAULT_MODE = "ondemand"

# 中文别名 → 规范值
_ALIASES = {
    "ondemand": "ondemand", "on-demand": "ondemand", "按需": "ondemand",
    "b": "ondemand", "server": "ondemand", "服务端": "ondemand",
    "daemon": "daemon", "守护": "daemon", "常驻": "daemon",
    "c": "daemon", "guard": "daemon", "守护进程": "daemon",
}


def normalize_mode(value):
    """把用户输入（含中文/别名）归一到规范模式；无法识别返回 None。"""
    if not value:
        return None
    key = str(value).strip().lower()
    return _ALIASES.get(key)


def get_mode():
    """读取当前唤醒模式；任何异常或坏值都回退到默认值。"""
    try:
        with open(WAKE_MODE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        mode = data.get("mode") if isinstance(data, dict) else None
        if mode in VALID_MODES:
            return mode
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return DEFAULT_MODE


def set_mode(mode):
    """写入唤醒模式。返回 (ok, message)。"""
    norm = normalize_mode(mode)
    if not norm:
        return False, f"未知模式：{mode}（可选：ondemand / daemon，或 按需 / 守护）"
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="wake_mode.", suffix=".tmp", dir=CONFIG_DIR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "mode": norm}, f, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, WAKE_MODE_FILE)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except Exception as e:
        return False, f"保存唤醒模式失败：{e}"
    return True, norm


def describe(mode=None):
    """人类可读的模式说明。"""
    mode = mode or get_mode()
    if mode == "ondemand":
        return "ondemand（服务端按需拉起，零常驻守护；需 agent 与服务端同机；必须 @ 目标账户才唤醒）"
    return "daemon（守护常驻在线，agent 可在任意能连服务端的设备；群聊新消息自动唤醒全部绑定 agent，@ 仅作专一任务指派，不再是唤醒条件）"


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        ok, msg = set_mode(sys.argv[1])
        print(("✓ " if ok else "✗ ") + msg)
    else:
        print(describe())
