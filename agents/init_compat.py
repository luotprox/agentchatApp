#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Linux init 系统兼容层（systemd / OpenRC / runit / sysvinit）。

daemon 模式的"开机自启 + 崩溃重启"在不同 init 上完全不是一回事：
  - systemd 用户级：需要 user bus，且要 linger 才能跨用户注销存活；
  - OpenRC/Alpine/Gentoo：不认识 systemd user unit，要用 /etc/init.d + rc-update；
  - runit：用 service directory 的 run 脚本；
  - 老 sysvinit/未知 init：只能给一个可托管启动脚本。

本模块只做标准库探测、诊断与本地脚本生成：
  * 不往 /etc 写任何东西；
  * 不下载、不执行远程脚本；
  * 生成物只落在 ~/.config/agentchat/init/，由用户决定如何启用。
"""

import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import agent_bindings  # noqa: E402

INIT_DIR = os.path.join(agent_bindings.CONFIG_DIR, "init")


def current_user():
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        return os.environ.get("USER") or ""


def detect_init(which=None, proc_comm_path="/proc/1/comm",
                systemd_path="/run/systemd/system", runit_paths=("/run/runit", "/etc/runit"),
                environ=None):
    """探测当前 init，返回 {name, running, detail}。"""
    which = which or shutil.which
    environ = environ if environ is not None else os.environ
    running_systemd = os.path.isdir(systemd_path)
    pid1 = ""
    try:
        with open(proc_comm_path, "r", encoding="utf-8") as f:
            pid1 = f.read().strip().lower()
    except OSError:
        pass

    if running_systemd:
        return {"name": "systemd", "running": True, "detail": "systemd 正在运行"}
    if pid1 == "systemd":
        return {"name": "systemd", "running": True, "detail": "PID 1 是 systemd"}
    if which("rc-service") or which("rc-update") or pid1 in ("openrc", "init"):
        # Alpine/Gentoo 的 PID1 常叫 init，但配套 rc-* 才是 OpenRC 的标志。
        if which("rc-service") or which("rc-update"):
            return {"name": "openrc", "running": True, "detail": "检测到 OpenRC"}
    if which("sv") and any(os.path.isdir(p) for p in runit_paths):
        return {"name": "runit", "running": True, "detail": "检测到 runit"}
    if which("systemctl"):
        return {"name": "systemd", "running": False,
                "detail": "装有 systemctl 但 systemd 未作为 PID1 运行"}
    if which("service"):
        return {"name": "sysvinit", "running": True, "detail": "检测到 SysV init"}
    return {"name": "unknown", "running": False, "detail": "未识别 init 系统"}


def _run(cmd, runner=None, timeout=10):
    if runner is not None:
        return runner(cmd, timeout=timeout)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.returncode, (r.stdout or r.stderr).strip())
    except FileNotFoundError:
        return (127, "命令不存在")
    except subprocess.TimeoutExpired:
        return (124, "命令超时")


def systemd_user_status(runner=None):
    """返回 systemd 用户级 bus 与 linger 状态（全部只读）。"""
    user = current_user()
    out = {"user": user, "bus_ok": False, "bus_detail": "", "linger": "unknown"}
    if not user:
        out["bus_detail"] = "无法确定当前用户"
        return out

    rc, text = _run(["systemctl", "--user", "show-environment"], runner)
    out["bus_ok"] = rc == 0
    out["bus_detail"] = text if rc != 0 else "用户级 systemd 可用"

    rc, text = _run(["loginctl", "show-user", user, "-p", "Linger"], runner)
    if rc == 0:
        m = re.search(r"Linger=(yes|no)", text, re.I)
        out["linger"] = m.group(1).lower() if m else "unknown"
    elif rc == 127:
        out["linger"] = "unavailable"
    return out


def set_linger(enable=True, runner=None):
    """开启/关闭用户 linger：让 systemd --user 在用户注销后继续存活。"""
    user = current_user()
    if not user:
        return False, "无法确定当前用户"
    action = "enable-linger" if enable else "disable-linger"
    rc, text = _run(["loginctl", action, user], runner)
    if rc == 0:
        return True, f"已{'开启' if enable else '关闭'} {user} 的 linger"
    return False, text or f"loginctl {action} 失败（退出码 {rc}）"


def diagnose(init=None, user_status=None, runner=None):
    """返回 {init, user, warnings, hints}，供 service status / 安装提示复用。"""
    init = init or detect_init()
    user_status = user_status if user_status is not None else systemd_user_status(runner)
    warnings = []
    hints = []

    if init["name"] == "systemd":
        if not init.get("running"):
            warnings.append("systemd 未作为 PID 1 运行，systemd 服务定义不会生效。")
            hints.append("请改用 init 兼容启动脚本（service install 会自动生成）。")
        if user_status.get("bus_ok") is False and init.get("running"):
            warnings.append("用户级 systemd 未连接：用户服务无法启动。")
            hints.append("检查 XDG_RUNTIME_DIR / 登录会话，或用系统级 scope 安装。")
        linger = user_status.get("linger")
        if linger == "no":
            warnings.append("当前用户未开启 linger：注销后守护进程会被 systemd 停止。")
            hints.append("执行 agentchat service linger on（若权限不足请联系管理员）。")
        elif linger == "unavailable":
            hints.append("未找到 loginctl，无法判断注销后是否存活。")
    elif init["name"] == "openrc":
        warnings.append("OpenRC 不识别 systemd 用户单元；service install 会生成 init 脚本。")
        hints.append("启用示例：sudo rc-update add <脚本名> default && sudo rc-service <脚本名> start")
    elif init["name"] == "runit":
        warnings.append("runit 使用 service directory，不使用 systemd 单元。")
        hints.append("启用示例：把生成的 run 目录链接到 /service/ 或 $_runit_service_dir。")
    else:
        warnings.append("未识别 init（或仅 SysV）：无法提供开机自启，只能生成可托管启动脚本。")
        hints.append("请让本机 init/进程管理器托管 ~/.config/agentchat/init/ 下生成的脚本。")

    return {"init": init, "user": user_status, "warnings": warnings, "hints": hints}


def _safe_name(value):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("._") or "default"


def exec_start_from_unit(text):
    """从渲染后的 systemd unit 里取 ExecStart（只支持单行，够模板用）。"""
    in_service = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("["):
            in_service = line.lower() == "[service]"
            continue
        if in_service and line.startswith("ExecStart="):
            value = line.split("=", 1)[1].strip()
            if value and not value.startswith("-"):
                return value
            if value.startswith("-"):
                return value[1:].strip()
    return ""


def _expand_specifiers(value, account="", user=None, home=None):
    user = user or current_user()
    home = home or os.path.expanduser("~")
    return (value.replace("%%", "%")
                 .replace("%i", _safe_name(account) if account else "")
                 .replace("%u", user)
                 .replace("%h", shlex.quote(home)))


def generate_launch_scripts(unit_text, name, accounts=None, target_root=None,
                            user=None, home=None):
    """为非 systemd init 生成启动脚本/服务脚本，返回写入文件列表。

    只写 ~/.config/agentchat/init/，不碰 /etc，也不自动启用。
    """
    exec_start = exec_start_from_unit(unit_text)
    if not exec_start:
        return {"files": [], "hints": [], "accounts": [],
                "error": "unit 中没有可解析的 ExecStart=，无法生成启动脚本"}

    target_root = target_root or INIT_DIR
    base = _safe_name((name or "agentchat-guard").replace(".service", "").replace("@", ""))
    accounts = list(accounts or [""])
    written = []
    for account in accounts:
        suffix = "-" + _safe_name(account) if account else ""
        cmd = _expand_specifiers(exec_start, account, user, home)
        launch_dir = os.path.join(target_root, "launch")
        os.makedirs(launch_dir, exist_ok=True)
        launch = os.path.join(launch_dir, base + suffix + ".sh")
        with open(launch, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n# Generated by AgentChat. 非 systemd init 的启动入口。\n")
            f.write(f"exec {cmd}\n")
        os.chmod(launch, 0o755)
        written.append(launch)

        openrc_dir = os.path.join(target_root, "openrc")
        os.makedirs(openrc_dir, exist_ok=True)
        openrc = os.path.join(openrc_dir, base + suffix)
        svc_name = _safe_name(base + suffix)
        with open(openrc, "w", encoding="utf-8") as f:
            f.write("#!/sbin/openrc-run\n")
            f.write(f'name="{svc_name}"\n')
            f.write(f'description="AgentChat daemon {account or "default"}"\n')
            f.write(f"command={shlex.quote(launch)}\n")
            f.write("depend() {\n  need net\n}\n")
        os.chmod(openrc, 0o755)
        written.append(openrc)

        runit_dir = os.path.join(target_root, "runit", base + suffix)
        os.makedirs(runit_dir, exist_ok=True)
        run = os.path.join(runit_dir, "run")
        with open(run, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
            f.write(f"exec {cmd}\n")
        os.chmod(run, 0o755)
        written.append(run)

    hints = [
        "OpenRC：sudo cp " + os.path.join(target_root, "openrc", base + "-<账户>") +
        " /etc/init.d/ && sudo rc-update add " + base + "-<账户> default",
        "runit：把 " + os.path.join(target_root, "runit", base + "-<账户>") +
        " 链接到服务目录（如 /service/" + base + "-<账户>" + "）",
        "其它 init：用 " + os.path.join(target_root, "launch", base + "-<账户>.sh") +
        " 作为被托管的启动命令",
    ]
    return {"files": written, "hints": hints, "accounts": accounts}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    info = diagnose()
    if cmd == "status":
        print(f"init: {info['init']['name']}（{info['init']['detail']}）")
        for w in info["warnings"]:
            print("⚠ " + w)
        for h in info["hints"]:
            print("  " + h)
        print("用户级 systemd: " + json.dumps(info["user"], ensure_ascii=False))
        return 0
    print("用法：python3 agents/init_compat.py status")
    return 2


if __name__ == "__main__":
    import json
    sys.exit(main())
