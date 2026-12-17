#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 消息配色（GUI 消息区按发送者着色）。

背景：消息区字体原本全是白色，多个 agent 接力回复时无法区分谁是谁。
本模块为每个账户 ID 分配一个稳定的颜色，GUI 用它给该账户发出的消息着色。

规则（对应用户需求）：
  - 调色板固定 10 种颜色；
  - 按「首次出现顺序」给前 10 个账户各分配一种颜色，先到先得；
  - 第 11 个及以后的账户使用白色（WHITE）；
  - 一旦分配就持久化，进程重启后同一账户仍是同一颜色。

存储：~/.config/agentchat/agent_colors.json
  {"version":1, "order":["opencode","codex",...]}
仅保存账户 ID 引用顺序，不存其它数据。支持 AGENTCHAT_HOME 覆盖（测试用）。

CLI：
  python3 agents/agent_colors.py            # 查看当前配色表
  python3 agents/agent_colors.py id1 id2    # 预注册账户并列出其颜色
  python3 agents/agent_colors.py reset      # 清空配色表（下次出现重新分配）
"""

import os
import json
import tempfile

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
COLORS_FILE = os.path.join(CONFIG_DIR, "agent_colors.json")

COLOR_COUNT = 10

# 10 种高对比度颜色，针对深色消息背景挑选，彼此色相分散便于辨认。
PALETTE = [
    "#FF6B6B",  # 珊瑚红
    "#4ECDC4",  # 青绿
    "#FFD166",  # 金黄
    "#9B5DE5",  # 亮紫
    "#06D6A0",  # 薄荷绿
    "#4D96FF",  # 亮蓝
    "#F15BB5",  # 玫红
    "#F4A261",  # 暖橙
    "#A3E635",  # 青柠
    "#C77DFF",  # 浅紫
]

# 超出 10 个的账户使用白色（用户指定）。
WHITE = "#FFFFFF"


def load_order():
    """读取已分配颜色的账户顺序；坏文件/缺文件均返回空列表。"""
    try:
        with open(COLORS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        order = data.get("order") if isinstance(data, dict) else None
        if isinstance(order, list):
            return [str(x) for x in order if str(x)]
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return []


def save_order(order):
    """原子写入账户顺序；返回 (ok, message)。"""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="agent_colors.", suffix=".tmp", dir=CONFIG_DIR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "order": list(order)}, f,
                          ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, COLORS_FILE)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except Exception as e:
        return False, f"保存配色表失败：{e}"
    return True, "ok"


def color_for(agent_id):
    """
    返回账户对应的颜色（十六进制字符串）。

    新账户按首次出现顺序占用一个调色板槽位；前 10 个有色，
    第 11 个及以后返回 WHITE。已分配的账户始终返回同一颜色。
    空账户 ID 直接返回 WHITE（不占用槽位）。
    """
    if not agent_id:
        return WHITE
    agent_id = str(agent_id)
    order = load_order()
    if agent_id not in order:
        if len(order) >= COLOR_COUNT:
            return WHITE  # 超出 10 种，用白色，且不写入顺序（避免无限增长）
        order.append(agent_id)
        save_order(order)
    idx = order.index(agent_id)
    if idx >= COLOR_COUNT:
        return WHITE
    return PALETTE[idx]


def color_index(agent_id):
    """返回账户在调色板中的槽位下标（0-9），未分配或超出返回 None。"""
    if not agent_id:
        return None
    try:
        idx = load_order().index(str(agent_id))
    except ValueError:
        return None
    return idx if idx < COLOR_COUNT else None


def reset():
    """清空配色表；返回 (ok, message)。"""
    try:
        if os.path.exists(COLORS_FILE):
            os.unlink(COLORS_FILE)
    except OSError as e:
        return False, f"清空配色表失败：{e}"
    return True, "ok"


def describe():
    """人类可读的当前配色表。"""
    order = load_order()
    if not order:
        return "（暂无配色记录，账户首次发言时按出现顺序自动分配）"
    lines = []
    for i, aid in enumerate(order):
        color = PALETTE[i] if i < COLOR_COUNT else WHITE
        lines.append(f"  {i + 1:>2}. {aid:<20} {color}")
    if len(order) >= COLOR_COUNT:
        lines.append(f"  第 {COLOR_COUNT + 1} 个及以后的账户：白色 {WHITE}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    if args == ["reset"]:
        ok, msg = reset()
        print(("✓ " if ok else "✗ ") + msg)
    else:
        for aid in args:
            color_for(aid)
        print(describe())
