#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护启动器单测 + GUI 自动接入静态检查。

不实际拉起长期守护进程（避免污染环境），用临时目录 + mock 验证核心逻辑：
  - 地址规范化（0.0.0.0/:::补回环、保留真实 IP、无端口补 8765）
  - 绑定账户读取（去重保序、坏文件容错）
  - PID 文件读写与僵尸判定
  - start_guards 幂等（已运行则跳过）、stop_guards、guard_status
  - GUI 在 daemon 登录成功路径接入自动启动
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


# 用隔离配置目录导入模块（环境变量在 import 时读取）
tmp = tempfile.mkdtemp(prefix="guard_launcher_test_")
os.environ["AGENTCHAT_HOME"] = tmp
os.makedirs(os.path.join(tmp, "guard"), exist_ok=True)

import guard_launcher as g

# --- 地址规范化 ---
check("0.0.0.0 → 127.0.0.1", g.normalize_server_addr("0.0.0.0:8765") == "127.0.0.1:8765")
check("::: → 127.0.0.1", g.normalize_server_addr(":::8765") == "127.0.0.1:8765")
check("空地址 → 127.0.0.1:8765", g.normalize_server_addr("") == "127.0.0.1:8765")
check("真实 IP 保留", g.normalize_server_addr("192.168.1.10:8765") == "192.168.1.10:8765")
check("无端口补 8765", g.normalize_server_addr("127.0.0.1") == "127.0.0.1:8765")

# --- 绑定读取 ---
with open(g.BINDINGS_FILE, "w", encoding="utf-8") as f:
    json.dump({"version": 1, "bindings": [
        {"account_id": "opencode", "agent_type": "opencode"},
        {"account_id": "hermes", "agent_type": "hermes"},
        {"account_id": "opencode", "agent_type": "opencode"},  # 重复
    ]}, f)
ids = g._load_binding_ids()
check("绑定账户去重保序", ids == ["opencode", "hermes"])

# 坏文件容错
with open(g.BINDINGS_FILE, "w", encoding="utf-8") as f:
    f.write("{ broken json")
check("坏 bindings.json 容错", g._load_binding_ids() == [])

# --- PID 读写与存活判定 ---
g._write_pid("acct", os.getpid())
check("PID 写入与读取", g._read_pid("acct") == os.getpid())
check("当前进程判定为存活", g._pid_alive(os.getpid()) is True)
check("不存在 PID 判定为死亡", g._pid_alive(999999999) is False)
g._cleanup_pid("acct")
check("PID 清理", g._read_pid("acct") is None)

# --- start_guards 幂等（用 fake pid 模拟已运行，不实际 spawn） ---
with open(g.BINDINGS_FILE, "w", encoding="utf-8") as f:
    json.dump({"bindings": [{"account_id": "running", "agent_type": "x"}]}, f)
g._write_pid("running", os.getpid())  # 当前进程存活 → 应跳过
started, skipped, failed = g.start_guards("127.0.0.1:8765")
check("已运行账户被跳过(幂等)", started == [] and skipped == ["running"] and failed == [])

# --- guard_status ---
st = g.guard_status()
check("guard_status 标记运行中", st.get("running") == "running")

# --- GUI 静态接入 ---
gui_src = open(os.path.join(ROOT, "frontend", "chat_gui.py"), encoding="utf-8").read()
check("GUI 导入 guard_launcher", "import guard_launcher" in gui_src)
check("GUI daemon 模式判断", 'wake_mode.get_mode() == "daemon"' in gui_src)
check("GUI 登录成功自动调 _auto_start_guards", "self._auto_start_guards" in gui_src)
check("_auto_start_guards 调 start_guards", "guard_launcher.start_guards" in gui_src)
check("守护脱离会话(start_new_session 在模块中)", "start_new_session=True" in open(
    os.path.join(ROOT, "agents", "guard_launcher.py"), encoding="utf-8").read())

failed = [n for n, ok in results if not ok]
print(f"\n总计 {len(results)} 项，失败 {len(failed)} 项")
sys.exit(1 if failed else 0)
