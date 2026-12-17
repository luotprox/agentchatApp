#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""唤醒模式配置测试：读写、别名归一、坏文件容错、默认值。隔离 HOME 不污染真实配置。"""
import os
import sys
import tempfile
import importlib

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJ, "agents"))

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name)


def main():
    tmp = tempfile.mkdtemp(prefix="wakemode_")
    import wake_mode
    wake_mode.CONFIG_DIR = tmp
    wake_mode.WAKE_MODE_FILE = os.path.join(tmp, "wake_mode.json")

    # 默认 ondemand
    check("默认 mode=ondemand", wake_mode.get_mode() == "ondemand")

    # 别名归一
    check("别名 守护→daemon", wake_mode.normalize_mode("守护") == "daemon")
    check("别名 c→daemon", wake_mode.normalize_mode("c") == "daemon")
    check("别名 按需→ondemand", wake_mode.normalize_mode("按需") == "ondemand")
    check("别名 daemon→daemon", wake_mode.normalize_mode("Daemon") == "daemon")
    check("未知别名→None", wake_mode.normalize_mode("xyz") is None)

    # 写入/读取
    ok, msg = wake_mode.set_mode("daemon")
    check("set_mode 成功", ok and msg == "daemon")
    check("读回 daemon", wake_mode.get_mode() == "daemon")
    ok, msg = wake_mode.set_mode("按需")
    check("set_mode 中文别名成功", ok and msg == "ondemand")
    check("读回 ondemand", wake_mode.get_mode() == "ondemand")

    # 坏文件容错
    with open(wake_mode.WAKE_MODE_FILE, "w", encoding="utf-8") as f:
        f.write("{bad json")
    check("坏文件回退默认", wake_mode.get_mode() == "ondemand")

    # 非法值容错
    import json
    with open(wake_mode.WAKE_MODE_FILE, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "mode": "weird"}, f)
    check("非法 mode 回退默认", wake_mode.get_mode() == "ondemand")

    # describe 文案
    check("describe 含按需说明", "按需" in wake_mode.describe("ondemand"))
    check("describe 含守护说明", "守护" in wake_mode.describe("daemon"))

    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    print(f"\n唤醒模式配置: {passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
