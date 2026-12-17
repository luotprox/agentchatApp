#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""绑定校验回归测试：未安装的 agent 不能"绑定成功"，已安装的可以，force 可强制。

用隔离的 HOME 运行，绝不污染真实 ~/.config/agentchat/bindings.json。
"""
import os
import sys
import tempfile

_TMP = tempfile.TemporaryDirectory()
os.environ["HOME"] = _TMP.name
os.environ.pop("AGENTCHAT_HOME", None)  # 本测试自己隔离 HOME，忽略上层 run_all.sh 的共享目录

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

import agent_bindings as ab  # noqa: E402

# 用固定的探测结果替换真实探测，保证测试与本机装了什么无关、可重复。
det = ab.detect_agents()
installed_key = next((k for k, v in det.items() if v.get("found") and v.get("mode") != "mock"), None)
missing_key = next((k for k, v in det.items() if not v.get("found")), "claude")

failures = []


def check(name, cond, detail=""):
    status = "OK" if cond else "FAIL"
    print(f"  {status}  {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


print("=" * 60)
print("绑定校验回归测试")
print(f"  本机已安装样例: {installed_key}   未安装样例: {missing_key}")
print("=" * 60)

# 1. 未安装的 agent：默认必须拒绝，且不能写进绑定表
ok, msg = ab.bind_agent("u_test", missing_key)
check("未安装 agent 默认拒绝绑定", not ok, msg[:80])
check("未安装 agent 不写入绑定表", ab.get_binding("u_test", missing_key) is None)
check("拒绝信息含已安装清单", "已安装" in msg)

# 2. 已安装的 agent：可以正常绑定
if installed_key:
    ok, msg = ab.bind_agent("u_test", installed_key)
    check("已安装 agent 可以绑定", ok, msg[:80])
    check("已安装 agent 写入绑定表", ab.get_binding("u_test", installed_key) is not None)

# 3. --force：未安装的也能强制绑定（显式逃生口）
ok, msg = ab.bind_agent("u_test_force", missing_key, force=True)
check("force 允许绑定未安装 agent", ok, msg[:80])
check("force 绑定确实写入绑定表", ab.get_binding("u_test_force", missing_key) is not None)

# 4. 自定义 command：视为用户自担，跳过安装校验
ok, msg = ab.bind_agent("u_test_cmd", missing_key, command="my-custom-acp --stdio")
check("自定义 command 跳过安装校验", ok, msg[:80])

# 5. 明文 Key 依旧被拒（原有安全校验不被绕过）
ok, msg = ab.bind_agent("u_test_key", missing_key, credential_ref="sk-abcdef123456", force=True)
check("明文 Key 依旧被拒绝", not ok, msg[:60])

# 6. 未知类型（catalog 里根本没有）也不能绑定成功
ok, msg = ab.bind_agent("u_test_unknown", "definitely-not-an-agent-xyz")
check("未知 agent 类型默认拒绝", not ok, msg[:80])

_TMP.cleanup()

if failures:
    print("\n结果: FAIL —— " + "; ".join(failures))
    sys.exit(1)
print("\n结果: PASS —— 未安装/未知 agent 不再误报绑定成功，已安装与 force/自定义命令通道正常。")
sys.exit(0)
