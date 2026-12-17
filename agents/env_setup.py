#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 运行环境自举 —— 自动建 venv + 装依赖，绕开 PEP 668。

背景（为什么必须建 venv）：
    Debian 12 / Ubuntu 23.04+ 给系统 Python 打了 PEP 668 标记
    (externally-managed-environment)，`pip install` 到系统环境会被拒绝。
    venv 内的 pip 不受该限制，所以本项目一律用项目级 venv 装依赖。

venv 位置（优先级从高到低）：
    1) 环境变量 AGENTCHAT_VENV
    2) <AGENTCHAT_HOME>/venv
    3) ~/.config/agentchat/venv

关键设计：
  - 用 `--system-site-packages` 建 venv：第三方 pip 包装在 venv 内，
    但系统包（GUI 需要的 PyGObject/gi、GTK4）仍可见。gi 无法用 pip 装，
    必须走系统包管理器，故让 venv 继承它。
  - 幂等：venv 已存在则不重建；依赖已满足则跳过安装。
  - 发行版识别：读 /etc/os-release，映射包家族，给出正确的装包命令提示。
  - 所有子进程调用都经过可注入的 runner，便于测试，不碰真实系统/网络。

CLI：
    python3 agents/env_setup.py status            查看环境状态（默认）
    python3 agents/env_setup.py setup             建 venv + 装依赖
    python3 agents/env_setup.py setup --upgrade   强制升级依赖到最新
    python3 agents/env_setup.py setup --venv-only 只建 venv 不装 pip 包
    python3 agents/env_setup.py path              打印 venv python 路径
    加 --json 输出机器可读 JSON。
