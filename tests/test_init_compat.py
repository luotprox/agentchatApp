#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""④ init 系统兼容：探测 / linger / 非 systemd 安装回退（不碰真实 init）。"""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")
TMP = tempfile.mkdtemp(prefix="agentchat-init-")
os.environ["AGENTCHAT_HOME"] = TMP
sys.path.insert(0, AGENTS)

import init_compat  # noqa: E402
import service_installer as s  # noqa: E402

PASSED = []


def check(name, cond):
    if not cond:
        raise AssertionError(name)
    PASSED.append(name)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


# --- 探测 ---
proc = write(os.path.join(TMP, "pid1"), "systemd\n")
check("systemd 运行中", init_compat.detect_init(
    which=lambda n: None, proc_comm_path=proc,
    systemd_path=os.path.join(TMP, "systemd-run"))["name"] == "systemd")
os.makedirs(os.path.join(TMP, "systemd-run"), exist_ok=True)
check("systemd 目录优先", init_compat.detect_init(
    which=lambda n: None, proc_comm_path=proc,
    systemd_path=os.path.join(TMP, "systemd-run"))["running"] is True)
check("OpenRC 探测", init_compat.detect_init(
    which=lambda n: "/usr/bin/rc-service" if n == "rc-service" else None,
    proc_comm_path=os.path.join(TMP, "missing-pid1"),
    systemd_path=os.path.join(TMP, "missing-systemd"))["name"] == "openrc")
runit_dir = os.path.dirname(write(os.path.join(TMP, "runit-flag", "placeholder"), "x"))
check("runit 探测", init_compat.detect_init(
    which=lambda n: "/usr/bin/sv" if n == "sv" else None,
    proc_comm_path=os.path.join(TMP, "missing-pid1"),
    systemd_path=os.path.join(TMP, "missing-systemd"),
    runit_paths=[runit_dir],
)["name"] == "runit")
check("未知 init", init_compat.detect_init(
    which=lambda n: None, proc_comm_path=os.path.join(TMP, "missing-pid1"),
    systemd_path=os.path.join(TMP, "missing-systemd"))["name"] == "unknown")

# --- systemd 用户态 / linger ---
def fake_runner(cmd, timeout=10):
    if cmd[:2] == ["systemctl", "--user"]:
        return 0, ""
    if "show-user" in cmd:
        return 0, "Linger=no"
    if "enable-linger" in cmd or "disable-linger" in cmd:
        return 0, ""
    return 1, "unknown"

status = init_compat.systemd_user_status(fake_runner)
check("用户 bus 可用", status["bus_ok"] is True)
check("linger 解析为 no", status["linger"] == "no")
diag = init_compat.diagnose(
    init={"name": "systemd", "running": True, "detail": "test"},
    user_status=status, runner=fake_runner)
check("diagnose 提示 linger 风险", any("linger" in w for w in diag["warnings"]))
ok, msg = init_compat.set_linger(True, fake_runner)
check("enable-linger 调用成功", ok and "linger" in msg)

# --- ExecStart 解析与脚本生成 ---
unit = """[Unit]
Description=test

[Service]
ExecStart=/usr/bin/python3 /opt/agentchat/agent_client.py %i "" 127.0.0.1:8765
Restart=always

[Install]
WantedBy=multi-user.target
"""
check("解析 ExecStart", "%i" in init_compat.exec_start_from_unit(unit))
target = os.path.join(TMP, "init-root")
gen = init_compat.generate_launch_scripts(
    unit, "agentchat-guard@.service", ["001", "abc.def"], target_root=target)
check("生成脚本文件", len(gen["files"]) == 6 and all(os.path.isfile(p) for p in gen["files"]))
launch_001 = os.path.join(target, "launch", "agentchat-guard-001.sh")
with open(launch_001, encoding="utf-8") as f:
    launch_text = f.read()
check("%i 被账户替换", "agent_client.py 001" in launch_text and "%i" not in launch_text)
check("launch 用 exec", launch_text.startswith("#!/bin/sh") and "\nexec " in launch_text)
openrc = os.path.join(target, "openrc", "agentchat-guard-abc.def")
check("OpenRC 脚本存在", os.path.isfile(openrc))
with open(openrc, encoding="utf-8") as f:
    openrc_text = f.read()
launch_abcdef = os.path.join(target, "launch", "agentchat-guard-abc.def.sh")
check("OpenRC 指向 launch 脚本", "command=" in openrc_text and launch_abcdef in openrc_text)
check("runit run 脚本存在", os.path.isfile(os.path.join(target, "runit", "agentchat-guard-001", "run")))
check("提示包含 rc-update", any("rc-update" in h for h in gen["hints"]))

# --- service_installer 非 systemd 分支 ---
unit_ok = unit
fake_init = {"name": "openrc", "running": True, "detail": "测试用 OpenRC"}
ok, notes = s.install_service("agentchat-guard@.service", unit_ok, scope="user",
                              init=fake_init, instances=["001"])
check("非 systemd 安装成功", ok is True)
check("提示不写 systemd unit", any("不写 systemd unit" in n for n in notes))
installed = s.load_installed()
check("清单标记非 systemd", installed.get("mode") == "non-systemd" and installed.get("init") == "openrc")
check("未写 systemd 用户目录",
      not os.path.exists(os.path.join(os.path.expanduser("~/.config/systemd/user"),
                                      "agentchat-guard@.service")))
check("生成文件落在配置目录", all(p.startswith(os.path.join(TMP, "init")) for p in installed["files"]))

ok2, notes2 = s.uninstall_service()
check("非 systemd 卸载成功", ok2 is True)
check("卸载删除生成文件", not any(os.path.exists(p) for p in installed["files"]))
check("卸载清除清单", not os.path.exists(s.INSTALLED_FILE))

# --- 终端帮助接线 ---
with open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8") as f:
    script = f.read()
check("帮助含 service init", "service status|init" in script)
check("帮助含 service linger", "service linger on|off|status" in script)

print(f"init 兼容：{len(PASSED)} 项通过")
