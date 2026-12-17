#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env_setup 单测：全部用注入 runner + 临时目录，不碰真实系统 Python / 网络 / venv。

覆盖：
  - os-release 解析与发行版家族映射（debian/redhat/arch/suse/alpine/unknown）
  - 各家族装包命令提示（含 gi/GTK4）
  - venv 路径推断（AGENTCHAT_VENV 覆盖 > AGENTCHAT_HOME/venv）
  - venv/ pip 命令拼装（--system-site-packages、--upgrade、-i 源）
  - PEP 668 检测（注入 runner 返回 true/false）
  - ensure_venv 幂等、失败提示
  - check_imports / missing_packages / gi_available
  - setup 编排（venv-only / 装依赖）
  - 入口接线：agentchat 不再硬编码 /home/ltx/langgraph_env，含 setup 子命令
"""
import os
import sys
import json
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


# 隔离配置目录（在 import 前设置，模块读取 CONFIG_DIR 用）
tmp = tempfile.mkdtemp(prefix="env_setup_test_")
os.environ["AGENTCHAT_HOME"] = tmp
os.environ.pop("AGENTCHAT_VENV", None)

import env_setup as e

# ---------- os-release 解析 ----------
osr = os.path.join(tmp, "os-release")
with open(osr, "w", encoding="utf-8") as f:
    f.write('ID=ubuntu\nID_LIKE="debian"\nPRETTY_NAME="Ubuntu 24.04"\nVERSION_ID="24.04"\n')
info = e.parse_os_release(osr)
check("os-release ID 解析", info["id"] == "ubuntu")
check("os-release ID_LIKE 解析", info["id_like"] == "debian")
check("os-release 去引号", info["pretty_name"] == "Ubuntu 24.04")

# ---------- 发行版家族映射 ----------
check("家族: ubuntu→debian", e.distro_family({"id": "ubuntu", "id_like": "debian"}) == "debian")
check("家族: pop→debian(id_like)", e.distro_family({"id": "pop", "id_like": "ubuntu debian"}) == "debian")
check("家族: fedora→redhat", e.distro_family({"id": "fedora", "id_like": ""}) == "redhat")
check("家族: rocky→redhat", e.distro_family({"id": "rocky", "id_like": "rhel fedora"}) == "redhat")
check("家族: manjaro→arch", e.distro_family({"id": "manjaro", "id_like": "arch"}) == "arch")
check("家族: opensuse→suse", e.distro_family({"id": "opensuse-leap", "id_like": "suse"}) == "suse")
check("家族: alpine", e.distro_family({"id": "alpine", "id_like": ""}) == "alpine")
check("家族: 未知", e.distro_family({"id": "weird", "id_like": ""}) == "unknown")

# ---------- 装包命令提示 ----------
h_deb = e.system_pkg_hint("debian")
check("debian venv 提示含 apt", "apt" in h_deb["venv"] and "python3-venv" in h_deb["venv"])
check("debian gi 提示含 gir1.2-gtk-4.0", "gir1.2-gtk-4.0" in h_deb["gi"])
check("redhat 提示含 dnf", "dnf" in e.system_pkg_hint("redhat")["venv"])
check("arch 提示含 pacman", "pacman" in e.system_pkg_hint("arch")["venv"])
check("suse 提示含 zypper", "zypper" in e.system_pkg_hint("suse")["venv"])
check("alpine 提示含 apk", "apk" in e.system_pkg_hint("alpine")["venv"])

# ---------- venv 路径推断 ----------
check("venv 目录 = AGENTCHAT_HOME/venv", e.venv_dir() == os.path.join(tmp, "venv"))
check("venv python 路径", e.venv_python() == os.path.join(tmp, "venv", "bin", "python3"))
os.environ["AGENTCHAT_VENV"] = os.path.join(tmp, "customvenv")
check("AGENTCHAT_VENV 覆盖", e.venv_dir() == os.path.join(tmp, "customvenv"))
os.environ.pop("AGENTCHAT_VENV")

# ---------- 命令拼装 ----------
cmd = e.build_venv_cmd("python3", "/tmp/v", True)
check("venv 命令含 -m venv", cmd[:3] == ["python3", "-m", "venv"])
check("venv 命令含 --system-site-packages", "--system-site-packages" in cmd)
check("venv 命令无 system-site-packages 变体",
      "--system-site-packages" not in e.build_venv_cmd("python3", "/tmp/v", False))
pipcmd = e.build_pip_cmd("/tmp/v/bin/python3", ["websocket-client"], upgrade=True, index_url="http://x")
check("pip 命令含 -m pip install", pipcmd[1:4] == ["-m", "pip", "install"])
check("pip 命令含 --upgrade", "--upgrade" in pipcmd)
check("pip 命令含 -i 源", "-i" in pipcmd and "http://x" in pipcmd)

# ---------- PEP 668 检测（注入 runner）----------
check("PEP668 检测 true", e.pep668_detected("py", runner=lambda a, **k: (0, "True\n", "")) is True)
check("PEP668 检测 false", e.pep668_detected("py", runner=lambda a, **k: (0, "False\n", "")) is False)
check("PEP668 检测坏输出容错", e.pep668_detected("py", runner=lambda a, **k: (1, "", "err")) is False)

# ---------- ensure_venv 幂等 + 失败提示 ----------
# 用一个假 venv：venv_exists 依赖 venv_python 可执行，构造一个可执行假文件
fake_dir = os.path.join(tmp, "venv")
os.makedirs(os.path.join(fake_dir, "bin"), exist_ok=True)
fake_py = os.path.join(fake_dir, "bin", "python3")
with open(fake_py, "w") as f:
    f.write("#!/bin/sh\n")
os.chmod(fake_py, 0o755)
calls = []
def runner_noop(argv, **k):
    calls.append(argv)
    return 0, "", ""
ok, msg = e.ensure_venv(runner=runner_noop)
check("ensure_venv 幂等(已存在跳过)", ok and "已存在" in msg)
check("ensure_venv 幂等不执行命令", len(calls) == 0)

# 移除假 venv，测建 venv 命令被调用
os.remove(fake_py)
calls.clear()
def runner_make(argv, **k):
    calls.append(argv)
    # 模拟 venv 创建：写出可执行 python3
    os.makedirs(os.path.join(fake_dir, "bin"), exist_ok=True)
    with open(fake_py, "w") as f:
        f.write("#!/bin/sh\n")
    os.chmod(fake_py, 0o755)
    return 0, "", ""
ok, msg = e.ensure_venv(base_python="python3", runner=runner_make)
check("ensure_venv 新建成功", ok and "已创建" in msg)
check("ensure_venv 调用 -m venv", len(calls) == 1 and calls[0][1:3] == ["-m", "venv"])

# ---------- check_imports / missing_packages / gi_available ----------
# 假 python：对特定 import 返回 0，其余返回 1
def runner_imports(argv, **k):
    code = argv[-1] if argv else ""
    if "import gi" in code:
        return (0, "ok\n", "")  # gi 可用
    if "import websocket" in code and "requests" not in code and "websockets" not in code:
        return (0, "", "")
    if "import requests" in code:
        return (1, "", "no module")  # requests 缺失
    if "import websockets" in code:
        return (0, "", "")
    if "import sysconfig" in code or "import sys" in code:
        return (1, "", "")
    return (0, "", "")

imports = e.check_imports(fake_py, runner=runner_imports)
check("check_imports websocket OK", imports["websocket"] is True)
check("check_imports requests 缺失", imports["requests"] is False)
missing = e.missing_packages(fake_py, runner=runner_imports)
check("missing_packages 含 requests", "requests" in missing and "websocket-client" not in missing)
check("gi_available 检测", e.gi_available(fake_py, runner=runner_imports) is True)

# ---------- setup 编排 ----------
calls2 = []
def runner_setup(argv, **k):
    calls2.append(argv)
    # venv 已存在（上面建的假 venv）
    if "-m" in argv and argv[argv.index("-m") + 1] == "pip":
        return 0, "ok", ""
    if "--version" in argv:
        return 0, "pip", ""
    return 0, "", ""
# venv-only 不应调用 pip
calls2.clear()
ok, msg = e.setup(venv_only=True, runner=runner_setup)
check("setup --venv-only 成功", ok and "已存在" in msg)
check("setup --venv-only 不装 pip 包", not any("-m" in a and "pip" in a for a in calls2))

# ---------- status 可 JSON 序列化 ----------
st = e.status(fake_py, runner=runner_imports, info={"id": "ubuntu", "id_like": "debian", "pretty_name": "", "version_id": ""})
try:
    json.dumps(st, ensure_ascii=False)
    ser_ok = True
except Exception:
    ser_ok = False
check("status 可 JSON 序列化", ser_ok)
check("status 家族正确", st["distro_family"] == "debian")
check("status 含 packages", st["packages"] == e.PACKAGES_ALL)

# ---------- 入口接线（静态）----------
agentchat_src = open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8").read()
check("入口无硬编码 langgraph_env python", "/home/ltx/langgraph_env/bin/python3" not in agentchat_src)
check("入口无硬编码 langgraph_env .env", "/home/ltx/langgraph_env/.env" not in agentchat_src)
check("入口调用 env_setup path", 'ENV_SETUP" path' in agentchat_src or 'env_setup.py path' in agentchat_src)
check("入口含 setup 子命令", "cmd_setup()" in agentchat_src and "setup)" in agentchat_src)
check("入口含 env-status 子命令", "cmd_env_status()" in agentchat_src and "env-status)" in agentchat_src)
check("requirements.txt 存在", os.path.exists(os.path.join(ROOT, "requirements.txt")))

failed = [n for n, ok in results if not ok]
print(f"\n总计 {len(results)} 项，失败 {len(failed)} 项")
sys.exit(1 if failed else 0)