"""

import os
import sys
import json
import subprocess

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")

# pip 依赖：core 为运行/GUI 必需，test 为跑测试所需（一并装，省心）。
PACKAGES_CORE = ["websocket-client", "requests"]
PACKAGES_TEST = ["websockets"]
PACKAGES_ALL = PACKAGES_CORE + PACKAGES_TEST

# 需要 import 名 -> pip 包名，用于"依赖完整性检查"
IMPORT_TO_PKG = {
    "websocket": "websocket-client",
    "requests": "requests",
    "websockets": "websockets",
}


# ---------- runner（可注入，便于测试） ----------
def _default_runner(argv, **kw):
    """执行 argv（list），返回 (returncode, stdout, stderr)。"""
    proc = subprocess.run(argv, capture_output=True, text=True, **kw)
    return proc.returncode, proc.stdout, proc.stderr


# ---------- 路径 ----------
def venv_dir():
    """返回 venv 目录绝对路径。"""
    override = os.environ.get("AGENTCHAT_VENV")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(CONFIG_DIR, "venv")


def venv_python():
    """返回 venv 内 python 解释器路径（Linux 固定 bin/python3）。"""
    return os.path.join(venv_dir(), "bin", "python3")


def venv_exists():
    return os.path.isfile(venv_python()) and os.access(venv_python(), os.X_OK)


# ---------- 发行版识别 ----------
def parse_os_release(path="/etc/os-release"):
    """解析 os-release，返回 {id, id_like, pretty_name, version_id}。"""
    out = {"id": "", "id_like": "", "pretty_name": "", "version_id": ""}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if k == "ID":
                    out["id"] = v.lower()
                elif k == "ID_LIKE":
                    out["id_like"] = v.lower()
                elif k == "PRETTY_NAME":
                    out["pretty_name"] = v
                elif k == "VERSION_ID":
                    out["version_id"] = v
    except OSError:
        pass
    return out


def distro_family(info=None):
    """把 os-release 信息映射为包家族：debian/redhat/arch/suse/alpine/unknown。"""
    info = info if info is not None else parse_os_release()
    ids = set(filter(None, [info.get("id", "")] + info.get("id_like", "").split()))
    if ids & {"debian", "ubuntu"}:
        return "debian"
    if ids & {"rhel", "fedora", "centos", "almalinux", "rocky"}:
        return "redhat"
    if ids & {"arch", "manjaro"}:
        return "arch"
    if ids & {"suse", "opensuse", "opensuse-leap", "sles"}:
        return "suse"
    if "alpine" in ids:
        return "alpine"
    return "unknown"


def system_pkg_hint(family=None):
    """返回该家族安装 python venv/pip 与 GTK4/gi 系统包的命令提示 dict。"""
    family = family or distro_family()
    hints = {
        "debian": {
            "venv": "sudo apt install python3-venv python3-pip",
            "gi": "sudo apt install python3-gi gir1.2-gtk-4.0",
        },
        "redhat": {
            "venv": "sudo dnf install python3-pip python3-virtualenv",
            "gi": "sudo dnf install python3-gobject gtk4",
        },
        "arch": {
            "venv": "sudo pacman -S python python-pip",
            "gi": "sudo pacman -S python-gobject gtk4",
        },
        "suse": {
            "venv": "sudo zypper install python3-pip python3-virtualenv",
            "gi": "sudo zypper install python3-gobject gtk4",
        },
        "alpine": {
            "venv": "sudo apk add py3-pip py3-virtualenv",
            "gi": "sudo apk add py3-gobject3 gtk4",
        },
        "unknown": {
            "venv": "请用你的发行版包管理器安装 python3 venv/pip 模块",
            "gi": "请用你的发行版包管理器安装 PyGObject(gi) 与 GTK4",
        },
    }
    return hints.get(family, hints["unknown"])


# ---------- PEP 668 ----------
def pep668_detected(base_python=sys.executable, runner=None):
    """检测系统 Python 是否带 externally-managed 标记（PEP 668）。

    venv 内的解释器不带该标记，因此传系统 python 检测。
    """
    runner = runner or _default_runner
    rc, out, _ = runner([base_python, "-c",
                         "import sysconfig,os;print(os.path.isfile(os.path.join(sysconfig.get_path('stdlib'),'EXTERNALLY-MANAGED')))"])
    if rc == 0:
        return out.strip().lower() == "true"
    # 兜底：直接找常见路径
    try:
        rc2, stdlib, _ = runner([base_python, "-c", "import sysconfig;print(sysconfig.get_path('stdlib'))"])
        if rc2 == 0 and stdlib.strip():
            return os.path.isfile(os.path.join(stdlib.strip(), "EXTERNALLY-MANAGED"))
    except Exception:
        pass
    return False


# ---------- 建 venv ----------
def build_venv_cmd(base_python, target, system_site_packages=True):
    """拼装 `python3 -m venv [--system-site-packages] <target>` 命令。"""
    argv = [base_python, "-m", "venv"]
    if system_site_packages:
        argv.append("--system-site-packages")
    argv.append(target)
    return argv


def ensure_venv(base_python=None, system_site_packages=True, runner=None):
    """幂等创建 venv。返回 (ok, message)。"""
    runner = runner or _default_runner
    base_python = base_python or sys.executable
    target = venv_dir()
    if venv_exists():
        return True, f"venv 已存在：{target}"
    parent = os.path.dirname(target)
    try:
        os.makedirs(parent, exist_ok=True)
    except OSError as e:
        return False, f"无法创建目录 {parent}：{e}"

    argv = build_venv_cmd(base_python, target, system_site_packages)
    rc, out, err = runner(argv)
    if rc != 0 or not venv_exists():
        hint = system_pkg_hint()
        detail = (err or out or "").strip()
        return False, (
            f"创建 venv 失败：{detail or ('退出码 ' + str(rc))}\n"
            f"  你的发行版可能需要先装 venv 模块：{hint['venv']}"
        )
    return True, f"已创建 venv：{target}（--system-site-packages，可继承系统 gi/GTK4）"


# ---------- 装依赖 ----------
def build_pip_cmd(venv_py, packages=None, upgrade=False, index_url=None):
    """拼装 `venv_python -m pip install [--upgrade] [-i url] pkg...` 命令。"""
    packages = packages if packages is not None else PACKAGES_ALL
    argv = [venv_py, "-m", "pip", "install"]
    if upgrade:
        argv.append("--upgrade")
    if index_url:
        argv += ["-i", index_url]
    argv += list(packages)
    return argv


def pip_available(venv_py=None, runner=None):
    """检查 venv 内 pip 是否可用。"""
    runner = runner or _default_runner
    py = venv_py or venv_python()
    rc, _, _ = runner([py, "-m", "pip", "--version"])
    return rc == 0


def pip_ensure(base_python=None, runner=None):
    """若 venv 内缺 pip，用 ensurepip 补装。返回 (ok, message)。"""
    runner = runner or _default_runner
    py = venv_python()
    if pip_available(py, runner):
        return True, "pip 已就绪"
    rc, out, err = runner([py, "-m", "ensurepip", "--upgrade"])
    if rc != 0:
        hint = system_pkg_hint()
        return False, (f"venv 内 pip 缺失且 ensurepip 失败：{(err or out or '').strip()}\n"
                       f"  可尝试：{hint['venv']}")
    return True, "已用 ensurepip 补装 pip"


def install_deps(upgrade=False, index_url=None, runner=None):
    """在 venv 内安装依赖。返回 (ok, message)。"""
    runner = runner or _default_runner
    if not venv_exists():
        return False, "venv 不存在，请先 setup --venv-only 或 setup"
    ok, msg = pip_ensure(runner=runner)
    if not ok:
        return False, msg
    argv = build_pip_cmd(venv_python(), PACKAGES_ALL, upgrade=upgrade, index_url=index_url)
    rc, out, err = runner(argv)
    if rc != 0:
        return False, f"pip 安装依赖失败：{(err or out or '').strip()}"
    return True, f"依赖已安装/更新：{', '.join(PACKAGES_ALL)}"


# ---------- 依赖完整性检查 ----------
def check_imports(venv_py=None, runner=None):
    """在 venv 内逐个 import 依赖，返回 {import名: bool}。"""
    runner = runner or _default_runner
    py = venv_py or venv_python()
    result = {}
    for mod in IMPORT_TO_PKG:
        rc, _, _ = runner([py, "-c", f"import {mod}"])
        result[mod] = (rc == 0)
    return result


def missing_packages(venv_py=None, runner=None):
    """返回缺失的 pip 包名列表。"""
    imports = check_imports(venv_py, runner)
    return sorted({pkg for mod, ok in imports.items() if not ok
                   for pkg in [IMPORT_TO_PKG[mod]]})


def gi_available(venv_py=None, runner=None):
    """检查 venv 是否能 import gi 与 Gtk 4.0（GUI 依赖，走系统包）。"""
    runner = runner or _default_runner
    py = venv_py or venv_python()
    code = ("import gi; gi.require_version('Gtk','4.0'); "
            "from gi.repository import Gtk; print('ok')")
    rc, out, _ = runner([py, "-c", code])
    return rc == 0 and "ok" in out


# ---------- 汇总状态 ----------
def status(venv_py=None, runner=None, info=None):
    """返回环境状态 dict（可 JSON 序列化）。"""
    runner = runner or _default_runner
    py = venv_py or venv_python()
    info = info if info is not None else parse_os_release()
    family = distro_family(info)
    imports = check_imports(py, runner) if venv_exists() else {}
    return {
        "venv_dir": venv_dir(),
        "venv_python": py,
        "venv_exists": venv_exists(),
        "pip_available": pip_available(py, runner) if venv_exists() else False,
        "imports": imports,
        "missing_packages": sorted({IMPORT_TO_PKG[m] for m, ok in imports.items() if not ok}),
        "gi_gtk4_available": gi_available(py, runner) if venv_exists() else False,
        "system_python": sys.executable,
        "pep668": pep668_detected(sys.executable, runner),
        "distro": info,
        "distro_family": family,
        "pkg_hint": system_pkg_hint(family),
        "packages": PACKAGES_ALL,
    }


def setup(base_python=None, upgrade=False, venv_only=False, index_url=None, runner=None):
    """完整自举：建 venv（+装依赖）。返回 (ok, message)。"""
    runner = runner or _default_runner
    base_python = base_python or sys.executable
    ok, msg = ensure_venv(base_python=base_python, runner=runner)
    if not ok:
        return False, msg
    parts = [msg]
    if not venv_only:
        ok2, msg2 = install_deps(upgrade=upgrade, index_url=index_url, runner=runner)
        parts.append(msg2)
        if not ok2:
            return False, "\n".join(parts)
    return True, "\n".join(parts)


# ---------- CLI ----------
def _print_status(st, as_json=False):
    if as_json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return
    print(f"发行版      : {st['distro'].get('pretty_name') or st['distro'].get('id') or '未知'} ({st['distro_family']})")
    print(f"系统 Python : {st['system_python']}")
    print(f"PEP 668     : {'是（系统 Python 受保护，必须用 venv）' if st['pep668'] else '否'}")
    print(f"venv 目录   : {st['venv_dir']}")
    print(f"venv Python : {st['venv_python']}")
    print(f"venv 状态   : {'已创建' if st['venv_exists'] else '未创建'}")
    print(f"pip         : {'可用' if st['pip_available'] else '不可用'}")
    if st["venv_exists"]:
        print("依赖检查    :")
        for mod, ok in st["imports"].items():
            pkg = IMPORT_TO_PKG[mod]
            print(f"  - {pkg:<18} {'OK' if ok else '缺失'}")
        print(f"gi/GTK4(GUI): {'可用' if st['gi_gtk4_available'] else '不可用（GUI 需要系统包）'}")
    if not st["gi_gtk4_available"]:
        print(f"  安装 gi/GTK4: {st['pkg_hint']['gi']}")
    if st["missing_packages"]:
        print(f"缺失依赖    : {', '.join(st['missing_packages'])}（运行 setup 安装）")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    cmd = argv[0] if argv else "status"
    rest = argv[1:]

    if cmd == "path":
        print(venv_python())
        return 0
    if cmd == "status":
        _print_status(status(), as_json)
        return 0
    if cmd == "setup":
        upgrade = "--upgrade" in rest
        venv_only = "--venv-only" in rest
        ok, msg = setup(upgrade=upgrade, venv_only=venv_only)
        print(("✓ " if ok else "✗ ") + msg)
        if ok:
            print("\n环境状态：")
            _print_status(status(), as_json)
        return 0 if ok else 1
    if cmd in ("-h", "--help"):
        print(__doc__)
        return 0
    print(f"未知命令：{cmd}（可选：status / setup / path）")
    return 2


if __name__ == "__main__":
    sys.exit(main())
