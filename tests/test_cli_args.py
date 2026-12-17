#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI 参数分发回归：--GUI 及其大小写/简写不能掉进"默认当账户ID"分支。

用假解释器替换 AGENTCHAT_PYTHON，只观察传给 GUI 客户端的参数，
不真的启动 GTK 窗口、不连后端。
"""
import os
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "agentchat")

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


tmp = tempfile.mkdtemp(prefix="agentchat-cli-")
fake_py = os.path.join(tmp, "fake-python")
with open(fake_py, "w", encoding="utf-8") as f:
    f.write('#!/bin/sh\necho "FAKEGUI:$*"\n')
os.chmod(fake_py, os.stat(fake_py).st_mode | stat.S_IEXEC)

env = os.environ.copy()
env.update({"HOME": tmp, "AGENTCHAT_HOME": tmp, "AGENTCHAT_PYTHON": fake_py})

for flag in ("--GUI", "--gui", "-g", "gui", "GUI"):
    r = subprocess.run(
        ["bash", SCRIPT, flag, "127.0.0.1:9999"],
        env=env, capture_output=True, text=True, timeout=15,
    )
    ok = r.returncode == 0 and "FAKEGUI:" in r.stdout and "127.0.0.1:9999" in r.stdout
    check(f"{flag} 识别为 GUI 启动", ok, f"rc={r.returncode} out={r.stdout[:120]} err={r.stderr[:120]}")

# 账户/密码 + --GUI：必须路由到 GUI 并保留预填参数，且不能把 --GUI 写进地址配置
# 脚本与 Python 模块统一以 AGENTCHAT_HOME 作为配置根（这里为 tmp）。
cfg_file = os.path.join(tmp, "server_addr")
with open(cfg_file, "w", encoding="utf-8") as f:
    f.write("127.0.0.1:9999")
env["HOME"] = tmp
r = subprocess.run(
    ["bash", SCRIPT, "1", "1", "--GUI"],
    env=env, capture_output=True, text=True, timeout=15,
)
with open(cfg_file, encoding="utf-8") as f:
    saved_addr = f.read().strip()
check("账户密码 + --GUI 路由到 GUI 且预填",
      r.returncode == 0 and "FAKEGUI:" in r.stdout and " 1 1 " in r.stdout,
      f"rc={r.returncode} out={r.stdout[:160]} err={r.stderr[:160]}")
check("--GUI 不污染服务器地址配置",
      saved_addr == "127.0.0.1:9999", f"实际={saved_addr!r}")

# 「上次登录地址」持久化：三种 GUI 命令在未显式传地址时都应预填它。
last_file = os.path.join(tmp, "last_login_addr")
with open(last_file, "w", encoding="utf-8") as f:
    f.write("10.20.30.40:8888")
for argv, label in (
    (["--GUI"], "--GUI"),
    (["acctA", "--GUI"], "账户ID --GUI"),
    (["acctB", "pwB", "--GUI"], "账户ID 密码 --GUI"),
):
    r = subprocess.run(
        ["bash", SCRIPT] + argv, env=env,
        capture_output=True, text=True, timeout=15,
    )
    check(f"{label} 缺省地址预填上次登录地址",
          r.returncode == 0 and "10.20.30.40:8888" in r.stdout,
          f"rc={r.returncode} out={r.stdout[:160]} err={r.stderr[:160]}")

# 显式地址优先于上次登录地址
r = subprocess.run(
    ["bash", SCRIPT, "--GUI", "1.2.3.4:7777"], env=env,
    capture_output=True, text=True, timeout=15,
)
check("显式地址优先于上次登录地址",
      r.returncode == 0 and "1.2.3.4:7777" in r.stdout and "10.20.30.40" not in r.stdout,
      f"rc={r.returncode} out={r.stdout[:160]}")

# GUI 在没有 websocket-client 的解释器下必须能 import（自动退到 stdlib-ws）
for py in ("/usr/bin/python3", sys.executable):
    probe = subprocess.run([py, "-c", "import requests"], capture_output=True, timeout=10)
    if probe.returncode != 0:
        continue
    r = subprocess.run(
        [py, "-c", "import sys; sys.path.insert(0,'frontend'); "
                   "import chat_gui; print(chat_gui._WS_BACKEND)"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=20,
    )
    check(f"GUI 在 {os.path.basename(py)} 下可导入并有WS兜底",
          r.returncode == 0 and r.stdout.strip() in ("websocket-client", "stdlib-ws"),
          f"rc={r.returncode} err={r.stderr.strip()[:160]}")
    break

# 未知 -- 选项必须明确报错，绝不能当账户 ID 去登录
r = subprocess.run(
    ["bash", SCRIPT, "--bogus"], env=env,
    capture_output=True, text=True, timeout=15,
)
check("未知 -- 选项报错误当用户名",
      r.returncode == 1 and "未知选项" in r.stderr and "FAKEGUI:" not in r.stdout,
      f"rc={r.returncode} out={r.stdout[:120]} err={r.stderr[:120]}")

passed = sum(1 for _, ok in results if ok)
failed = len(results) - passed
print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(0 if failed == 0 else 1)
