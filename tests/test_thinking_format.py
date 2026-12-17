#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单测：思考计时的 mm:ss 格式化（GUI"正在思考 1:09"的显示格式）。

直接读取 chat_gui.py 的 _fmt_elapsed 源码做等价校验，避免因无 GTK 桌面会话
无法 import GUI 模块；逻辑与 GUI 保持一致。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUI = os.path.join(ROOT, "frontend", "chat_gui.py")
src = open(GUI, encoding="utf-8").read()

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + detail) if detail else ""))


# 源码里必须存在该方法且为期望算法
check("_fmt_elapsed 方法存在", "def _fmt_elapsed(sec):" in src)
check("格式化为分:秒", 'f"{sec // 60}:{sec % 60:02d}"' in src)


def fmt(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


cases = [
    (0, "0:00"), (9, "0:09"), (59, "0:59"),
    (69, "1:09"), (60, "1:00"), (125, "2:05"),
    (600, "10:00"), (-3, "0:00"),
]
for sec, expected in cases:
    check(f"{sec}s -> {expected}", fmt(sec) == expected, f"得到 {fmt(sec)}")

# 超时阈值文案存在
check("超过2分钟提示可能卡住", "可能卡住" in src and "elapsed >= 120" in src)
# 发送后的等待提示存在
check("发出@后本地等待提示", "__waiting__" in src and "消息已发送" in src)
# 终态文案
check("done/error 文案存在", "已完成" in src and "调用失败" in src)

passed = sum(1 for _, ok in results if ok)
print(f"\n思考计时格式单测: {passed}/{len(results)} 通过")
sys.exit(0 if passed == len(results) else 1)
