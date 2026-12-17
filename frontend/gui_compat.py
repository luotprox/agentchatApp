#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 图形环境预检与诊断 —— 解决跨 Linux 发行版的 GUI 兼容性问题。

背景：GUI 依赖 GTK4 与中文字体，这些是系统包、pip 装不了，且各发行版
包名不同、最小安装常缺中文字体。若直接 import gi，缺依赖时只会抛
ModuleNotFoundError 堆栈，用户不知道该装什么。本模块在 gi import 之前
运行，给出「缺什么 / 你的发行版该装什么命令」的清晰诊断。

覆盖三个兼容点：
  1) gi / GTK4 是否可用，版本是否过低（需要 >= 4.0）
  2) CJK 中文字体是否安装（fc-list :lang=zh）
  3) 显示会话类型（Wayland / X11）与中文输入法提示

设计约束：
  - 本模块**不 import gi**（gi 缺失时正是要诊断的场景），只用标准库。
  - 发行版识别复用 agents/env_setup.py（同样只用标准库）。
  - 所有外部命令经可注入 runner，便于测试，不依赖真实 fc-list/gi。
"""

import os
import sys
import subprocess

# 让本模块既能被 frontend 也能被测试直接导入
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (os.path.join(_ROOT, "agents"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_GTK_MAJOR = 4

# 各发行版需要的 GUI 系统包（gi/GTK4 + 中文字体），按包家族分组
_GUI_PKGS = {
    "debian": {
        "gtk": "sudo apt install python3-gi gir1.2-gtk-4.0",
        "font": "sudo apt install fonts-noto-cjk",
        "imap": "sudo apt install fcitx5-chinese-addons",
    },
    "redhat": {
        "gtk": "sudo dnf install python3-gobject gtk4",
        "font": "sudo dnf install google-noto-sans-cjk-fonts",
        "imap": "sudo dnf install fcitx5-chinese-addons",
    },
    "arch": {
        "gtk": "sudo pacman -S python-gobject gtk4",
        "font": "sudo pacman -S noto-fonts-cjk",
        "imap": "sudo pacman -S fcitx5-chinese-addons",
    },
    "suse": {
        "gtk": "sudo zypper install python3-gobject gtk4",
        "font": "sudo zypper install noto-sans-cjk-fonts",
        "imap": "sudo zypper install fcitx5-chinese-addons",
    },
    "alpine": {
        "gtk": "sudo apk add py3-gobject3 gtk4",
        "font": "sudo apk add font-noto-cjk",
        "imap": "sudo apk add fcitx5-chinese-addons",
    },
    "unknown": {
        "gtk": "请用包管理器安装 PyGObject(gi) 与 GTK4",
        "font": "请用包管理器安装中文字体（如 Noto Sans CJK）",
        "imap": "请用包管理器安装中文输入法（如 fcitx5）",
    },
}


def _default_runner(argv, **kw):
    proc = subprocess.run(argv, capture_output=True, text=True, **kw)
    return proc.returncode, proc.stdout, proc.stderr


def _distro_family():
    """复用 env_setup 的发行版识别，失败回退 unknown。"""
    try:
        import env_setup
        return env_setup.distro_family()
    except Exception:
        return "unknown"


def gui_pkg_hint(family=None):
    family = family or _distro_family()
    return _GUI_PKGS.get(family, _GUI_PKGS["unknown"])


def gi_available(runner=None):
    """检查当前解释器能否 import gi（只探测，不 require 具体版本）。"""
    runner = runner or _default_runner
    rc, _, _ = runner([sys.executable, "-c", "import gi"])
    return rc == 0


def gtk4_available(runner=None):
    """检查 gi.require_version('Gtk','4.0') 是否可用。"""
    runner = runner or _default_runner
    code = "import gi; gi.require_version('Gtk','4.0')"
    rc, _, _ = runner([sys.executable, "-c", code])
    return rc == 0


def gtk_version(runner=None):
    """返回 (major, minor, micro) 或 None（gi/GTK4 不可用时）。"""
    runner = runner or _default_runner
    code = ("import gi; gi.require_version('Gtk','4.0'); "
            "from gi.repository import Gtk; "
            "print(Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version())")
    rc, out, _ = runner([sys.executable, "-c", code])
    if rc == 0:
        parts = out.split()
        if len(parts) >= 3:
            try:
                return tuple(int(x) for x in parts[:3])
            except ValueError:
                pass
    return None


def cjk_font_available(runner=None):
    """用 fc-list :lang=zh 检测是否装了中文字体。"""
    runner = runner or _default_runner
    try:
        rc, out, _ = runner(["fc-list", ":lang=zh"])
        return rc == 0 and bool(out.strip())
    except FileNotFoundError:
        return False


def session_type(environ=None):
    """返回显示会话类型：'wayland' / 'x11' / 'unknown'。"""
    environ = environ if environ is not None else os.environ
    if environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    st = (environ.get("XDG_SESSION_TYPE") or "").lower()
    if st == "wayland":
        return "wayland"
    if st == "x11" or environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def preflight(runner=None, environ=None):
    """返回图形环境诊断 dict（可 JSON 序列化）。"""
    runner = runner or _default_runner
    gi_ok = gi_available(runner)
    gtk4_ok = gtk4_available(runner) if gi_ok else False
    ver = gtk_version(runner) if gtk4_ok else None
    version_ok = bool(ver and ver[0] >= MIN_GTK_MAJOR)
    cjk = cjk_font_available(runner)
    sess = session_type(environ)

    ok = gi_ok and gtk4_ok and version_ok
    return {
        "ok": ok,
        "gi_available": gi_ok,
        "gtk4_available": gtk4_ok,
        "gtk4_version": ver,
        "gtk4_version_ok": version_ok,
        "min_gtk_major": MIN_GTK_MAJOR,
        "cjk_font_available": cjk,
        "session_type": sess,
        "distro_family": _distro_family(),
        "pkg_hint": gui_pkg_hint(),
        "warnings": _warnings(gi_ok, gtk4_ok, version_ok, ver, cjk, sess),
    }


def _warnings(gi_ok, gtk4_ok, version_ok, ver, cjk, sess):
    """生成人可读的警告/错误列表。gi/GTK4 为阻断项，字体/会话为提示项。"""
    hints = gui_pkg_hint()
    w = []
    if not gi_ok:
        w.append(("error", f"缺少 PyGObject(gi) 模块。安装：{hints['gtk']}"))
    elif not gtk4_ok:
        w.append(("error", f"gi 存在但 GTK4 不可用。安装：{hints['gtk']}"))
    elif not version_ok:
        got = ".".join(str(x) for x in ver) if ver else "未知"
        w.append(("error", f"GTK4 版本过低（当前 {got}，需要 >={MIN_GTK_MAJOR}.0），请升级系统 GTK4。"))
    if not cjk:
        w.append(("warn", f"未检测到中文字体，界面中文可能显示为方块。安装：{hints['font']}"))
    if sess == "unknown":
        w.append(("warn", "未检测到显示会话（无 DISPLAY/WAYLAND_DISPLAY）。GUI 需要图形桌面环境；"
                          "远程/无头环境请用 SSH X11 转发或 VNC。"))
    elif sess == "wayland":
        w.append(("info", "当前为 Wayland 会话；若中文无法输入，请配置 fcitx5 并设 GTK_IM_MODULE=wayland。"
                          f" 安装：{hints['imap']}"))
    return w


def format_diagnostic(diag=None):
    """把 preflight 结果格式化为面向用户的多行文本。"""
    diag = diag or preflight()
    lines = ["AgentChat 图形环境检查："]
    for level, msg in diag["warnings"]:
        tag = {"error": "[错误]", "warn": "[警告]", "info": "[提示]"}.get(level, "[信息]")
        lines.append(f"  {tag} {msg}")
    return "\n".join(lines)


def ensure_gtk4(verbose=True):
    """在 GUI import gi 之前调用。gi/GTK4 不可用时打印诊断并返回 False。

    设置环境变量 AGENTCHAT_SKIP_GUI_CHECK=1 可跳过检查（用于测试/特殊环境）。
    """
    if os.environ.get("AGENTCHAT_SKIP_GUI_CHECK") == "1":
        return True
    diag = preflight()
    if diag["ok"]:
        if verbose:
            ver = ".".join(str(x) for x in diag["gtk4_version"])
            print(f"图形环境 OK：GTK {ver}，会话 {diag['session_type']}，"
                  f"中文字体 {'有' if diag['cjk_font_available'] else '缺（仅影响显示）'}")
        return True
    print(format_diagnostic(diag), file=sys.stderr)
    return False


def main(argv=None):
    import json
    argv = list(sys.argv[1:] if argv is None else argv)
    diag = preflight()
    if "--json" in argv:
        diag["warnings"] = [{"level": lv, "message": m} for lv, m in diag["warnings"]]
        print(json.dumps(diag, ensure_ascii=False, indent=2))
    else:
        print(format_diagnostic(diag))
        print(f"\n阻断项：{'无（可运行 GUI）' if diag['ok'] else '有（请先安装依赖）'}")
    return 0 if diag["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
