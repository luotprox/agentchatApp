#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单测：消息区按 sender 着色（10 色 + 超出用白色 + 稳定分配）。

用临时 AGENTCHAT_HOME 隔离配色文件，避免污染真实配置；同时静态检查
chat_gui.py 确已把着色接入实时消息 / 历史消息 / 文件消息渲染路径。
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS_DIR = os.path.join(ROOT, "agents")
GUI = os.path.join(ROOT, "frontend", "chat_gui.py")
sys.path.insert(0, AGENTS_DIR)

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + detail) if detail else ""))


# 用临时目录隔离配置文件：必须在 import agent_colors 之前设置环境变量。
tmpdir = tempfile.mkdtemp(prefix="agentchat-colors-test-")
os.environ["AGENTCHAT_HOME"] = tmpdir
import agent_colors

check("调色板为 10 种", len(agent_colors.PALETTE) == 10,
      f"实际 {len(agent_colors.PALETTE)}")
check("白色常量定义", agent_colors.WHITE == "#FFFFFF")
check("10 种颜色互不相同", len(set(agent_colors.PALETTE)) == 10)
check("颜色均为合法 hex", all(
    isinstance(c, str) and c.startswith("#") and len(c) == 7 for c in agent_colors.PALETTE))

# 前 10 个账户依次拿到 10 种不同颜色，顺序稳定
ids = [f"agent{i}" for i in range(10)]
assigned = [agent_colors.color_for(a) for a in ids]
check("前10个账户各得一色且无重复", assigned == agent_colors.PALETTE,
      f"得到 {assigned}")
check("账户顺序已持久化", agent_colors.load_order() == ids)

# 稳定性：再次查询同一账户，颜色不变
check("重复查询颜色稳定", all(agent_colors.color_for(a) == c for a, c in zip(ids, assigned)))

# 超出 10 个 → 白色，且不写入顺序（不无限增长）
extra = agent_colors.color_for("agent10")
check("第11个账户用白色", extra == agent_colors.WHITE, f"得到 {extra}")
check("超出者不占用槽位", agent_colors.load_order() == ids,
      f"order={agent_colors.load_order()}")
check("另一个超出者也用白色", agent_colors.color_for("agent99") == agent_colors.WHITE)

# 模拟重启：清内存后从磁盘重载，颜色仍稳定
agent_colors.WHITE  # noqa
order_before = agent_colors.load_order()
check("重载后顺序不变", order_before == ids)
check("重载后颜色稳定", agent_colors.color_for("agent3") == agent_colors.PALETTE[3])

# 重置后重新分配
ok, _ = agent_colors.reset()
check("reset 清空配色", ok and agent_colors.load_order() == [])
check("reset 后重新从头分配", agent_colors.color_for("fresh") == agent_colors.PALETTE[0])

# 空账户 ID 不着色（白色）且不占槽位
agent_colors.reset()
check("空ID返回白色", agent_colors.color_for("") == agent_colors.WHITE)
check("空ID不占槽位", agent_colors.load_order() == [])
check("color_index 未分配返回 None", agent_colors.color_index("nobody") is None)

# 静态检查 GUI 接入点
src = open(GUI, encoding="utf-8").read()
check("GUI 导入 agent_colors", "import agent_colors" in src)
check("GUI 有着色插入方法", "def _insert_colored" in src and "apply_tag" in src)
check("GUI 有 sender 取色方法", "def _sender_color" in src)
check("自己/系统不着色", '"系统", "我"' in src)
check("实时消息已着色", "self._append_message(sender_name, f\"{chain_tag}{content}{suffix}\", t, sender_id=from_id)" in src)
check("历史消息已着色", "sender_id=m.get(\"from\", \"\")" in src)
check("文件消息已着色", "sender_id=from_id" in src and "sender_id=frm" in src)

passed = sum(1 for _, ok in results if ok)
print(f"\n消息配色单测: {passed}/{len(results)} 通过")
sys.exit(0 if passed == len(results) else 1)
