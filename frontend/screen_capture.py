#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面客户端本机抓屏（source=client，自己发起，无 PAM 依赖）。

仅负责采集本机当前画面并输出 PNG 字节到 stdout，供 chat_gui.py 按
interval_sec 调用后经 POST /screen/upload 上传独立 screen_frames 表。
与服务端 screen_auth.py 分离：本脚本不包含系统锁屏口令校验，也不依赖 libpam。

用法：python3 screen_capture.py [max_width]
"""

import os
import shutil
import subprocess
import sys


def capture_screen(max_width=720):
    """抓取当前屏幕，返回 PNG 字节；失败抛 RuntimeError。"""
    errors = []
    raw = None
    if shutil.which("cosmic-screenshot"):
        try:
            raw = _capture_via_cosmic()
        except Exception as e:
            errors.append(f"cosmic-screenshot: {e}")
    if raw is None:
        try:
            raw = _capture_via_portal()
        except Exception as e:
            errors.append(f"portal: {e}")
    if raw is None:
        try:
            raw = _capture_via_gnome_shell()
        except Exception as e:
            errors.append(f"gnome-shell: {e}")
    if raw is None:
        try:
            raw = _capture_via_x11()
        except Exception as e:
            errors.append(f"x11: {e}")
    if raw is None:
        raise RuntimeError("无法采集本机屏幕（需 Wayland portal 或 X11 显示）；" + "; ".join(errors))
    return _resize(raw, max_width)


def _capture_via_cosmic():
    import glob
    import tempfile
    d = tempfile.mkdtemp(prefix="agentchat-cosmic-")
    try:
        p = subprocess.run(
            ["cosmic-screenshot", "--interactive=false", "--modal=false",
             "--notify=false", "-s", d],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
        )
        if p.returncode != 0:
            raise RuntimeError(p.stderr.decode("utf-8", "replace").strip())
        shots = sorted(glob.glob(os.path.join(d, "*.png")))
        if not shots:
            raise RuntimeError("cosmic-screenshot 未产生 PNG")
        with open(shots[-1], "rb") as f:
            return f.read()
    finally:
        try:
            for f in glob.glob(os.path.join(d, "*")):
                os.remove(f)
            os.rmdir(d)
        except OSError:
            pass


def _capture_via_portal():
    import gi
    import uuid
    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    token = "agentchat" + uuid.uuid4().hex
    loop = GLib.MainLoop()
    outcome = {"status": -1, "uri": ""}

    def on_response(conn, sender, object_path, interface, signal, params):
        if signal != "Response" or not object_path.endswith("/" + token):
            return
        status, results = params.unpack()
        outcome["status"] = status
        outcome["uri"] = results.get("uri", "")
        loop.quit()

    sub = bus.signal_subscribe(
        "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response",
        None, None, Gio.DBusSignalFlags.NONE, on_response,
    )
    try:
        proxy = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
            "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Screenshot", None,
        )
        options = {
            "interactive": GLib.Variant("b", False),
            "handle_token": GLib.Variant("s", token),
        }
        proxy.call_sync("Screenshot", GLib.Variant("(sa{sv})", ("", options)),
                        Gio.DBusCallFlags.NONE, 15000, None)
        GLib.timeout_add_seconds(20, lambda: (loop.quit(), False)[1])
        loop.run()
    finally:
        bus.signal_unsubscribe(sub)
    if outcome["status"] != 0 or not outcome["uri"]:
        raise RuntimeError("portal 截图被拒绝或超时（status=%s）" % outcome["status"])
    ok, path = GLib.filename_from_uri(outcome["uri"])
    if ok and path:
        path = os.path.normpath(path)
    if not ok or not path or not os.path.isfile(path):
        raise RuntimeError("portal 返回的截图路径无效")
    try:
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _capture_via_gnome_shell():
    import gi
    import tempfile
    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib
    proxy = Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
        "org.gnome.Shell.Screenshot", "/org/gnome/Shell/Screenshot",
        "org.gnome.Shell.Screenshot", None,
    )
    fd, path = tempfile.mkstemp(prefix="agentchat-shot-", suffix=".png")
    os.close(fd)
    try:
        res = proxy.call_sync("Screenshot", GLib.Variant("(bb s)", (False, False, path)),
                              Gio.DBusCallFlags.NONE, 15000, None)
        if not res.unpack()[0] or not os.path.isfile(path):
            raise RuntimeError("GNOME Shell 截图失败")
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _capture_via_x11():
    p = subprocess.run(["import", "-window", "root", "png:-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip())
    return p.stdout


def _resize(data, max_width):
    if not max_width or max_width <= 0 or not shutil.which("convert"):
        return data
    p = subprocess.run(
        ["convert", "png:-", "-resize", f"{max_width}x>", "png:-"],
        input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
    )
    if p.returncode != 0 or not p.stdout:
        return data
    return p.stdout


def main():
    try:
        width = int(sys.argv[1]) if len(sys.argv) > 1 else 720
    except ValueError:
        width = 720
    try:
        data = capture_screen(max_width=width)
    except Exception as e:
        print("ERR:" + str(e), file=sys.stderr, flush=True)
        sys.exit(2)
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
