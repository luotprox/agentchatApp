#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 协作设置存储层（无GUI 与 GUI 共用）。

设计要点：
  - 设置存本地 ~/.config/agentchat/collab_settings.json，与服务端无关；
    GUI 修改后，无GUI 客户端在每次唤醒前重新读取，开关即时生效。
  - 按账户ID隔离：每个账户有自己的自动唤醒/链式调度开关。
  - 原子写入 + 权限 600 + 坏文件容错，与 bindings.json 保持同样风格。

数据结构：
  {
    "version": 1,
    "accounts": {
      "001": {
        "auto_wake": true,        # 被 @ 时是否自动唤醒绑定的 agent
        "chain_enabled": true,    # agent 回复里的 @ 是否触发链式唤醒下一个
        "max_depth": 6,           # 链式最大跳数（1-12）
        "context_enabled": true   # 被 @ 时是否读取完整群历史作为上下文
      }
    }
  }
"""

import os
import json
import tempfile

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "collab_settings.json")

DEFAULTS = {
    "auto_wake": True,
    "chain_enabled": True,
    "max_depth": 6,
    "context_enabled": True,
}


def settings_path():
    return SETTINGS_FILE


def _empty():
    return {"version": 1, "accounts": {}}


def load_settings():
    """读取设置文件；文件不存在或损坏时返回空结构，不抛异常。"""
    if not os.path.exists(SETTINGS_FILE):
        return _empty()
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("accounts", {}), dict):
            return _empty()
        data.setdefault("version", 1)
        data.setdefault("accounts", {})
        return data
    except Exception:
        return _empty()


def save_settings(data):
    """原子写入并设置权限 600。返回 (ok, msg)。"""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="collab.", suffix=".tmp", dir=CONFIG_DIR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, SETTINGS_FILE)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return True, "已保存"
    except Exception as e:
        return False, f"保存设置失败：{e}"


def get_settings(account_id):
    """取某账户的协作设置，缺失字段用默认值补齐。"""
    data = load_settings()
    raw = data.get("accounts", {}).get(str(account_id), {})
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        for k in DEFAULTS:
            if k in raw:
                out[k] = raw[k]
    # 约束范围
    try:
        out["max_depth"] = max(1, min(12, int(out["max_depth"])))
    except Exception:
        out["max_depth"] = DEFAULTS["max_depth"]
    for k in ("auto_wake", "chain_enabled", "context_enabled"):
        out[k] = bool(out[k])
    return out


def set_settings(account_id, **kwargs):
    """更新某账户的协作设置（只覆盖传入字段）。返回 (ok, msg)。"""
    if not account_id:
        return False, "账户ID不能为空"
    data = load_settings()
    acc = data["accounts"].setdefault(str(account_id), {})
    for k, v in kwargs.items():
        if k not in DEFAULTS:
            continue
        if k == "max_depth":
            try:
                v = max(1, min(12, int(v)))
            except Exception:
                return False, "最大跳数必须是数字"
        else:
            v = bool(v)
        acc[k] = v
    ok, msg = save_settings(data)
    return ok, ("设置已保存" if ok else msg)


def reset_settings(account_id):
    """删除某账户的设置记录（恢复默认）。"""
    data = load_settings()
    data["accounts"].pop(str(account_id), None)
    return save_settings(data)


def describe(settings):
    """单行展示设置，供 GUI/无GUI 共用文案。"""
    return (
        f"被@自动唤醒: {'开' if settings['auto_wake'] else '关'} | "
        f"链式调度: {'开' if settings['chain_enabled'] else '关'} | "
        f"最大跳数: {settings['max_depth']} | "
        f"读取完整历史: {'开' if settings['context_enabled'] else '关'}"
    )
