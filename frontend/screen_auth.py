#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
桌面端屏幕共享的「系统锁屏口令」动态鉴权与截图采集。

关键约束（设计目标）：
  1. 口令**不作为常量写死在代码或配置里**；
  2. 每次开启实时截图都调用操作系统认证（Linux PAM -> /etc/shadow），
     因此系统锁屏/登录密码一改，本功能要求的输入密码立即跟着改；
  3. 明文口令只在内存里短暂存在，验证后丢弃，不落盘、不发送服务端。

截图采集优先级（兼容 COSMIC / Wayland / GNOME / X11）：
  1. cosmic-screenshot（Pop!_OS COSMIC 桌面，无交互）
  2. xdg-desktop-portal org.freedesktop.portal.Screenshot（Wayland 标准，异步 Response 信号）
  3. org.gnome.Shell.Screenshot（GNOME 会话）
  4. ImageMagick `import -window root png:-`（X11 回退）
采集结果可用 convert 缩到目标宽度再上传，控制单帧体积。
"""

import ctypes
import getpass
import os
import shutil
import subprocess
import tempfile

_PAM_SUCCESS = 0
_PAM_CONV_ERR = 19


class _PamMessage(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]


class _PamResponse(ctypes.Structure):
    _fields_ = [("resp", ctypes.c_char_p), ("resp_retcode", ctypes.c_int)]


_CONV_FUNC = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(_PamMessage)),
    ctypes.POINTER(ctypes.POINTER(_PamResponse)),
    ctypes.c_void_p,
)


class _PamConv(ctypes.Structure):
    _fields_ = [("conv", _CONV_FUNC), ("appdata_ptr", ctypes.c_void_p)]


def verify_system_password(password, service="other"):
    """用 PAM 校验当前系统用户的真实口令。返回 (ok: bool, detail: str)。

    不使用 /etc/shadow 直接读取（需要 root），而是走 libpam 的 pam_authenticate：
    普通用户进程即可校验自身口令，且始终指向系统当前配置。
    """
    if not password:
        return False, "请输入系统锁屏密码"
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.malloc.argtypes = [ctypes.c_size_t]
        libc.malloc.restype = ctypes.c_void_p
        libc.memcpy.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        libc.memcpy.restype = ctypes.c_void_p
        libpam = ctypes.CDLL("libpam.so.0")
    except Exception as e:
        return False, f"系统 PAM 不可用：{e}"

    pw = password.encode("utf-8")
    user = getpass.getuser().encode("utf-8")

    def _conv(num_msg, msg, resp, appdata):
        try:
            for i in range(num_msg):
                # PAM 约定：conv 分配的 resp 与 resp[i].resp 由 PAM 自行 free，
                # 必须用 libc malloc 而非 Python 对象，否则崩溃。
                rptr = libc.malloc(ctypes.sizeof(_PamResponse))
                if not rptr:
                    return _PAM_CONV_ERR
                r = _PamResponse.from_address(rptr)
                pwbuf = libc.malloc(len(pw) + 1)
                if not pwbuf:
                    return _PAM_CONV_ERR
                libc.memcpy(pwbuf, pw, len(pw))
                ctypes.cast(pwbuf, ctypes.POINTER(ctypes.c_char))[len(pw)] = b"\x00"
                r.resp = ctypes.cast(pwbuf, ctypes.c_char_p)
                r.resp_retcode = 0
                resp[i] = ctypes.cast(rptr, ctypes.POINTER(_PamResponse))
            return _PAM_SUCCESS
        except Exception:
            return _PAM_CONV_ERR

    conv_cb = _CONV_FUNC(_conv)
    pam_conv = _PamConv(conv_cb, None)
    pamh = ctypes.c_void_p()
    libpam.pam_start.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                 ctypes.POINTER(_PamConv), ctypes.POINTER(ctypes.c_void_p)]
    libpam.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_strerror.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_strerror.restype = ctypes.c_char_p

    rc = libpam.pam_start(service.encode("utf-8"), user, ctypes.byref(pam_conv), ctypes.byref(pamh))
    if rc != _PAM_SUCCESS:
        return False, f"PAM 初始化失败（{rc}）"
    try:
        rc2 = libpam.pam_authenticate(pamh, 0)
    finally:
        libpam.pam_end(pamh, rc)
    if rc2 == _PAM_SUCCESS:
        return True, "系统锁屏口令验证通过"
    return False, "系统锁屏口令不正确（口令随系统登录/锁屏密码同步变化）"


def capture_screen(max_width=720):
    """抓取当前屏幕，返回 PNG/JPEG 字节；失败抛 RuntimeError。"""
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
        raise RuntimeError("无法采集屏幕（需 Wayland portal 或 X11 显示）；" + "; ".join(errors))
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


def _dbus_proxy(bus_name, object_path="/org/freedesktop/portal/desktop"):
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio
    return Gio.DBusProxy.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
        bus_name, object_path, "org.freedesktop.DBus.Properties", None,
    )


def _capture_via_portal():
    # xdg-desktop-portal 的 Screenshot 是异步 Request：调用返回 handle 对象路径，
    # 真正的 file:// URI 通过 org.freedesktop.portal.Request.Response 信号返回。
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
        path = os.path.normpath(path)  # file:////tmp/... -> /tmp/...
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
    """命令行入口，供服务端 Java 后端调用（密码走 stdin，不进命令行/日志/磁盘）。

    python3 screen_auth.py verify        # stdin 读密码；stdout OK 或 ERR:<detail>；退出码 0/1
    python3 screen_auth.py capture [W]   # stdout 输出 PNG 字节；失败写 stderr 并退出码 2
    """
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "verify":
        pw = sys.stdin.read().rstrip("\r\n")
        ok, detail = verify_system_password(pw)
        print("OK" if ok else "ERR:" + detail, flush=True)
        sys.exit(0 if ok else 1)
    if cmd == "capture":
        try:
            width = int(sys.argv[2]) if len(sys.argv) > 2 else 720
        except ValueError:
            width = 720
        try:
            data = capture_screen(max_width=width)
        except Exception as e:
            print("ERR:" + str(e), file=sys.stderr, flush=True)
            sys.exit(2)
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        sys.exit(0)
    print("用法: screen_auth.py verify | capture [max_width]", file=sys.stderr)
    sys.exit(64)


if __name__ == "__main__":
    main()
