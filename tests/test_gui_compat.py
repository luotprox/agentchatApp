#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图形环境预检单测 + GUI 接入静态检查。

全部用注入 runner / environ，不碰真实 gi、fc-list、显示会话。覆盖：
  - gi/GTK4/CJK 检测（runner 注入）
  - GTK4 版本判定（过低拦截）
  - 显示会话识别（Wayland/X11/unknown）
  - 发行版定制安装命令
  - 诊断文本分级（error/warn/info）
  - ensure_gtk4 跳过开关
  - chat_gui.py 的 try/except import 与 main 阻断式预检静态接入
"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "frontend"))

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


import gui_compat as g

# ---------- 通用 mock runner ----------
def make_runner(gi_ok=True, gtk4_ok=None, ver="4 14 0", cjk=True):
    """返回一个 runner：按执行的命令返回模拟结果。"""
    gtk4_ok = gi_ok if gtk4_ok is None else gtk4_ok
    def runner(argv, **kw):
        code = argv[-1] if argv else ""
        cmd = argv[0] if argv else ""
        if cmd == "fc-list":
            return (0, "/usr/share/fonts/NotoSansCJK-Regular.ttc: 中文\n", "") if cjk else (0, "", "")
        # gi 探测
        if code == "import gi":
            return (0, "", "") if gi_ok else (1, "", "no gi")
        if "require_version('Gtk','4.0')" in code and "get_major_version" not in code:
            return (0, "", "") if gtk4_ok else (1, "", "no gtk4")
        if "get_major_version" in code:
            if ver:
                return (0, ver + "\n", "")
            return (1, "", "no ver")
        return (0, "", "")
    return runner

# ---------- gi / GTK4 检测 ----------
check("gi_available true", g.gi_available(make_runner(gi_ok=True)) is True)
check("gi_available false", g.gi_available(make_runner(gi_ok=False)) is False)
check("gtk4_available true", g.gtk4_available(make_runner(gi_ok=True, gtk4_ok=True)) is True)
check("gtk4_available false(gi在但无gtk4)", g.gtk4_available(make_runner(gi_ok=True, gtk4_ok=False)) is False)

# ---------- GTK4 版本 ----------
check("gtk_version 解析", g.gtk_version(make_runner(ver="4 14 3")) == (4, 14, 3))
check("gtk_version 不可用返回None", g.gtk_version(make_runner(ver=None)) is None)

# ---------- CJK 字体 ----------
check("cjk_font_available true", g.cjk_font_available(make_runner(cjk=True)) is True)
check("cjk_font_available false", g.cjk_font_available(make_runner(cjk=False)) is False)
def runner_no_fc(argv, **kw):
    if argv and argv[0] == "fc-list":
        raise FileNotFoundError("fc-list")
    return (1, "", "")
check("fc-list 未安装容错", g.cjk_font_available(runner_no_fc) is False)

# ---------- 显示会话 ----------
check("会话 wayland (WAYLAND_DISPLAY)", g.session_type({"WAYLAND_DISPLAY": "wayland-0"}) == "wayland")
check("会话 wayland (XDG_SESSION_TYPE)", g.session_type({"XDG_SESSION_TYPE": "wayland"}) == "wayland")
check("会话 x11 (DISPLAY)", g.session_type({"DISPLAY": ":0"}) == "x11")
check("会话 x11 (XDG)", g.session_type({"XDG_SESSION_TYPE": "x11"}) == "x11")
check("会话 unknown", g.session_type({}) == "unknown")

# ---------- 发行版定制命令 ----------
for fam, token in [("debian", "apt"), ("redhat", "dnf"), ("arch", "pacman"),
                   ("suse", "zypper"), ("alpine", "apk"), ("unknown", "包管理器")]:
    h = g.gui_pkg_hint(fam)
    check(f"{fam} GTK 安装命令含 {token}", token in h["gtk"])
    check(f"{fam} 字体安装命令非空", bool(h["font"]))
    check(f"{fam} 输入法安装命令非空", bool(h["imap"]))

# ---------- preflight 综合 ----------
# 全绿
good = make_runner(gi_ok=True, gtk4_ok=True, ver="4 14 0", cjk=True)
diag = g.preflight(good, environ={"WAYLAND_DISPLAY": "wayland-0"})
check("preflight 全绿 ok=True", diag["ok"] is True)
check("preflight 版本正确", diag["gtk4_version"] == (4, 14, 0))
check("preflight 会话 wayland", diag["session_type"] == "wayland")
check("preflight 可JSON序列化", bool(json.dumps(diag, default=str)))
# gi 缺失 → 阻断
bad = make_runner(gi_ok=False, cjk=True)
diag2 = g.preflight(bad, environ={"DISPLAY": ":0"})
check("preflight gi缺失 ok=False", diag2["ok"] is False)
check("preflight gi缺失含error警告", any(lv == "error" for lv, _ in diag2["warnings"]))
# GTK4 版本过低 → 阻断
old = make_runner(gi_ok=True, gtk4_ok=True, ver="3 24 0", cjk=True)
diag3 = g.preflight(old, environ={"DISPLAY": ":0"})
check("preflight GTK3阻断 ok=False", diag3["ok"] is False)
check("preflight 含版本过低警告", any("版本过低" in m for _, m in diag3["warnings"]))
# 缺字体 → 仅警告不阻断
nofont = make_runner(gi_ok=True, gtk4_ok=True, ver="4 14 0", cjk=False)
diag4 = g.preflight(nofont, environ={"DISPLAY": ":0"})
check("preflight 缺字体仍ok=True", diag4["ok"] is True)
check("preflight 缺字体含warn", any(lv == "warn" and "字体" in m for lv, m in diag4["warnings"]))

# ---------- 诊断文本 ----------
txt = g.format_diagnostic(diag2)
check("诊断文本含[错误]", "[错误]" in txt)
check("诊断文本含安装命令", "apt" in txt or "install" in txt)

# ---------- ensure_gtk4 跳过开关 ----------
os.environ["AGENTCHAT_SKIP_GUI_CHECK"] = "1"
check("ensure_gtk4 跳过开关", g.ensure_gtk4(verbose=False) is True)
os.environ.pop("AGENTCHAT_SKIP_GUI_CHECK", None)

# ---------- GUI 静态接入 ----------
gui = open(os.path.join(ROOT, "frontend", "chat_gui.py"), encoding="utf-8").read()
check("GUI import gui_compat", "import gui_compat" in gui)
check("GUI 用 try/except 包 gi import", "try:" in gui and "from gi.repository import Gtk" in gui)
check("GUI 记录 _GUI_IMPORT_ERROR", "_GUI_IMPORT_ERROR" in gui)
check("GUI main 阻断式预检", "gui_compat.format_diagnostic" in gui and "sys.exit(2)" in gui)
check("GUI 支持跳过开关", "AGENTCHAT_SKIP_GUI_CHECK" in gui)
check("GUI 仍保留 GTK4 require", 'gi.require_version("Gtk", "4.0")' in gui)

failed = [n for n, ok in results if not ok]
print(f"\n总计 {len(results)} 项，失败 {len(failed)} 项")
sys.exit(1 if failed else 0)
