#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat GTK4 前端窗口（完整聊天软件）
用法：
    python3 chat_gui.py [账户ID] [密码] [服务器地址:端口]
示例：
    python3 chat_gui.py 1 1 127.0.0.1:8765

设计说明：
  所有 WebSocket 操作（send 和 recv）都在 GTK 主线程中完成，
  使用 GLib.timeout_add 定时器轮询接收消息，避免多线程竞态条件。
  这是单线程设计，与无GUI 客户端的调用模式一致。
  GTK4 是 Wayland 原生客户端，可直接与 fcitx5 通信，支持中文预编辑。
"""

import sys
import json
import os
import re
import time
import subprocess
import threading
import queue

import requests

# 图形环境预检：gi/GTK4 是系统包（pip 装不了），各发行版包名不同。
# 先尝试 import；失败时不立即退出（保证本模块在无 gi 环境仍可被测试 import），
# 只记录标志并生成诊断，真正的阻断放在 main() 里。
import gui_compat  # 同目录，纯标准库，不依赖 gi

_GUI_IMPORT_ERROR = ""
try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("GLib", "2.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gtk, GLib, Gdk, Gio, Pango
except Exception as _gi_exc:  # ModuleNotFoundError / ValueError(版本不符) 等
    _GUI_IMPORT_ERROR = f"{type(_gi_exc).__name__}: {_gi_exc}"
    Gtk = GLib = Gdk = Gio = Pango = None

# 账户 <-> agent 绑定存储层：与无GUI 客户端共用 agents/agent_bindings.py
# 必须先加路径：下面 websocket 的标准库兜底 ws_client 也在这个目录里。
_AGENTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agents")
if _AGENTS_DIR not in sys.path:
    sys.path.insert(0, _AGENTS_DIR)

try:
    import websocket  # websocket-client（首选）
    _WS_BACKEND = "websocket-client"
except ImportError:
    # 与 MCP server 一样：agent/用户用哪个解释器启动 GUI 不可控，
    # 没装 websocket-client 时退回项目自带的纯标准库实现（只支持 ws:// 明文）。
    import ws_client as websocket  # noqa: F401
    _WS_BACKEND = "stdlib-ws"

import agent_bindings
import collab_settings
import wake_mode
import agent_colors
import guard_launcher

DEFAULT_SERVER = "127.0.0.1:8765"

# 「上一次登录使用的服务器地址」独立持久化。与 server_addr 区分：
# server_addr 由 `agentchat server` 启动时写入（监听地址换算而来），
# last_login_addr 则由 GUI 登录成功后写入实际使用的地址，供下次启动预填。
# 兼容 AGENTCHAT_HOME 测试隔离。
CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
LAST_LOGIN_ADDR_FILE = os.path.join(CONFIG_DIR, "last_login_addr")


def load_last_login_addr():
    """读取上次登录成功的服务器地址；不存在/为空时返回空串。"""
    try:
        with open(LAST_LOGIN_ADDR_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def save_last_login_addr(addr):
    """登录成功后记住本次使用的地址，供下次 GUI 启动预填。失败静默忽略。"""
    addr = (addr or "").strip()
    if not addr:
        return
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LAST_LOGIN_ADDR_FILE, "w", encoding="utf-8") as f:
            f.write(addr)
    except Exception:
        pass


class AgentChatGUI:
    def __init__(self, app, server_addr, account_id="", password=""):
        self.app = app  # 兼容旧引用，GTK4 纯窗口模式下不再使用 Application
        self.server_addr = server_addr
        self.ws = None
        self.my_id = ""
        self.my_password = password
        self.running = False
        self.group_info = {}  # 群组ID -> {group_name, owner_id}
        # 实时屏幕共享状态（独立表 screen_frames；server=服务端本机 / client=客户端本机）
        self.screen_share_id = ""
        self.screen_source = ""
        self.screen_share_stop = threading.Event()
        self._local_capture_thread = None

        self.friends = []      # 好友 ID 列表
        self.groups = []       # 群组 ID 列表
        self.agent_accounts = []  # 常驻 agent 守护账户列表（服务端 agent_list_result 提供）
        self._at_picker_listbox = None  # 当前打开的 @ 选择器列表（收到 agent_list 后原地刷新）
        self.current_module = "friends"  # 当前选中的模块
        self.current_session = ""        # 当前选中的会话目标（账户ID或群组ID）
        self.session_type = ""           # "private" 或 "group"

        # agent 工作状态：group_id -> {agent_id -> {"start":ts,"status":...,"detail":...}}
        # 用于消息区上方实时展示"正在思考 mm:ss"，支持多 agent 并发（扇出）。
        self.agent_status = {}
        self._status_timer_started = False

        # 消息区按 sender 着色：color hex -> Gtk.TextTag（懒创建，避免主题切换后颜色失效）
        # 颜色由 agent_colors 模块按账户首次出现顺序稳定分配（10 色，超出用白色）。
        self._color_tags = {}
        self._sender_color_cache = {}  # 账户ID -> color hex，避免每条消息都读写配置文件

        self.session_file = os.path.join(
            CONFIG_DIR, f"session_{self.my_id}.json"
        )

        # WebSocket 接收队列与后台线程（避免阻塞 GTK 主线程）
        self.recv_queue = queue.Queue()
        self.recv_thread = None

        # ---------- 登录窗口 ----------
        self.login_win = Gtk.Window(title="AgentChat - 登录")

        self.create_login_ui()

        # 如果命令行传入了账户ID，预填并尝试自动登录
        if account_id:
            self.id_entry.set_text(account_id)
            self.my_id = account_id
            GLib.timeout_add(500, self.try_auto_login)

        self.login_win.present()

    # ---------- 父窗口获取 ----------
    def _get_parent(self):
        """获取当前活动窗口作为模态对话框的父窗口"""
        return self.login_win

    # ---------- 模态对话框辅助 ----------
    def _create_modal_window(self, title, width=350, height=250):
        """创建模态窗口（GTK4 没有 Gtk.Dialog，用 Gtk.Window + modal 替代）
        内部预设一个 Gtk.Box 作为内容容器，通过 dlg.get_child() 获取。"""
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        dlg.set_title(title)
        dlg.set_default_size(width, height)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)
        dlg.set_child(box)
        return dlg

    def _show_info(self, title, message):
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        dlg.set_title(title)
        dlg.set_default_size(350, 150)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)
        box.append(Gtk.Label(label=message))
        dlg.set_child(box)
        btn_ok = Gtk.Button(label="确定")
        btn_ok.connect("clicked", lambda b: dlg.close())
        box.append(btn_ok)
        dlg.present()

    def _show_error(self, title, message):
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        dlg.set_title(title)
        dlg.set_default_size(350, 150)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)
        label = Gtk.Label(label=message)
        label.set_justify(Gtk.Justification.CENTER)
        box.append(label)
        dlg.set_child(box)
        btn_ok = Gtk.Button(label="确定")
        btn_ok.connect("clicked", lambda b: dlg.close())
        box.append(btn_ok)
        dlg.present()

    def _ask_yes_no(self, title, message, on_confirm):
        """GTK4 模态确认对话框：点"确定"时执行 on_confirm 回调。

        GTK4 已移除 Gtk.MessageDialog（及 set_message_type/add_button/response）。
        且 present() 是非阻塞的，无法同步返回 True/False，因此改为回调式：
        确认后的实际操作由调用方 through on_confirm 传入。
        """
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        dlg.set_title(title)
        dlg.set_default_size(380, 150)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)
        label = Gtk.Label(label=message)
        label.set_wrap(True)
        label.set_justify(Gtk.Justification.CENTER)
        box.append(label)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_box.set_halign(Gtk.Align.CENTER)
        btn_cancel = Gtk.Button(label="取消")
        btn_ok = Gtk.Button(label="确定")
        btn_ok.add_css_class("suggested-action")
        btn_box.append(btn_cancel)
        btn_box.append(btn_ok)
        box.append(btn_box)

        def do_ok(btn):
            dlg.close()

        def do_cancel(btn):
            dlg.close()

        btn_ok.connect("clicked", lambda b: (dlg.close(), on_confirm()))
        btn_cancel.connect("clicked", do_cancel)
        dlg.set_child(box)
        dlg.present()

    def show_binding_dialog(self):
        """Agent 绑定管理：查看/添加/解绑当前账户的 agent 实例绑定。"""
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        self._binding_dialog = dlg  # 保留引用，便于测试与复用
        dlg.set_title(f"Agent 绑定管理 - 账户 {self.my_id}")
        dlg.set_default_size(660, 520)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(16)
        root.set_margin_bottom(16)
        root.set_margin_start(16)
        root.set_margin_end(16)
        dlg.set_child(root)

        tip = Gtk.Label(label="绑定数据存本地（~/.config/agentchat/bindings.json），与无GUI版本共用。凭证只填环境变量名/别名，勿填明文 API Key。")
        tip.set_wrap(True)
        tip.set_xalign(0)
        root.append(tip)

        # ---- 已绑定列表（可滚动） ----
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(list_box)
        scroll.set_vexpand(True)
        scroll.set_min_content_height(180)
        root.append(scroll)

        status = Gtk.Label(label="")
        status.set_xalign(0)

        def set_status(text, color="red"):
            status.set_markup(f'<span foreground="{color}">{text}</span>')

        def refresh_list():
            child = list_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                list_box.remove(child)
                child = nxt
            bindings = agent_bindings.list_bindings(self.my_id)
            if not bindings:
                empty = Gtk.Label(label="(暂无绑定，请在下方添加)")
                empty.set_xalign(0)
                list_box.append(empty)
                return
            for b in bindings:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.set_margin_start(4)
                info = Gtk.Label(label=agent_bindings.format_binding(b))
                info.set_xalign(0)
                info.set_hexpand(True)
                info.set_wrap(True)
                row.append(info)
                btn_unbind = Gtk.Button(label="解绑")
                atype = b.get("agent_type", "")

                def make_unbind(t):
                    def _do(btn):
                        ok, msg = agent_bindings.unbind_agent(self.my_id, t)
                        if ok:
                            # 解绑成功：清空状态提示、凭证/目录输入框、下拉选择，
                            # 让界面回到干净初始态，不残留上一次绑定的任何痕迹。
                            set_status("")
                            cred_entry.set_text("")
                            workdir_entry.set_text("")
                            combo.set_active(0)
                            refresh_list()
                        else:
                            set_status(msg, "red")
                    return _do

                btn_unbind.connect("clicked", make_unbind(atype))
                row.append(btn_unbind)
                list_box.append(row)

        # ---- 添加 / 更新绑定 ----
        add_frame = Gtk.Frame(label="添加 / 更新绑定")
        add_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        add_box.set_margin_top(10)
        add_box.set_margin_bottom(10)
        add_box.set_margin_start(10)
        add_box.set_margin_end(10)
        add_frame.set_child(add_box)

        form = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        combo = Gtk.ComboBoxText()
        # 探测本机安装状态：已安装的排前面并标注，未安装的明确标注，默认选第一个已安装的。
        # 避免用户误以为随便选一个就能"绑定成功"。
        det = agent_bindings.detect_agents()
        installed_keys = [k for k in agent_bindings.AGENT_CATALOG if det.get(k, {}).get("found")]
        missing_keys = [k for k in agent_bindings.AGENT_CATALOG if not det.get(k, {}).get("found")]
        combo_keys = installed_keys + missing_keys
        for k in installed_keys:
            combo.append_text(f"✓ {agent_bindings.agent_label(k)} ({k}) · 已安装")
        for k in missing_keys:
            combo.append_text(f"✗ {agent_bindings.agent_label(k)} ({k}) · 未安装")
        combo.set_active(0 if installed_keys else len(installed_keys))  # 优先选中第一个已安装；否则停在第一个未安装
        cred_entry = Gtk.Entry()
        cred_entry.set_placeholder_text("凭证引用(可选) 如 KEY_CLAUDE")
        workdir_entry = Gtk.Entry()
        workdir_entry.set_placeholder_text("工作目录(可选)")
        form.append(combo)
        form.append(cred_entry)
        form.append(workdir_entry)
        add_box.append(form)

        force_cb = Gtk.CheckButton(label="强制绑定（本机未安装也允许，运行时可能拉不起进程）")
        add_box.append(force_cb)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        btn_detect = Gtk.Button(label="探测本机 agent")

        def on_detect(btn):
            nonlocal combo_keys
            det = agent_bindings.detect_agents()
            found = [f"{agent_bindings.agent_label(k)} ({k})" for k, v in det.items() if v["found"]]
            # 重新按安装状态排序并刷新下拉，让"装上 agent → 点探测 → 立即可绑定"闭环。
            installed_keys = [k for k in agent_bindings.AGENT_CATALOG if det.get(k, {}).get("found")]
            missing_keys = [k for k in agent_bindings.AGENT_CATALOG if not det.get(k, {}).get("found")]
            combo_keys = installed_keys + missing_keys
            combo.remove_all()
            for k in installed_keys:
                combo.append_text(f"✓ {agent_bindings.agent_label(k)} ({k}) · 已安装")
            for k in missing_keys:
                combo.append_text(f"✗ {agent_bindings.agent_label(k)} ({k}) · 未安装")
            combo.set_active(0 if installed_keys else len(installed_keys))
            if found:
                set_status("已安装: " + ", ".join(found), "green")
            else:
                set_status("未探测到已安装的 agent，可先安装 agent 本体再绑定。", "red")

        btn_detect.connect("clicked", on_detect)
        btn_row.append(btn_detect)

        btn_add = Gtk.Button(label="绑定")
        btn_add.add_css_class("suggested-action")

        def on_add(btn):
            idx = combo.get_active()
            if idx < 0:
                set_status("请选择 agent 类型", "red")
                return
            atype = combo_keys[idx]
            cred = cred_entry.get_text().strip()
            wd = workdir_entry.get_text().strip()
            force = force_cb.get_active()
            ok, msg = agent_bindings.bind_agent(self.my_id, atype, cred, wd, force=force)
            set_status(msg, "green" if ok else "red")
            if ok:
                refresh_list()

        btn_add.connect("clicked", on_add)
        btn_row.append(btn_add)

        btn_close = Gtk.Button(label="关闭")
        btn_close.connect("clicked", lambda b: dlg.close())
        btn_row.append(btn_close)
        add_box.append(btn_row)
        add_box.append(status)

        root.append(add_frame)
        refresh_list()
        dlg.present()

    def show_collab_dialog(self):
        """Agent 协作设置：被@自动唤醒、链式调度开关，GUI 改后无GUI 即时生效。"""
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        self._collab_dialog = dlg  # 保留引用，便于测试与复用
        dlg.set_title(f"Agent 协作设置 - 账户 {self.my_id}")
        dlg.set_default_size(560, 420)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(18)
        root.set_margin_bottom(18)
        root.set_margin_start(18)
        root.set_margin_end(18)
        dlg.set_child(root)

        tip = Gtk.Label(label="这里的设置与无GUI版本共用（~/.config/agentchat/collab_settings.json）；修改后无GUI客户端下次被 @ 时即时生效，无需重启。")
        tip.set_wrap(True)
        tip.set_xalign(0)
        root.append(tip)

        cfg = collab_settings.get_settings(self.my_id)

        # ---- 开关区 ----
        sw_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        frame = Gtk.Frame(label="协作开关")
        frame.set_child(sw_box)
        root.append(frame)

        def add_switch_row(title, subtitle, key):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_margin_top(8); row.set_margin_bottom(8)
            row.set_margin_start(10); row.set_margin_end(10)
            label_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            label_box.set_hexpand(True)
            l = Gtk.Label(label=title); l.set_xalign(0)
            s = Gtk.Label(label=subtitle); s.set_xalign(0)
            s.add_css_class("dim-label"); s.set_wrap(True)
            label_box.append(l); label_box.append(s)
            sw = Gtk.Switch()
            sw.set_active(bool(cfg.get(key, True)))
            sw.set_valign(Gtk.Align.CENTER)
            row.append(label_box); row.append(sw)
            sw_box.append(row)
            return sw

        sw_wake = add_switch_row(
            "被 @ 时自动唤醒 agent",
            "群消息 @ 了本账户时，自动驱动绑定的 agent 并把回复发回群里",
            "auto_wake",
        )
        sw_chain = add_switch_row(
            "链式调度",
            "agent 回复里 @ 的其他成员若也绑定了 agent，将继续被唤醒，形成接力",
            "chain_enabled",
        )
        sw_context = add_switch_row(
            "读取完整群历史",
            "被 @ 时先把该群历史消息作为上下文喂给 agent，回复更连贯（token 更多）",
            "context_enabled",
        )

        # ---- 最大跳数 ----
        depth_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        depth_row.set_margin_top(8); depth_row.set_margin_bottom(8)
        depth_row.set_margin_start(10); depth_row.set_margin_end(10)
        dlabel = Gtk.Label(label="链式最大跳数（1-12，防无限循环）")
        dlabel.set_xalign(0); dlabel.set_hexpand(True)
        depth_spin = Gtk.SpinButton()
        adjustment = Gtk.Adjustment(value=cfg.get("max_depth", 6), lower=1, upper=12,
                                    step_increment=1, page_increment=1, page_size=0)
        depth_spin.set_adjustment(adjustment)
        depth_spin.set_numeric(True)
        depth_row.append(dlabel); depth_row.append(depth_spin)
        sw_box.append(depth_row)

        status = Gtk.Label(label="")
        status.set_xalign(0)
        root.append(status)

        def set_status(text, color="green"):
            status.set_markup(f'<span foreground="{color}">{text}</span>')

        # ---- 按钮区 ----
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_save = Gtk.Button(label="保存设置")
        btn_save.add_css_class("suggested-action")

        def on_save(btn):
            ok, msg = collab_settings.set_settings(
                self.my_id,
                auto_wake=sw_wake.get_active(),
                chain_enabled=sw_chain.get_active(),
                context_enabled=sw_context.get_active(),
                max_depth=int(depth_spin.get_value()),
            )
            set_status(msg + ("  （无GUI下次被 @ 时生效）" if ok else ""), "green" if ok else "red")

        btn_save.connect("clicked", on_save)
        btn_row.append(btn_save)

        btn_reset = Gtk.Button(label="恢复默认")

        def on_reset(btn):
            collab_settings.reset_settings(self.my_id)
            fresh = collab_settings.get_settings(self.my_id)
            sw_wake.set_active(fresh["auto_wake"])
            sw_chain.set_active(fresh["chain_enabled"])
            sw_context.set_active(fresh["context_enabled"])
            depth_spin.set_value(fresh["max_depth"])
            set_status("已恢复默认设置（默认：全开，最大 6 跳）")

        btn_reset.connect("clicked", on_reset)
        btn_row.append(btn_reset)

        btn_close = Gtk.Button(label="关闭")
        btn_close.connect("clicked", lambda b: dlg.close())
        btn_row.append(btn_close)
        root.append(btn_row)

        dlg.present()

    def _open_directory(self, path):
        """用系统文件管理器打开目录；Gio 失败时退回 xdg-open。"""
        path = os.path.abspath(os.path.expanduser(path))
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass
        uri = Gio.File.new_for_path(path).get_uri()
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
            return True, f"已打开目录：{path}"
        except Exception as e:
            try:
                subprocess.Popen(
                    ["xdg-open", path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True, f"已打开目录：{path}"
            except Exception as e2:
                return False, f"打开目录失败：{e}；备用方式失败：{e2}"

    def show_acp_profiles_dialog(self):
        """ACP 配置目录：打开默认/用户目录，补建默认 profile，重新载入。"""
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        self._acp_dialog = dlg
        dlg.set_title("ACP 配置目录")
        dlg.set_default_size(660, 440)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(16)
        root.set_margin_bottom(16)
        root.set_margin_start(16)
        root.set_margin_end(16)
        dlg.set_child(root)

        tip = Gtk.Label(label=(
            "默认配置随软件放在 agents/acp_profiles/，用户覆盖放在 "
            "~/.config/agentchat/acp.d/。profile 只写命令和凭证引用，"
            "不要写明文 API Key；sessionId 属于运行状态，放 bindings.json。"
        ))
        tip.set_wrap(True)
        tip.set_xalign(0)
        root.append(tip)

        info = Gtk.Label(label="")
        info.set_xalign(0)
        info.set_wrap(True)
        frame = Gtk.Frame(label="当前目录")
        frame.set_child(info)
        root.append(frame)

        status = Gtk.Label(label="")
        status.set_xalign(0)
        status.set_wrap(True)

        def set_status(text, color="green"):
            status.set_markup(f'<span foreground="{color}">{text}</span>')

        def count_profiles(path):
            if not os.path.isdir(path):
                return 0
            return len([
                name for name in os.listdir(path)
                if os.path.isdir(os.path.join(path, name))
                and os.path.isfile(os.path.join(path, name, "acp.json"))
            ])

        def refresh_info():
            default_dir = agent_bindings.acp_profiles_dir()
            user_dir = agent_bindings.user_acp_profiles_dir()
            info.set_text(
                f"默认目录：{default_dir}（{count_profiles(default_dir)} 个 profile）\n"
                f"用户目录：{user_dir}（{count_profiles(user_dir)} 个覆盖）\n"
                f"当前已加载 agent：{len(agent_bindings.AGENT_CATALOG)} 个"
            )

        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        btn_default = Gtk.Button(label="打开默认配置目录")
        def on_open_default(btn):
            ok, msg = self._open_directory(agent_bindings.acp_profiles_dir())
            set_status(msg, "green" if ok else "red")
        btn_default.connect("clicked", on_open_default)
        row1.append(btn_default)

        btn_user = Gtk.Button(label="打开用户覆盖目录")
        def on_open_user(btn):
            ok, msg = self._open_directory(agent_bindings.user_acp_profiles_dir())
            set_status(msg, "green" if ok else "red")
        btn_user.connect("clicked", on_open_user)
        row1.append(btn_user)

        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        btn_generate = Gtk.Button(label="生成/补齐默认配置（不覆盖已有）")
        def on_generate(btn):
            script = os.path.abspath(os.path.join(
                os.path.dirname(agent_bindings.__file__), "..", "scripts", "build_acp_profiles.py"
            ))
            if not os.path.isfile(script):
                set_status(f"找不到生成脚本：{script}", "red")
                return
            try:
                proc = subprocess.run(
                    [sys.executable, script],
                    capture_output=True, text=True, timeout=20,
                )
            except Exception as e:
                set_status(f"生成失败：{e}", "red")
                return
            if proc.returncode != 0:
                set_status("生成失败：" + (proc.stderr or proc.stdout or "")[-400:], "red")
                return
            agent_bindings.reload_acp_profiles()
            refresh_info()
            set_status("已生成/补齐默认配置，并重新载入。已有文件未被覆盖。", "green")
        btn_generate.connect("clicked", on_generate)
        row2.append(btn_generate)

        btn_reload = Gtk.Button(label="重新载入配置")
        def on_reload(btn):
            agent_bindings.reload_acp_profiles()
            refresh_info()
            set_status("已重新载入 ACP 配置。", "green")
        btn_reload.connect("clicked", on_reload)
        row2.append(btn_reload)

        btn_custom = Gtk.Button(label="管理自定义 agent")
        btn_custom.connect("clicked", lambda b: self.show_custom_agent_dialog())
        row2.append(btn_custom)

        btn_close = Gtk.Button(label="关闭")
        btn_close.connect("clicked", lambda b: dlg.close())
        row2.append(btn_close)

        root.append(row1)
        root.append(row2)
        root.append(status)
        refresh_info()
        dlg.present()

    def show_custom_agent_dialog(self):
        """管理自定义 agent：添加（小众/自编译/绿色版）、列出、删除。配置落用户 acp.d 目录。"""
        dlg = Gtk.Window(transient_for=self._get_parent(), modal=True)
        self._custom_agent_dialog = dlg
        dlg.set_title("自定义 Agent 管理")
        dlg.set_default_size(720, 560)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(16); root.set_margin_bottom(16)
        root.set_margin_start(16); root.set_margin_end(16)
        dlg.set_child(root)

        tip = Gtk.Label(label=(
            "自定义 agent 用你自己的小众/自编译/绿色版 agent 接入，无需改代码。保存后写入 "
            "~/.config/agentchat/acp.d/ 并立即生效，与无GUI 版本共用。凭证只填环境变量名，勿填明文 Key。"
        ))
        tip.set_wrap(True); tip.set_xalign(0)
        root.append(tip)

        status = Gtk.Label(label="")
        status.set_xalign(0); status.set_wrap(True)
        def set_status(text, color="green"):
            status.set_markup(f'<span foreground="{color}">{text}</span>')

        # ---- 已有自定义 agent 列表 ----
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(list_box)
        scroll.set_min_content_height(150)
        root.append(scroll)

        def refresh_list():
            ch = list_box.get_first_child()
            while ch is not None:
                nxt = ch.get_next_sibling(); list_box.remove(ch); ch = nxt
            customs = agent_bindings.list_custom_agents()
            if not customs:
                lbl = Gtk.Label(label="(暂无自定义 agent)")
                lbl.set_xalign(0); list_box.append(lbl); return
            for p in customs:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                info = Gtk.Label(label=(
                    f"{p.get('id')}  {p.get('label','')}  mode={p.get('mode')}\n"
                    f"  acp_cmd={p.get('acp_cmd','')!r}  cli_cmd={p.get('cli_cmd','')!r}\n"
                    f"  binary_path={p.get('binary_path') or '-'}  bins={p.get('bins')}  aliases={p.get('aliases')}"
                ))
                info.set_xalign(0); info.set_hexpand(True); info.set_wrap(True)
                row.append(info)
                aid = p.get("id", "")
                btn_del = Gtk.Button(label="删除")
                def make_del(t):
                    def _do(b):
                        ok, msg = agent_bindings.remove_custom_agent(t)
                        set_status(msg, "green" if ok else "red")
                        refresh_list()
                    return _do
                btn_del.connect("clicked", make_del(aid))
                row.append(btn_del)
                list_box.append(row)

        # ---- 添加表单 ----
        add_frame = Gtk.Frame(label="添加自定义 agent")
        add_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_box.set_margin_top(10); add_box.set_margin_bottom(10)
        add_box.set_margin_start(10); add_box.set_margin_end(10)
        add_frame.set_child(add_box)
        root.append(add_frame)

        entries = {}
        def add_field(label, key, placeholder=""):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(label=label); lbl.set_width_chars(16); lbl.set_xalign(0)
            e = Gtk.Entry(); e.set_placeholder_text(placeholder); e.set_hexpand(True)
            row.append(lbl); row.append(e); add_box.append(row)
            entries[key] = e

        add_field("ID(必填)", "agent_id", "如 mybot，小写字母数字")
        add_field("显示名", "label", "如 My Custom Bot")
        add_field("模式", "mode", "acp 或 cli，默认 acp")
        add_field("ACP启动命令", "acp_cmd", "如 mybot acp（mode=acp 必填）")
        add_field("CLI命令模板", "cli_cmd", '如 mybot -p "{prompt}"（mode=cli 必填）')
        add_field("可执行路径", "binary_path", "绝对路径，绿色版/非标准目录必备")
        add_field("候选名(bins)", "bins", "多个用英文逗号分隔，如 mybot,mybot-acp")
        add_field("搜索目录", "extra_dirs", "多个用英文逗号分隔")
        add_field("别名", "aliases", "多个用英文逗号分隔")
        add_field("凭证变量名", "cred_env", "如 MYBOT_API_KEY（非明文）")
        add_field("代理变量名", "proxy_env_var", "如 PROXY_URL，留空用默认")

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_add = Gtk.Button(label="保存自定义 agent")
        btn_add.add_css_class("suggested-action")
        def on_add(b):
            aid = entries["agent_id"].get_text().strip()
            kw = {
                "label": entries["label"].get_text().strip(),
                "mode": entries["mode"].get_text().strip() or "acp",
                "acp_cmd": entries["acp_cmd"].get_text().strip(),
                "cli_cmd": entries["cli_cmd"].get_text().strip(),
                "binary_path": entries["binary_path"].get_text().strip(),
                "bins": entries["bins"].get_text().strip(),
                "extra_dirs": entries["extra_dirs"].get_text().strip(),
                "aliases": entries["aliases"].get_text().strip(),
                "cred_env": entries["cred_env"].get_text().strip(),
                "proxy_env_var": entries["proxy_env_var"].get_text().strip(),
            }
            ok, msg = agent_bindings.add_custom_agent(aid, **kw)
            set_status(msg, "green" if ok else "red")
            if ok:
                for e in entries.values():
                    e.set_text("")
                entries["mode"].set_text("acp")
                refresh_list()
        btn_add.connect("clicked", on_add)
        btn_row.append(btn_add)

        btn_close = Gtk.Button(label="关闭")
        btn_close.connect("clicked", lambda b: dlg.close())
        btn_row.append(btn_close)
        add_box.append(btn_row)
        add_box.append(status)

        scroll.set_vexpand(True)
        refresh_list()
        dlg.present()

    # ---------- 辅助操作 ----------
    def _set_status(self, text, color="red"):
        self.status_label.set_markup(f'<span foreground="{color}" font="9">{str(text)}</span>')

    # ---------- 登录界面 ----------

    def create_login_ui(self):
        # 清空现有控件（GTK4 Window 使用 set_child(None)）
        existing = self.login_win.get_child()
        if existing is not None:
            self.login_win.set_child(None)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        vbox.set_homogeneous(False)
        vbox.set_margin_top(30)
        vbox.set_margin_bottom(30)
        vbox.set_margin_start(40)
        vbox.set_margin_end(40)
        vbox.set_halign(Gtk.Align.CENTER)
        vbox.set_valign(Gtk.Align.CENTER)

        # 标题
        title_label = Gtk.Label()
        title_label.set_markup('<span font="18" weight="bold">AgentChat 聊天软件</span>')
        vbox.append(title_label)

        # 服务器地址
        server_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        server_label = Gtk.Label(label="服务器地址：")
        server_label.set_width_chars(12)
        server_label.set_halign(Gtk.Align.START)
        self.server_entry = Gtk.Entry()
        self.server_entry.set_text(self.server_addr)
        self.server_entry.set_width_chars(25)
        server_box.append(server_label)
        server_box.append(self.server_entry)
        vbox.append(server_box)

        # 账户 ID
        id_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        id_label = Gtk.Label(label="账户 ID：")
        id_label.set_width_chars(12)
        id_label.set_halign(Gtk.Align.START)
        self.id_entry = Gtk.Entry()
        self.id_entry.set_width_chars(25)
        id_box.append(id_label)
        id_box.append(self.id_entry)
        vbox.append(id_box)

        # 密码
        pw_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        pw_label = Gtk.Label(label="密码 (可选)：")
        pw_label.set_width_chars(12)
        pw_label.set_halign(Gtk.Align.START)
        self.pw_entry = Gtk.Entry()
        self.pw_entry.set_visibility(False)
        self.pw_entry.set_width_chars(25)
        pw_box.append(pw_label)
        pw_box.append(self.pw_entry)
        vbox.append(pw_box)

        # 唤醒模式选择（与无GUI 的 /wake-mode 共用 wake_mode.json，记住上次选择）
        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        mode_label = Gtk.Label(label="唤醒模式：")
        mode_label.set_width_chars(12)
        mode_label.set_halign(Gtk.Align.START)
        self.wake_mode_combo = Gtk.ComboBoxText()
        for key, text in (("ondemand", "服务端按需拉起（零守护，需同机）"),
                          ("daemon", "守护常驻（agent 可异地）")):
            self.wake_mode_combo.append_text(text)
        try:
            cur_mode = wake_mode.get_mode()
        except Exception:
            cur_mode = wake_mode.DEFAULT_MODE
        self.wake_mode_combo.set_active(0 if cur_mode == "ondemand" else 1)
        mode_box.append(mode_label)
        mode_box.append(self.wake_mode_combo)
        vbox.append(mode_box)

        mode_hint = Gtk.Label(label="daemon 模式：群聊新消息会自动唤醒本账号在群里绑定的全部 agent，@ 不再作唤醒条件，仅用于把任务专一指派给某个 agent；按需=服务端按需拉起，守护=需先运行 agentchat guard start")
        mode_hint.set_halign(Gtk.Align.START)
        mode_hint.set_wrap(True)
        vbox.append(mode_hint)

        # 按钮区域
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_halign(Gtk.Align.CENTER)

        btn_login = Gtk.Button(label="登录")
        btn_login.set_size_request(100, -1)
        btn_login.connect("clicked", lambda b: self.do_login())
        btn_box.append(btn_login)

        btn_register = Gtk.Button(label="注册新账户")
        btn_register.set_size_request(120, -1)
        btn_register.connect("clicked", lambda b: self.do_register())
        btn_box.append(btn_register)

        btn_quit = Gtk.Button(label="退出")
        btn_quit.set_size_request(100, -1)
        btn_quit.connect("clicked", lambda b: self.do_quit())
        btn_box.append(btn_quit)

        vbox.append(btn_box)

        # 状态提示
        self.status_label = Gtk.Label(label="")
        self.status_label.set_markup('<span foreground="red" font="9"></span>')
        vbox.append(self.status_label)

        self.login_win.set_child(vbox)
        self.login_win.present()

    @staticmethod
    def _normalize_addr(addr):
        """规范化服务器地址：去协议头/斜杠，未写端口时补默认端口 8765。"""
        addr = (addr or "").strip()
        for prefix in ("ws://", "wss://", "http://", "https://"):
            if addr.startswith(prefix):
                addr = addr[len(prefix):]
        addr = addr.rstrip("/")
        # 没有冒号说明没写端口（IPv4 / 主机名场景），补默认端口
        if addr and ":" not in addr:
            addr = f"{addr}:8765"
        return addr

    def do_register(self):
        addr = self._normalize_addr(self.server_entry.get_text())
        new_id = self.id_entry.get_text().strip()
        pwd = self.pw_entry.get_text()
        if not addr:
            self._show_error("错误", "服务器地址不能为空")
            return
        if not new_id:
            self._show_error("错误", "账户 ID 不能为空")
            return
        # 与登录保持一致：同步填写框地址
        self.server_addr = addr
        try:
            ws = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
            ws.send(
                json.dumps(
                    {"type": "register", "id": new_id, "password": pwd},
                    ensure_ascii=False,
                )
            )
            resp = json.loads(ws.recv())
            ws.close()
            if resp.get("success"):
                self._show_info(
                    "注册成功",
                    f"账户 ID {new_id} 注册成功！\n请记住此 ID，后续登录使用。",
                )
                self.id_entry.set_text(new_id)
            else:
                self._show_error("注册失败", resp.get("msg", "未知错误"))
        except Exception as e:
            self._show_error("连接失败", f"无法连接服务器 {addr}：{e}")

    def _perform_login(self, server):
        """执行登录，成功后切换到主聊天界面。

        注意：本方法可能运行在工作线程（手动点登录时 do_login 起线程调用）。
        GTK 不是线程安全的，所有涉及控件的操作都必须通过 GLib.idle_add
        切回 GTK 主线程执行，否则会从非主线程操作控件导致崩溃/闪退。
        """
        self.ws = websocket.create_connection(f"ws://{server}/ws", timeout=10)
        self.ws.send(
            json.dumps(
                {
                    "type": "login",
                    "id": self.my_id,
                    "password": self.my_password,
                },
                ensure_ascii=False,
            )
        )
        raw = self.ws.recv()
        resp = json.loads(raw)
        if resp.get("success"):
            # 记住本次登录实际使用的地址（规范化后的 server），供下次启动预填
            save_last_login_addr(server)
            self.running = True
            self.ws.settimeout(0.5)
            # 启动后台接收线程，避免阻塞 GTK 主线程
            self.recv_thread = threading.Thread(target=self._recv_loop, daemon=True)
            self.recv_thread.start()
            # 关键：切/建窗口等 GTK 操作必须回到主线程，避免线程不安全崩溃
            GLib.idle_add(self._on_login_success)
        else:
            msg = str(resp.get("msg", ""))
            GLib.idle_add(self._set_status, f"登录失败：{msg}")
            self.ws.close()
            self.ws = None

    def _on_login_success(self):
        """登录成功后的 UI 切换，只在 GTK 主线程执行（由 idle_add 调度）。"""
        self.login_win.set_visible(False)
        try:
            self.create_main_ui()
        except Exception as e:
            # 如果主界面构建失败，重新显示登录窗口并报错
            self.login_win.set_visible(True)
            self._set_status(f"主界面构建失败：{e}")
            import traceback
            traceback.print_exc()
            return False
        GLib.timeout_add(100, self.poll_messages)
        # 登录后加载保存的会话（不再自动加载全局历史）
        GLib.timeout_add(300, self.load_and_restore_session)
        GLib.timeout_add(600, self.refresh_friends)
        GLib.timeout_add(900, self.refresh_pending_items)
        # daemon 模式：登录即自动拉起守护（等价于 guard start 的效果），
        # 用异步 timeout 执行，避免 subprocess 阻塞 GTK 主线程。
        if wake_mode.get_mode() == "daemon":
            GLib.timeout_add(1200, self._auto_start_guards)
        return False

    def _auto_start_guards(self):
        """daemon 模式登录成功后自动拉起本地绑定账户的 agent 守护。

        等价于在终端执行 `agentchat guard start`：为 bindings.json 里的每个
        账户起一个 role=agent 的常驻客户端，被 @ / 私聊时自己唤醒 agent。
        守护用 start_new_session 脱离本 GUI 会话，GUI 退出后仍常驻。
        """
        def worker():
            try:
                started, skipped, failed = guard_launcher.start_guards(self.server_addr)
                if started:
                    msg = f"守护模式：已自动启动 {len(started)} 个 agent 守护（{', '.join(started)}）"
                    GLib.idle_add(self._set_status, msg)
                    print("[daemon] " + msg)
                elif skipped and not failed:
                    GLib.idle_add(self._set_status, f"守护模式：{len(skipped)} 个 agent 守护已在运行")
                if failed:
                    GLib.idle_add(self._set_status,
                                  f"守护启动失败：{', '.join(failed)}，可在终端手动 agentchat guard start")
            except Exception as e:
                GLib.idle_add(self._set_status, f"自动启动守护失败：{e}")
        threading.Thread(target=worker, daemon=True).start()
        return False  # 只执行一次

    def try_auto_login(self):
        """使用命令行传入的账户ID和密码自动登录。"""
        if not self.my_id:
            return False
        self._set_status(f"正在自动登录账户 {self.my_id}...")
        try:
            self._perform_login(self.server_addr)
        except Exception as e:
            self._set_status(f"连接失败：{e}")
        return False  # 不重复调用

    def do_login(self):
        """手动点击登录按钮时调用。"""
        self.my_id = self.id_entry.get_text().strip()
        self.my_password = self.pw_entry.get_text()
        server = self._normalize_addr(self.server_entry.get_text())

        # 保存唤醒模式选择，下次登录默认沿用（与无GUI /wake-mode 共用同一文件）
        # 注意：GTK4 下 get_active() 有时返回 -1，不能只按 0/非0 判断，否则会把
        # ondemand 误写成 daemon。改用 get_active_text() 按文案判断；读不到就不覆盖。
        try:
            sel_text = self.wake_mode_combo.get_active_text() or ""
            if "按需" in sel_text or "ondemand" in sel_text:
                wake_mode.set_mode("ondemand")
            elif "守护" in sel_text or "daemon" in sel_text:
                wake_mode.set_mode("daemon")
            # 读不到有效选择：保持原配置，不覆盖（避免 -1 误判）
        except Exception:
            pass

        if not self.my_id:
            self._show_error("错误", "账户 ID 不能为空")
            return

        # 关键：把填写框里的地址同步为当前服务器地址，
        # 否则标题栏、断线重连 _reconnect() 仍会用命令行的旧地址。
        self.server_addr = server
        self.server_entry.set_text(server)  # 回显规范化后的地址（如补上 :8765）
        self._set_status("正在连接...")
        threading.Thread(target=self._perform_login_safe, args=(server,), daemon=True).start()

    def _perform_login_safe(self, server):
        """直接执行 WebSocket 登录，失败时在主线程报错。不自动启动后端。"""
        try:
            self._perform_login(server)
        except Exception as e:
            GLib.idle_add(self._set_status, f"连接失败：{e}")

    # ---------- 主聊天界面 ----------

    def create_main_ui(self):
        # 清空现有控件（GTK4 Window 使用 set_child(None)）
        existing = self.login_win.get_child()
        if existing is not None:
            self.login_win.set_child(None)

        self.login_win.set_title(f"AgentChat - {self.my_id}（{self.server_addr}）")
        self.login_win.set_default_size(1000, 650)
        self.login_win.set_resizable(True)

        # 顶部状态栏
        top_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top_box.set_margin_top(5)
        top_box.set_margin_bottom(5)
        top_box.set_margin_start(5)
        top_box.set_margin_end(5)

        lbl_server = Gtk.Label(label=f"服务器：{self.server_addr}")
        lbl_server.set_halign(Gtk.Align.START)
        lbl_user = Gtk.Label(label=f"当前用户：{self.my_id}")
        lbl_user.set_halign(Gtk.Align.START)

        top_box.append(lbl_server)
        top_box.append(lbl_user)

        # 中间左右分栏
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(350)
        paned.set_hexpand(True)
        paned.set_vexpand(True)
        paned.set_resize_start_child(True)
        paned.set_resize_end_child(True)

        # ---------- 左侧：模块切换区域 ----------
        left_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        left_box.set_margin_top(5)
        left_box.set_margin_bottom(5)
        left_box.set_margin_start(5)
        left_box.set_margin_end(5)
        left_box.set_hexpand(True)
        left_box.set_vexpand(True)

        # 模块按钮行
        module_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        module_btn_box.set_margin_bottom(5)

        self.module_buttons = {}
        modules = [
            ("friends", "好友管理"),
            ("groups", "群聊管理"),
            ("unread", "待处理申请"),
            ("system", "系统命令"),
        ]
        for mod_key, mod_label in modules:
            btn = Gtk.Button(label=mod_label)
            btn.set_hexpand(True)
            # 让按钮标签在空间不足时显示省略号，避免被硬性截断
            label = btn.get_child()
            if isinstance(label, Gtk.Label):
                label.set_ellipsize(Pango.EllipsizeMode.END)
                label.set_max_width_chars(6)
            btn.connect("clicked", lambda b, k=mod_key: self.switch_module(k))
            module_btn_box.append(btn)
            self.module_buttons[mod_key] = btn

        left_box.append(module_btn_box)

        # 模块内容容器：使用 Gtk.Stack 管理页面切换
        self.module_stack = Gtk.Stack()
        self.module_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.module_stack.set_transition_duration(200)
        self.module_stack.set_hexpand(True)
        self.module_stack.set_vexpand(True)
        left_box.append(self.module_stack)

        # ---- 区块1：好友管理 ----
        self.friends_block = Gtk.Frame(label="好友管理")
        self.friends_block.set_margin_top(5)
        friend_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        friend_vbox.set_margin_top(5)
        friend_vbox.set_margin_bottom(5)
        friend_vbox.set_margin_start(5)
        friend_vbox.set_margin_end(5)

        scrolled_friends = Gtk.ScrolledWindow()
        scrolled_friends.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled_friends.set_hexpand(True)
        scrolled_friends.set_vexpand(True)
        self.friend_listbox = Gtk.ListBox()
        self.friend_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.friend_listbox.connect("row-activated", self.on_friend_row_activated)
        friend_gesture = Gtk.GestureClick(button=3)
        self.friend_listbox.add_controller(friend_gesture)
        friend_gesture.connect("pressed", self.on_friend_button_press)
        scrolled_friends.set_child(self.friend_listbox)
        friend_vbox.append(scrolled_friends)

        friend_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        btn_refresh_friends = Gtk.Button(label="刷新好友")
        btn_refresh_friends.set_size_request(70, -1)
        btn_refresh_friends.connect("clicked", lambda b: self.refresh_friends())
        btn_search_user = Gtk.Button(label="搜索用户")
        btn_search_user.set_size_request(70, -1)
        btn_search_user.connect("clicked", lambda b: self.show_search_dialog())
        btn_add_friend = Gtk.Button(label="发好友申请")
        btn_add_friend.set_size_request(80, -1)
        btn_add_friend.connect("clicked", lambda b: self.show_addfriend_dialog())
        friend_btn_box.append(btn_refresh_friends)
        friend_btn_box.append(btn_search_user)
        friend_btn_box.append(btn_add_friend)
        friend_vbox.append(friend_btn_box)

        self.friends_block.set_child(friend_vbox)
        self.friends_block.set_hexpand(True)
        self.friends_block.set_vexpand(True)
        self.module_stack.add_titled(self.friends_block, "friends", "好友管理")

        # ---- 区块2：群聊管理 ----
        self.groups_block = Gtk.Frame(label="群聊管理")
        self.groups_block.set_margin_top(5)
        group_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        group_vbox.set_margin_top(5)
        group_vbox.set_margin_bottom(5)
        group_vbox.set_margin_start(5)
        group_vbox.set_margin_end(5)

        scrolled_groups = Gtk.ScrolledWindow()
        scrolled_groups.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled_groups.set_hexpand(True)
        scrolled_groups.set_vexpand(True)
        self.group_listbox = Gtk.ListBox()
        self.group_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.group_listbox.connect("row-activated", self.on_group_row_activated)
        group_gesture = Gtk.GestureClick(button=3)
        self.group_listbox.add_controller(group_gesture)
        group_gesture.connect("pressed", self.on_group_button_press)
        scrolled_groups.set_child(self.group_listbox)
        group_vbox.append(scrolled_groups)

        group_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        btn_create_group = Gtk.Button(label="创建群聊")
        btn_create_group.set_size_request(70, -1)
        btn_create_group.connect("clicked", lambda b: self.show_creategroup_dialog())
        btn_join_group = Gtk.Button(label="加入群聊")
        btn_join_group.set_size_request(70, -1)
        btn_join_group.connect("clicked", lambda b: self.show_joingroup_dialog())
        btn_refresh_groups = Gtk.Button(label="刷新群组")
        btn_refresh_groups.set_size_request(70, -1)
        btn_refresh_groups.connect("clicked", lambda b: self.refresh_groups())
        group_btn_box.append(btn_create_group)
        group_btn_box.append(btn_join_group)
        group_btn_box.append(btn_refresh_groups)
        group_vbox.append(group_btn_box)

        self.groups_block.set_child(group_vbox)
        self.groups_block.set_hexpand(True)
        self.groups_block.set_vexpand(True)
        self.module_stack.add_titled(self.groups_block, "groups", "群聊管理")

        # ---- 区块：待处理申请（好友申请与群组邀请） ----
        self.unread_block = Gtk.Frame(label="待处理申请")
        self.unread_block.set_margin_top(5)
        unread_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        unread_vbox.set_margin_top(5)
        unread_vbox.set_margin_bottom(5)
        unread_vbox.set_margin_start(5)
        unread_vbox.set_margin_end(5)

        # ---------- 待处理好友申请与群组邀请 ----------
        pending_frame = Gtk.Frame(label="待处理申请")
        pending_frame.set_margin_top(5)
        pending_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        pending_vbox.set_margin_top(5)
        pending_vbox.set_margin_bottom(5)
        pending_vbox.set_margin_start(5)
        pending_vbox.set_margin_end(5)

        scrolled_pending = Gtk.ScrolledWindow()
        scrolled_pending.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.pending_listbox = Gtk.ListBox()
        self.pending_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scrolled_pending.set_child(self.pending_listbox)
        pending_vbox.append(scrolled_pending)

        pending_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        btn_refresh_pending = Gtk.Button(label="刷新待处理")
        btn_refresh_pending.set_size_request(80, -1)
        btn_refresh_pending.connect("clicked", lambda b: self.refresh_pending_items())
        pending_btn_box.append(btn_refresh_pending)

        btn_accept_item = Gtk.Button(label="同意选中")
        btn_accept_item.set_size_request(80, -1)
        btn_accept_item.connect("clicked", lambda b: self.accept_selected_item())
        pending_btn_box.append(btn_accept_item)

        btn_reject_item = Gtk.Button(label="拒绝选中")
        btn_reject_item.set_size_request(80, -1)
        btn_reject_item.connect("clicked", lambda b: self.reject_selected_item())
        pending_btn_box.append(btn_reject_item)

        pending_vbox.append(pending_btn_box)
        pending_frame.set_child(pending_vbox)
        unread_vbox.append(pending_frame)

        self.unread_block.set_child(unread_vbox)
        self.unread_block.set_hexpand(True)
        self.unread_block.set_vexpand(True)
        self.module_stack.add_titled(self.unread_block, "unread", "待处理申请")

        # ---- 区块5：系统命令 ----
        self.system_block = Gtk.Frame(label="系统命令")
        self.system_block.set_margin_top(5)
        system_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        system_vbox.set_margin_top(5)
        system_vbox.set_margin_bottom(5)
        system_vbox.set_margin_start(5)
        system_vbox.set_margin_end(5)

        btn_passwd = Gtk.Button(label="修改密码")
        btn_passwd.set_size_request(100, -1)
        btn_passwd.connect("clicked", lambda b: self.show_passwd_dialog())
        system_vbox.append(btn_passwd)

        btn_remove = Gtk.Button(label="删除账户")
        btn_remove.set_size_request(100, -1)
        btn_remove.connect("clicked", lambda b: self.show_remove_dialog())
        system_vbox.append(btn_remove)

        btn_history = Gtk.Button(label="查看历史")
        btn_history.set_size_request(100, -1)
        btn_history.connect("clicked", lambda b: self.send_history())
        system_vbox.append(btn_history)

        btn_binding = Gtk.Button(label="Agent绑定管理")
        btn_binding.set_size_request(130, -1)
        btn_binding.connect("clicked", lambda b: self.show_binding_dialog())
        system_vbox.append(btn_binding)

        btn_collab = Gtk.Button(label="Agent协作设置(链式)")
        btn_collab.set_size_request(150, -1)
        btn_collab.connect("clicked", lambda b: self.show_collab_dialog())
        system_vbox.append(btn_collab)

        btn_acp = Gtk.Button(label="ACP配置目录")
        btn_acp.set_size_request(130, -1)
        btn_acp.connect("clicked", lambda b: self.show_acp_profiles_dialog())
        system_vbox.append(btn_acp)

        self.system_block.set_child(system_vbox)
        self.system_block.set_hexpand(True)
        self.system_block.set_vexpand(True)
        self.module_stack.add_titled(self.system_block, "system", "系统命令")

        # 默认显示好友管理区块（在 Stack 中设置可见子项）
        self.module_stack.set_visible_child_name("friends")
        self.current_module = "friends"

        paned.set_start_child(left_box)

        # ---------- 右侧：消息区域 ----------
        msg_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        msg_frame.set_margin_top(5)
        msg_frame.set_margin_bottom(5)
        msg_frame.set_margin_start(5)
        msg_frame.set_margin_end(5)
        msg_frame.set_hexpand(True)
        msg_frame.set_vexpand(True)

        # agent 工作状态条（"⟳ opencode 正在思考 1:09"），默认隐藏，收到 agent_status 时显示
        self.thinking_label = Gtk.Label(label="")
        self.thinking_label.set_xalign(0)
        self.thinking_label.set_wrap(True)
        self.thinking_label.set_visible(False)
        msg_frame.append(self.thinking_label)

        scrolled_msg = Gtk.ScrolledWindow()
        scrolled_msg.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.msg_text = Gtk.TextView()
        self.msg_text.set_editable(False)
        self.msg_text.set_cursor_visible(False)
        self.msg_buffer = self.msg_text.get_buffer()
        scrolled_msg.set_child(self.msg_text)
        scrolled_msg.set_hexpand(True)
        scrolled_msg.set_vexpand(True)
        msg_frame.append(scrolled_msg)

        paned.set_end_child(msg_frame)

        # 主布局：顶部状态栏 + 中间分栏
        main_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        main_vbox.append(top_box)
        main_vbox.append(paned)
        paned.set_hexpand(True)
        paned.set_vexpand(True)
        main_vbox.set_hexpand(True)
        main_vbox.set_vexpand(True)

        # 底部输入区域
        bottom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.bottom_box = bottom_box  # 保存引用，便于调试/测试布局
        bottom_box.set_margin_top(5)
        bottom_box.set_margin_bottom(5)
        bottom_box.set_margin_start(5)
        bottom_box.set_margin_end(5)
        bottom_box.set_hexpand(True)

        # 跳数：本次群聊对话的链式@上限，人类用户在此设置，随消息经后端透传给所有 agent
        self.chain_limit_spin = Gtk.SpinButton()
        chain_adj = Gtk.Adjustment(value=6, lower=1, upper=12,
                                   step_increment=1, page_increment=1, page_size=0)
        self.chain_limit_spin.set_adjustment(chain_adj)
        self.chain_limit_spin.set_numeric(True)
        self.chain_limit_spin.set_tooltip_text("本次对话的链式@跳数上限（1-12），agent 接力到该跳数即停止")
        bottom_box.append(Gtk.Label(label="跳数:"))
        bottom_box.append(self.chain_limit_spin)

        lbl_to = Gtk.Label(label="发送到：")
        lbl_to.set_tooltip_text("消息发送的目标（群聊会话时自动切换为当前群）")
        bottom_box.append(lbl_to)

        self.to_combo = Gtk.ComboBoxText()
        self.to_combo.append_text("all")
        self.to_combo.set_active(0)
        bottom_box.append(self.to_combo)

        # @ 选择器：列出可被 @ 指派任务的账户 + 好友，点选后把 @ID 插入输入框
        self.at_pick_btn = Gtk.Button(label="@ 选择")
        self.at_pick_btn.set_tooltip_text("选择要 @ 指派任务的账户（含已绑定 agent 的账户），可一次选多个；daemon 模式下新消息已自动唤醒全部 agent，@ 仅作专一任务指派")
        self.at_pick_btn.connect("clicked", lambda b: self.show_at_picker())
        bottom_box.append(self.at_pick_btn)

        # @ 按钮：查看群组成员
        self.at_btn_frame = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.at_btn = Gtk.Button(label="查看群成员")
        self.at_btn.connect("clicked", lambda b: self.show_group_members())
        self.at_btn_frame.append(self.at_btn)
        self.at_btn_frame.set_visible(False)  # 默认隐藏，仅在群聊会话时显示
        bottom_box.append(self.at_btn_frame)

        self.input_entry = Gtk.Entry()
        self.input_entry.connect("activate", lambda e: self.do_send())
        # 输入框占据中间所有剩余空间，窗口缩放时自动伸缩，并把右侧按钮推到边缘
        # 设置较大的最小宽度，避免同排按钮较多时把输入框挤压到点不到
        self.input_entry.set_size_request(280, -1)
        self.input_entry.set_hexpand(True)
        self.input_entry.set_vexpand(False)
        bottom_box.append(self.input_entry)

        btn_send_file = Gtk.Button(label="发送文件")
        btn_send_file.connect("clicked", lambda b: self.do_send_file())
        bottom_box.append(btn_send_file)

        self.btn_screen_share = Gtk.Button(label="服务端屏幕")
        self.btn_screen_share.connect("clicked", lambda b: self.do_toggle_screen_share())
        bottom_box.append(self.btn_screen_share)

        self.btn_local_screen = Gtk.Button(label="本机抓屏")
        self.btn_local_screen.connect("clicked", lambda b: self.do_toggle_local_screen())
        bottom_box.append(self.btn_local_screen)

        btn_send = Gtk.Button(label="发送")
        btn_send.connect("clicked", lambda b: self.do_send())
        bottom_box.append(btn_send)

        # 账户管理按钮（右侧）
        mgmt_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        btn_passwd_mgmt = Gtk.Button(label="修改密码")
        btn_passwd_mgmt.connect("clicked", lambda b: self.show_passwd_dialog())
        mgmt_box.append(btn_passwd_mgmt)

        btn_remove_mgmt = Gtk.Button(label="删除账户")
        btn_remove_mgmt.connect("clicked", lambda b: self.show_remove_dialog())
        mgmt_box.append(btn_remove_mgmt)

        btn_quit_mgmt = Gtk.Button(label="退出")
        btn_quit_mgmt.connect("clicked", lambda b: self.do_logout())
        mgmt_box.append(btn_quit_mgmt)

        bottom_box.append(mgmt_box)
        bottom_box.set_hexpand(True)

        main_vbox.append(bottom_box)
        main_vbox.set_hexpand(True)
        main_vbox.set_vexpand(True)

        self.login_win.set_child(main_vbox)
        # 窗口显示后设置模块
        self.login_win.set_hexpand(True)
        self.login_win.set_vexpand(True)
        self.login_win.set_visible(True)
        self.login_win.present()
        self.module_stack.set_visible_child_name(self.current_module)

    # ---------- 网络通信（主线程单线程设计） ----------

    def _recv_loop(self):
        """后台线程：持续接收 WebSocket 消息并放入队列，不阻塞 GTK 主线程。"""
        my_ws = self.ws  # 本线程只服务创建时的这条连接，避免重连后与新旧线程争抢同一 socket
        while self.running and self.ws is my_ws and my_ws is not None:
            try:
                raw = my_ws.recv()
                if raw is None:
                    break
                self.recv_queue.put(raw)
            except websocket.WebSocketTimeoutException:
                # settimeout(0.5) 下的正常轮询超时，不是断线，继续等待
                continue
            except Exception as e:
                print(f"[AgentChat] 接收线程异常: {e}")
                break
        # 只有仍服务当前连接时，才把运行状态标记为断开（避免旧线程误伤新连接）
        if self.ws is my_ws:
            self.running = False

    def poll_messages(self):
        """主线程定时调用：从队列取出消息并分发到 handle_message。"""
        if not self.running:
            return False

        # 批量处理队列中的所有消息，避免一次只处理一条导致延迟
        processed = 0
        while processed < 50:
            try:
                raw = self.recv_queue.get_nowait()
            except queue.Empty:
                break
            try:
                data = json.loads(raw)
            except Exception:
                continue
            GLib.idle_add(self.handle_message, data)
            processed += 1

        # 如果连接断开了，停止定时器
        if not self.running or self.ws is None:
            return False
        return True  # 继续重复调用

    def handle_message(self, data):
        msg_type = data.get("type", "")

        if msg_type == "login_result":
            if data.get("success"):
                self._append_message("系统", "登录成功", "")
            else:
                self._show_error("登录失败", data.get("msg"))
                self.do_quit()

        elif msg_type == "register_result":
            if data.get("success"):
                self._show_info("注册成功", data.get("msg", "账户注册成功"))
            else:
                self._show_error("注册失败", data.get("msg"))

        elif msg_type == "remove_result":
            if data.get("success"):
                self._show_info("删除成功", data.get("msg", "账户已删除"))
                self.do_quit()
            else:
                self._show_error("删除失败", data.get("msg"))

        elif msg_type == "passwd_result":
            if data.get("success"):
                self._show_info("密码修改", data.get("msg", "密码修改成功"))
            else:
                self._show_error("密码修改失败", data.get("msg"))

        elif msg_type == "pending_requests":
            """登录时收到的待处理好友申请列表"""
            req_ids = data.get("requests", [])
            from_ids = data.get("from_users", [])
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            if req_ids:
                self._append_message(
                    "系统",
                    f"[{t}] 📬 {msg_text}\n",
                )
                for rid, fid in zip(req_ids, from_ids):
                    self._append_message(
                        "系统",
                        f"  申请ID：{rid}  来自：{fid}\n",
                    )
                self._append_message(
                    "系统",
                    "  输入 /accept-friend <申请ID> y 接受，或 /accept-friend <申请ID> n 拒绝\n",
                )
            # 不再弹出对话框提示，仅在消息区域显示

        elif msg_type == "friend_request_notify":
            """实时好友申请通知"""
            from_id = data.get("from", "")
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            req_id = data.get("request_id", 0)
            self._append_message(
                "系统",
                f"[{t}] 📥 好友申请：{msg_text}（来自 {from_id}）\n",
            )
            if req_id > 0:
                self._append_message(
                    "系统",
                    f"  申请ID：{req_id}\n",
                )
            self._append_message(
                "系统",
                "  输入 /accept-friend <申请ID> y 接受，或 /accept-friend <申请ID> n 拒绝\n",
            )
            # 不再弹出对话框提示，仅在消息区域显示

        elif msg_type == "pending_items_result":
            """待处理好友申请与群组邀请列表"""
            if data.get("success"):
                items_json = data.get("content", "[]")
                try:
                    items = json.loads(items_json)
                except Exception:
                    items = []
                if items is None:
                    items = []
                self._update_pending_listbox(items)
            else:
                self._show_error("查询待处理项失败", data.get("msg"))

        elif msg_type == "friend_list_result":
            if data.get("success"):
                self.friends = data.get("friends", [])
                self._update_friend_listbox()
            else:
                self._show_error("好友列表失败", data.get("msg"))

        elif msg_type == "group_list_result":
            if data.get("success"):
                self.groups = data.get("users", [])
                self._update_group_listbox()
            else:
                self._show_error("群组列表失败", data.get("msg"))

        elif msg_type == "group_invite_notify":
            """实时群组邀请通知"""
            from_id = data.get("from", "")
            group_id = data.get("group_id", "")
            invite_id = data.get("request_id", 0)
            group_name = data.get("group_name", group_id)
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            self._append_message(
                "系统",
                f"[{t}] 📨 [群组邀请] {msg_text} (邀请ID：{invite_id})\n"
                f"  输入 /accept-friend <邀请ID> y 接受，或 /accept-friend <邀请ID> n 拒绝\n",
            )
            # 不再弹出对话框提示，仅在消息区域显示
            # 刷新待处理申请列表
            self.refresh_pending_items()

        elif msg_type == "group_invite_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '操作成功')}\n")
                # 刷新待处理申请列表
                self.refresh_pending_items()
            else:
                self._show_error("群组邀请失败", data.get("msg"))

        elif msg_type == "create_group_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '创建成功')}\n")
                self.refresh_groups()
            else:
                self._show_error("创建群聊失败", data.get("msg"))

        elif msg_type == "leave_group_result":
            # 退出群聊：后端确认成功后才刷新群列表，避免前端提前显示已退出的群
            if data.get("success"):
                gid = data.get("group_id", "")
                self._append_message("系统", f"✓ {data.get('msg', '已退出群聊')}\n")
                self.refresh_groups()
                if gid and self.current_session == gid:
                    self.current_session = ""
                    self.session_type = ""
            else:
                self._show_error("退出群聊失败", data.get("msg"))

        elif msg_type == "remove_group_result":
            if data.get("success"):
                gid = data.get("group_id", "")
                self._append_message("系统", f"✓ {data.get('msg', '已解散群聊')}\n")
                self.refresh_groups()
                if gid and self.current_session == gid:
                    self.current_session = ""
                    self.session_type = ""
            else:
                self._show_error("解散群聊失败", data.get("msg"))

        elif msg_type == "join_group_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '已加入群聊')}\n")
                self.refresh_groups()
            else:
                self._show_error("加入群聊失败", data.get("msg"))

        elif msg_type == "delete_friend_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '已删除好友')}\n")
                self.refresh_friends()
            else:
                self._show_error("删除好友失败", data.get("msg"))

        elif msg_type == "add_friend_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '好友申请已发送')}\n")
            else:
                self._show_error("发送好友申请失败", data.get("msg"))

        elif msg_type == "search_result":
            # 后端返回搜索到的用户列表，弹出对话框展示（可直接在结果里发好友申请）
            if data.get("success"):
                users = data.get("users", []) or []
                self._show_search_result_dialog(users, data.get("msg", ""))
            else:
                self._show_error("搜索用户失败", data.get("msg"))

        elif msg_type == "agent_list_result":
            # 常驻 agent 守护账户列表，供 @ 选择器使用。
            # 回包是异步的：如果此刻 @ 选择器正开着，立刻原地重绘，
            # 否则用户第一次打开会看到刚回包前生成的"好友"标签。
            self.agent_accounts = data.get("users", []) or data.get("agents", []) or []
            if self._at_picker_listbox is not None:
                self._refresh_at_picker_rows(self._at_picker_listbox)

        elif msg_type == "kick_group_member_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '已踢出成员')}\n")
            else:
                self._show_error("踢出成员失败", data.get("msg"))

        elif msg_type == "accept_friend_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '操作成功')}\n")
                self.refresh_pending_items()
                self.refresh_friends()
            else:
                self._show_error("接受好友申请失败", data.get("msg"))

        elif msg_type == "reject_friend_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '操作成功')}\n")
                self.refresh_pending_items()
            else:
                self._show_error("拒绝好友申请失败", data.get("msg"))

        elif msg_type == "accept_invite_result":
            if data.get("success"):
                self._append_message("系统", f"✓ {data.get('msg', '操作成功')}\n")
                self.refresh_pending_items()
            else:
                self._show_error("处理群组邀请失败", data.get("msg"))

        elif msg_type == "friend_accepted_notify":
            from_id = data.get("from", "")
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            self._append_message("系统", f"[{t}] ✅ {msg_text}\n")
            self.refresh_pending_items()
            self.refresh_friends()

        elif msg_type == "friend_rejected_notify":
            from_id = data.get("from", "")
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            self._append_message("系统", f"[{t}] ❌ {msg_text}\n")
            self.refresh_pending_items()

        elif msg_type == "group_invite_accepted_notify":
            from_id = data.get("from", "")
            group_id = data.get("group_id", "")
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            self._append_message("系统", f"[{t}] ✅ {msg_text}\n")

        elif msg_type == "group_invite_rejected_notify":
            from_id = data.get("from", "")
            group_id = data.get("group_id", "")
            msg_text = data.get("msg", "")
            t = data.get("time", "")
            self._append_message("系统", f"[{t}] ❌ {msg_text}\n")

        elif msg_type == "group_members_result":
            if data.get("success"):
                members = data.get("users", [])
                group_id = data.get("group_id", "")
                group_name = data.get("group_name", group_id)
                owner_id = data.get("target_id", "")
                # 缓存群组信息，用于右键菜单判断群主
                self.group_info[group_id] = {
                    "group_name": group_name,
                    "owner_id": owner_id,
                }
                self._show_group_members_dialog(group_id, group_name, owner_id, members)
            else:
                self._show_error("查询群组成员失败", data.get("msg"))

        elif msg_type == "history_session_result":
            if data.get("success"):
                msgs = data.get("messages", [])
                self.msg_buffer.set_text("")
                for m in reversed(msgs):
                    self._insert_history_msg(m)
            else:
                self._show_error("会话历史失败", data.get("msg"))

        elif msg_type == "msg":
            self._display_incoming_message(data, is_group=False)

        elif msg_type == "group_msg":
            self._display_incoming_message(data, is_group=True)

        elif msg_type == "agent_status":
            self._on_agent_status(data)

        elif msg_type == "screen_start_result":
            if data.get("success"):
                self._on_screen_start_result(data)
                src = "本机抓屏" if data.get("source") == "client" else "服务端屏幕"
                self._set_status(
                    f"{src}已开启（会话 {data.get('share_id')}，独立截图表存储，30 天后自动清理）"
                )
            else:
                self._set_status(f"开启屏幕共享失败：{data.get('msg')}")
                self._refresh_screen_share_button()

        elif msg_type == "screen_stop_result":
            self.screen_share_id = ""
            self.screen_source = ""
            self._set_status("屏幕共享已结束")
            self._refresh_screen_share_button()

        elif msg_type == "screen_session_notify":
            self._set_status(data.get("content") or "对方开启了屏幕共享")

        elif msg_type == "screen_session_end":
            self._set_status(data.get("content") or "对方结束了屏幕共享")

        elif msg_type == "screen_frame":
            # 帧只存独立 screen_frames 表，不渲染进聊天记录，避免误表现为发给聊天对方
            self._set_status(
                f"已收到本人屏幕帧 #{data.get('frame_id', '')}（独立截图表，未写入聊天记录，"
                "仅本人与指定 Agent 可见）"
            )

        elif msg_type == "history":
            msgs = data.get("messages", [])
            self.msg_buffer.set_text("")
            for m in msgs:
                if m.get("file_url") or m.get("file_id"):
                    self._insert_history_msg(m)
                    continue
                prefix = "[广播]" if m.get("to") == "all" else "[私信]"
                sender = m.get("from", "")
                if sender == self.my_id:
                    sender = "我"
                self._insert_message(
                    f"[{m.get('time')}] {prefix} {sender} -> {m.get('to')}: {m.get('content')}\n",
                    sender_id=m.get("from", ""),
                )

        elif msg_type == "error":
            err_msg = data.get("msg", "")
            # 旧版服务端（未重启加载新二进制）不认识 agent_list，会回
            # “未知消息类型: agent_list”。此处静默忽略：@ 选择器已用本地
            # 绑定表降级列出 agent 账户，无需为此打扰用户。
            if "agent_list" in err_msg:
                return
            self._show_error("错误", err_msg)

    def _insert_history_msg(self, m):
        """在历史记录里插入一条消息（文本或文件链接）。"""
        frm = m.get("from", "")
        to = m.get("to", "")
        content = m.get("content", "")
        t = m.get("time", "")
        file_url = m.get("file_url", "")
        file_id = m.get("file_id", "")
        file_name = m.get("file_name", "")
        file_size = m.get("file_size", 0)
        ftype = m.get("file_type", "file")
        if frm == self.my_id:
            sender = f"我 -> {to}"
        else:
            sender = f"{frm} -> 我"
        if file_url or file_id:
            full_url = self._http_base() + (file_url or f"/file/{file_id}")
            display_name = file_name or content.replace("[文件]", "").strip() or "文件"
            self._append_file_link(sender, display_name, file_size, ftype, full_url, t,
                                   sender_id=frm)
        else:
            self._insert_message(f"[{t}] [私信] {sender}: {content}\n", sender_id=frm)

    def _display_incoming_message(self, data, is_group=False):
        """显示收到的私聊/群聊消息；文件消息显示为可点击链接。"""
        from_id = data.get("from", "")
        to_id = data.get("to", "")
        content = data.get("content", "")
        t = data.get("time", "")
        file_url = data.get("file_url", "")
        file_id = data.get("file_id", "")
        file_name = data.get("file_name", "")
        file_size = data.get("file_size", 0)
        ftype = data.get("file_type", "file")
        msg_type = data.get("msg_type", "")

        if is_group:
            sender_name = f"[群 {to_id}] {from_id}"
        else:
            prefix = "[广播]" if to_id == "all" else "[私信]"
            sender_name = f"{prefix} {from_id}"
        if from_id == self.my_id:
            sender_name = sender_name.replace(from_id, "我", 1)

        # 文件/图片/视频：显示可点击链接
        if file_url or file_id or msg_type in ("image", "video", "file"):
            if file_url:
                full_url = self._http_base() + file_url
            elif file_id:
                full_url = self._http_base() + f"/file/{file_id}"
            else:
                full_url = ""
            display_name = file_name or content.replace("[文件]", "").strip() or "文件"
            if full_url:
                self._append_file_link(sender_name, display_name, file_size, ftype, full_url, t,
                                       sender_id=from_id)
            else:
                self._append_message(sender_name, f"[文件] {display_name}", t, sender_id=from_id)
            return

        # 链式调度可视化：msg_type 形如 chain:N，显示接力跳数标记
        chain_tag = ""
        m = re.match(r'^chain:(\d+)$', str(msg_type or ""))
        if m:
            chain_tag = f"⟦链式第{m.group(1)}跳⟧ "

        # 普通文本（按真实发送账户 ID 着色，不同 agent 一眼区分）
        suffix = f" （-> {to_id}）" if not is_group else ""
        self._append_message(sender_name, f"{chain_tag}{content}{suffix}", t, sender_id=from_id)

    # ---------- agent 工作状态（思考计时） ----------

    def _on_agent_status(self, data):
        """收到 agent_status：thinking/done/error，更新状态字典并刷新显示。

        群聊状态用 group_id/room 作会话 key；私聊状态无群号，后端把 To 设为
        接收方真人，这里回退用 to 作 key，与私聊 current_session(对方账户ID) 对应。
        """
        # 群聊：会话 key 用群号；私聊：无群号，用 from（对方 agent 账户），
        # 与 GUI 私聊 current_session（对方账户ID）一致。
        group_id = data.get("group_id") or data.get("room") or ""
        agent_id = data.get("from") or ""
        if not group_id and agent_id:
            group_id = agent_id
        status = data.get("status") or ""
        detail = data.get("content") or ""
        if not agent_id or status not in ("thinking", "done", "error"):
            return
        slots = self.agent_status.setdefault(group_id, {})
        if status == "thinking":
            # 真实思考状态到达，清掉本地"等待响应"占位
            slots.pop("__waiting__", None)
            slots[agent_id] = {"start": time.time(), "status": "thinking", "detail": detail,
                               "done_at": None}
        else:
            slots.pop("__waiting__", None)  # 终态到达，移除等待占位
            prev = slots.get(agent_id, {})
            start = prev.get("start", time.time())
            elapsed = time.time() - start
            slots[agent_id] = {"start": start, "status": status,
                               "detail": detail or (f"用时 {elapsed:.1f}s"),
                               "done_at": time.time(), "elapsed": elapsed}
        self._refresh_thinking_label()
        # 启动每秒刷新 timer（只启动一次）
        if not self._status_timer_started:
            self._status_timer_started = True
            GLib.timeout_add(1000, self._thinking_tick)

    def _thinking_tick(self):
        """每秒刷新思考计时；返回 True 保持 timer。顺带清理过期的终态项。"""
        now = time.time()
        for gid, slots in list(self.agent_status.items()):
            for aid, st in list(slots.items()):
                done_at = st.get("done_at")
                status = st.get("status")
                # 终态超过 15 秒、或 waiting 占位超过 8 秒 → 清理
                if (done_at and now - done_at > 15) or (status == "waiting" and now - st.get("start", now) > 8):
                    slots.pop(aid, None)
            if not slots:
                self.agent_status.pop(gid, None)
        self._refresh_thinking_label()
        return True  # 保持 timer 常驻，开销可忽略；有状态时更新，无状态时隐藏

    @staticmethod
    def _fmt_elapsed(sec):
        sec = max(0, int(sec))
        return f"{sec // 60}:{sec % 60:02d}"

    def _refresh_thinking_label(self):
        """按当前会话的 agent_status 聚合渲染状态条（含实时 mm:ss）。"""
        label = self.thinking_label
        # 群聊用群号、私聊用对方账户作会话 key（与 _on_agent_status 的 key 一致）
        gid = self.current_session if self.current_session else ""
        slots = self.agent_status.get(gid, {}) if gid else {}
        if not slots:
            label.set_visible(False)
            label.set_text("")
            return

        thinking, finished = [], []
        now = time.time()
        for agent_id, st in slots.items():
            status = st.get("status")
            if status == "thinking":
                elapsed = now - st.get("start", now)
                clock = self._fmt_elapsed(elapsed)
                if elapsed >= 120:
                    thinking.append(f"⟳ {agent_id} 正在思考 {clock} · 可能卡住（>2 分钟）")
                else:
                    thinking.append(f"⟳ {agent_id} 正在思考 {clock}")
            elif status == "waiting":
                # 本地占位，6 秒后若无真实状态则自动消失（避免"疑似卡住"的悬挂提示）
                if now - st.get("start", now) <= 6:
                    thinking.append(f"⟳ {st.get('detail', '等待 agent 响应')}…")
            elif status == "done":
                # done 保留 8 秒便于看到"已完成+用时"，之后自动清除
                if now - st.get("done_at", now) <= 8:
                    finished.append(f"✓ {agent_id} 已完成 · {st.get('detail', '')}")
            elif status == "error":
                if now - st.get("done_at", now) <= 12:
                    finished.append(f"✗ {agent_id} {st.get('detail', '调用失败')}")
        parts = thinking + finished
        if not parts:
            label.set_visible(False)
            label.set_text("")
            return
        label.set_markup("  |  ".join(
            f'<span foreground="#b5830a">{self._esc_markup(p)}</span>' for p in thinking
        ) + ("<br>" if thinking and finished else "") + "<br>".join(
            f'<span foreground="{("#1a7f37" if p.startswith("✓") else "#c0392b")}">{self._esc_markup(p)}</span>'
            for p in finished
        ))
        label.set_visible(True)

    @staticmethod
    def _esc_markup(text):
        """转义 Pango markup 特殊字符，避免 agent 回复里的 < > & 破坏标记。"""
        return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    # ---------- 辅助操作 ----------

    # ---------- 消息区按发送者着色 ----------

    def _get_color_tag(self, color_hex):
        """取得（或懒创建）指定颜色的 TextTag，供不同 agent 的消息区分显示。"""
        tag = self._color_tags.get(color_hex)
        if tag is None:
            tag = self.msg_buffer.create_tag(None, foreground=color_hex)
            self._color_tags[color_hex] = tag
        return tag

    def _sender_color(self, sender_id):
        """按账户 ID 返回稳定颜色；系统/自己/空账户不着色（返回 None 用主题默认色）。

        自己与系统消息无需着色即可辨认，也不应占用 10 个颜色槽位。
        """
        if not sender_id or sender_id in ("系统", "我"):
            return None
        sender_id = str(sender_id)
        if sender_id not in self._sender_color_cache:
            self._sender_color_cache[sender_id] = agent_colors.color_for(sender_id)
        return self._sender_color_cache[sender_id]

    def _insert_colored(self, text, color=None):
        """把 text 插入消息区；若 color 非空则对整段文本套用前景色。"""
        buf = self.msg_buffer
        start_off = buf.get_end_iter().get_offset()
        buf.insert(buf.get_end_iter(), text)
        if color:
            tag = self._get_color_tag(color)
            buf.apply_tag(tag, buf.get_iter_at_offset(start_off), buf.get_end_iter())
        # 滚动到底部
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self.msg_text.scroll_to_mark(mark, 0.0, True, 0.0, 0.0)
        buf.delete_mark(mark)

    def _append_message(self, sender, content, time_str="", sender_id=None):
        # sender_id 为真实 from 账户；缺省时退回 sender 文本。
        # 系统提示（sender == "系统"）不着色，保持默认主题色。
        render_id = sender_id if sender_id is not None else sender
        color = self._sender_color(render_id)
        if time_str:
            text = f"[{time_str}] {sender}: {content}\n"
        else:
            text = f"{sender}: {content}\n"
        self._insert_colored(text, color)

    def _insert_message(self, text, sender_id=None, color=None):
        """兼容旧调用：可传 sender_id 自动取色，或直接传 color 覆盖。"""
        if color is None and sender_id is not None:
            color = self._sender_color(sender_id)
        self._insert_colored(text, color)

    def _update_friend_listbox(self):
        """更新左侧好友列表框"""
        # GTK4：用 get_row_at_index(0) 逐行删除，避免 get_first_child() 误删内部非 row child
        while True:
            row = self.friend_listbox.get_row_at_index(0)
            if row is None:
                break
            self.friend_listbox.remove(row)
        for fid in self.friends:
            row = Gtk.ListBoxRow()
            label = Gtk.Label(label=fid)
            label.set_halign(Gtk.Align.START)
            row.set_child(label)
            row.set_visible(True)
            self.friend_listbox.append(row)
        self.friend_listbox.set_visible(True)

    def _update_group_listbox(self):
        """更新群组列表框"""
        # GTK4：用 get_row_at_index(0) 逐行删除，避免 get_first_child() 误删内部非 row child
        while True:
            row = self.group_listbox.get_row_at_index(0)
            if row is None:
                break
            self.group_listbox.remove(row)
        for gid in self.groups:
            row = Gtk.ListBoxRow()
            label = Gtk.Label(label=gid)
            label.set_halign(Gtk.Align.START)
            row.set_child(label)
            row.set_visible(True)
            self.group_listbox.append(row)
        self.group_listbox.set_visible(True)

    def switch_module(self, module_key):
        """切换左侧显示的模块区块（使用 Gtk.Stack）"""
        # 重置按钮样式（选中的设为不敏感，其余敏感）
        for key, btn in self.module_buttons.items():
            if key == module_key:
                btn.set_sensitive(False)
            else:
                btn.set_sensitive(True)

        # 显示选中的区块
        self.module_stack.set_visible_child_name(module_key)
        self.current_module = module_key

    def refresh_friends(self):
        """刷新好友列表"""
        self.send({"type": "friend_list", "from": self.my_id})

    def refresh_groups(self):
        """刷新群组列表"""
        self.send({"type": "group_list", "from": self.my_id})

    def refresh_pending_items(self):
        """查询待处理好友申请与群组邀请"""
        self.send({"type": "pending_items", "from": self.my_id})

    def _update_pending_listbox(self, items):
        """更新待处理申请列表框"""
        # GTK4：用 get_row_at_index(0) 逐行删除，避免 get_first_child() 误删内部非 row child
        while True:
            row = self.pending_listbox.get_row_at_index(0)
            if row is None:
                break
            self.pending_listbox.remove(row)
        for item in items:
            row = Gtk.ListBoxRow()
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            vbox.set_margin_start(5)
            vbox.set_margin_end(5)

            item_type = item.get("item_type", "")
            from_id = item.get("from_id", "")
            item_id = item.get("id", 0)
            msg_text = item.get("msg", "")
            time_str = item.get("time", "")
            group_id = item.get("group_id", "")
            group_name = item.get("group_name", "")

            if item_type == "friend":
                label_text = f"📥 好友申请：{from_id} 申请加你好友 (申请ID：{item_id})"
            elif item_type == "group_invite":
                label_text = f"📨 群组邀请：{from_id} 邀请你加入 {group_name or group_id} (邀请ID：{item_id})"
            else:
                label_text = f"待处理项：{from_id}"

            lbl_main = Gtk.Label(label=label_text)
            lbl_main.set_halign(Gtk.Align.START)
            vbox.append(lbl_main)

            if msg_text:
                lbl_msg = Gtk.Label(label=msg_text)
                lbl_msg.set_halign(Gtk.Align.START)
                lbl_msg.set_markup(
                    f'<span foreground="gray">{self._esc_markup(msg_text)}</span>'
                )
                vbox.append(lbl_msg)

            lbl_time = Gtk.Label(label=time_str)
            lbl_time.set_halign(Gtk.Align.START)
            lbl_time.set_markup(
                f'<span foreground="gray" font="8">{self._esc_markup(time_str)}</span>'
            )
            vbox.append(lbl_time)

            # 将 item_id 存储在行对象中，供后续同意/拒绝使用
            row.item_id = item_id
            row.item_type = item_type
            row.from_id = from_id
            row.group_id = group_id

            row.set_child(vbox)
            row.set_visible(True)
            self.pending_listbox.append(row)
        self.pending_listbox.set_visible(True)

    def _get_selected_pending_item(self):
        """获取当前选中的待处理项"""
        selection = self.pending_listbox.get_selected_row()
        if not selection:
            self._show_info("提示", "请先在待处理申请列表中选择一项")
            return None
        return selection

    def accept_selected_item(self):
        """同意选中的待处理项（好友申请或群组邀请）"""
        row = self._get_selected_pending_item()
        if not row:
            return
        item_type = getattr(row, 'item_type', '')
        item_id = getattr(row, 'item_id', 0)
        from_id = getattr(row, 'from_id', '')

        # 验证 item_id 有效，否则后端会返回"申请ID缺失"，数据库记录不会删除
        if item_id == 0:
            self._append_message("系统", "错误：无法获取申请ID，请先点击“刷新待处理”重新加载列表\n")
            return

        # 立即从待处理列表移除该行，用户立刻看到消失
        self.pending_listbox.remove(row)

        if item_type == "friend":
            self.send({
                "type": "accept_friend",
                "from": self.my_id,
                "request_id": item_id,
            })
            self._append_message("系统", f"已同意来自 {from_id} 的好友申请\n")
        elif item_type == "group_invite":
            group_id = getattr(row, 'group_id', '')
            self.send({
                "type": "accept_invite",
                "from": self.my_id,
                "request_id": item_id,
                "status": "accept",
            })
            self._append_message("系统", f"已同意来自 {from_id} 的群组邀请 (群:{group_id})\n")
        else:
            self._show_info("提示", "未知的待处理项类型")

    def reject_selected_item(self):
        """拒绝选中的待处理项（好友申请或群组邀请）"""
        row = self._get_selected_pending_item()
        if not row:
            return
        item_type = getattr(row, 'item_type', '')
        item_id = getattr(row, 'item_id', 0)
        from_id = getattr(row, 'from_id', '')

        if item_id == 0:
            self._append_message("系统", "错误：无法获取申请ID，请先点击“刷新待处理”重新加载列表\n")
            return

        self.pending_listbox.remove(row)

        if item_type == "friend":
            self.send({
                "type": "reject_friend",
                "from": self.my_id,
                "request_id": item_id,
            })
            self._append_message("系统", f"已拒绝来自 {from_id} 的好友申请\n")
        elif item_type == "group_invite":
            group_id = getattr(row, 'group_id', '')
            self.send({
                "type": "accept_invite",
                "from": self.my_id,
                "request_id": item_id,
                "status": "reject",
            })
            self._append_message("系统", f"已拒绝来自 {from_id} 的群组邀请 (群:{group_id})\n")
        else:
            self._show_info("提示", "未知的待处理项类型")

    def on_friend_row_activated(self, listbox, row):
        """双击好友：切换到该会话并加载聊天记录"""
        child = row.get_child()
        if not child:
            return
        friend_id = child.get_text()
        self.current_session = friend_id
        self.session_type = "private"
        self._set_combo_active(friend_id)
        self._append_message("系统", f"已切换会话：{friend_id}")
        self.send({"type": "history_session", "from": self.my_id, "to": friend_id})

    def on_friend_button_press(self, gesture, n_press, x, y):
        """好友列表右键菜单（GTK4 Gtk.PopoverMenu + Gio.ActionGroup）"""
        listbox = gesture.get_widget()
        # 获取点击位置的行
        row = listbox.get_row_at_y(int(y))
        if not row:
            return
        listbox.select_row(row)
        child = row.get_child()
        if not child:
            return
        friend_id = child.get_text()

        menu = Gtk.PopoverMenu()
        menu_model = Gio.Menu()
        menu_model.append(f"删除好友：{friend_id}", "app.del-friend")
        menu_model.append(f"邀请入群：{friend_id}", "app.invite-friend")
        menu_model.append("取消", "app.cancel-menu")
        menu.set_menu_model(menu_model)
        menu.set_parent(listbox)

        # 创建 action group 并绑定回调。必须在 popup() 之前注册到 listbox，
        # 否则菜单弹出时查找不到 action，所有选项都会显示为灰色不可点。
        action_group = Gio.SimpleActionGroup.new()
        action_del = Gio.SimpleAction.new("del-friend", None)
        action_del.connect("activate", lambda a, p: self.do_delete_friend(friend_id))
        action_group.add_action(action_del)
        action_inv = Gio.SimpleAction.new("invite-friend", None)
        action_inv.connect("activate", lambda a, p: self.do_invite_friend(friend_id))
        action_group.add_action(action_inv)
        action_can = Gio.SimpleAction.new("cancel-menu", None)
        action_can.connect("activate", lambda a, p: None)
        action_group.add_action(action_can)
        listbox.insert_action_group("app", action_group)
        menu.popup()

        return True

    def on_group_row_activated(self, listbox, row):
        """双击群组：切换到该群聊会话并加载聊天记录"""
        child = row.get_child()
        if not child:
            return
        group_id = child.get_text()
        self.current_session = group_id
        self.session_type = "group"
        self._set_combo_active(group_id)
        self._append_message("系统", f"已切换群聊会话：{group_id}")
        self.send(
            {
                "type": "history_session",
                "from": self.my_id,
                "to": "",
                "room": group_id,
            }
        )
        # 显示 @ 按钮
        self.at_btn_frame.set_visible(True)

    def on_group_button_press(self, gesture, n_press, x, y):
        """群组列表右键菜单（GTK4 Gtk.PopoverMenu + Gio.ActionGroup）"""
        listbox = gesture.get_widget()
        row = listbox.get_row_at_y(int(y))
        if not row:
            return
        listbox.select_row(row)
        child = row.get_child()
        if not child:
            return
        group_id = child.get_text()

        menu = Gtk.PopoverMenu()
        menu_model = Gio.Menu()
        menu_model.append(f"退出群聊：{group_id}", "app.leave-group")
        group_info = self.group_info.get(group_id, {})
        if group_info.get("owner_id") == self.my_id:
            menu_model.append(f"解散群聊：{group_id}", "app.remove-group")
        menu_model.append("取消", "app.cancel-menu")
        menu.set_menu_model(menu_model)
        menu.set_parent(listbox)

        # 创建 action group 并绑定回调。必须在 popup() 之前注册，
        # 否则菜单弹出时查找不到 action，选项全变灰色不可点。
        action_group = Gio.SimpleActionGroup.new()
        action_leave = Gio.SimpleAction.new("leave-group", None)
        action_leave.connect("activate", lambda a, p: self.do_leave_group(group_id))
        action_group.add_action(action_leave)
        if group_info.get("owner_id") == self.my_id:
            action_remove = Gio.SimpleAction.new("remove-group", None)
            action_remove.connect("activate", lambda a, p: self.do_remove_group(group_id))
            action_group.add_action(action_remove)
        action_can = Gio.SimpleAction.new("cancel-menu", None)
        action_can.connect("activate", lambda a, p: None)
        action_group.add_action(action_can)
        listbox.insert_action_group("app", action_group)
        menu.popup()

        return True

    def _set_combo_active(self, target_id):
        """在 ComboBoxText 中设置激活项，如果没有则追加"""
        model = self.to_combo.get_model()
        found = False
        for i in range(model.iter_n_children(None)):
            iter_ = model.iter_nth_child(None, i)
            if model.get_value(iter_, 0) == target_id:
                self.to_combo.set_active(i)
                found = True
                break
        if not found:
            self.to_combo.append_text(target_id)
            self.to_combo.set_active(model.iter_n_children(None) - 1)

    def do_delete_friend(self, friend_id):
        """删除好友"""
        if not friend_id:
            return

        def confirm():
            self.send({"type": "delete_friend", "from": self.my_id, "to": friend_id})
            self._append_message("系统", f"已删除好友：{friend_id}")
            # 如果当前会话是此好友，清空
            if self.current_session == friend_id:
                self.current_session = ""
                self.session_type = ""

        self._ask_yes_no("删除好友", f"确定要删除好友 {friend_id} 吗？", confirm)

    def do_invite_friend(self, friend_id):
        """邀请好友入群"""
        if not friend_id:
            return
        dlg = self._create_modal_window("邀请入群", 350, 180)
        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl = Gtk.Label(label="群组ID：")
        box.append(lbl)
        gid_entry = Gtk.Entry()
        box.append(gid_entry)

        btn_invite = Gtk.Button(label="邀请")
        btn_invite.connect(
            "clicked",
            lambda b: self._do_invite(dlg, friend_id, gid_entry),
        )
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_invite)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    def _do_invite(self, dlg, friend_id, gid_entry):
        gid = gid_entry.get_text().strip()
        if not gid:
            self._show_error("错误", "群组ID不能为空")
            return
        self.send(
            {
                "type": "group_invite",
                "from": self.my_id,
                "to": friend_id,
                "group_id": gid,
            }
        )
        dlg.close()

    def do_leave_group(self, group_id):
        """退出群聊"""
        if not group_id:
            return

        def confirm():
            # 结果提示与列表刷新统一在 handle_message 的 leave_group_result 中处理
            self.send({"type": "leave_group", "from": self.my_id, "group_id": group_id})

        self._ask_yes_no("退出群聊", f"确定要退出群聊 {group_id} 吗？", confirm)

    def do_remove_group(self, group_id):
        """解散群聊（仅群主）"""
        if not group_id:
            return

        def confirm():
            # 结果提示与列表刷新统一在 handle_message 的 remove_group_result 中处理
            self.send({"type": "remove_group", "from": self.my_id, "group_id": group_id})

        self._ask_yes_no(
            "解散群聊", f"确定要解散群聊 {group_id} 吗？\n解散后该群聊将不再存在。", confirm
        )

    def send_add_friend_from_group(self, member_id):
        """从群成员列表发送好友申请"""
        if not member_id:
            return
        if member_id == self.my_id:
            self._show_info("提示", "不能添加自己为好友")
            return
        self.send({"type": "add_friend", "from": self.my_id, "target_id": member_id})
        self._append_message("系统", f"已向 {member_id} 发送好友申请")

    def do_kick_group_member(self, group_id, member_id):
        """踢出群成员（仅群主）"""
        if not group_id or not member_id:
            return

        def confirm():
            self.send(
                {
                    "type": "kick_group_member",
                    "from": self.my_id,
                    "group_id": group_id,
                    "to": member_id,
                }
            )

        self._ask_yes_no(
            "踢出群成员",
            f"确定要将 {member_id} 踢出群聊 {group_id} 吗？",
            confirm,
        )

    def _show_group_members_dialog(self, group_id, group_name, owner_id, members):
        """显示群组成员对话框"""
        dlg = self._create_modal_window(f"群组成员：{group_name}", 450, 350)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(15)
        box.set_margin_bottom(15)
        box.set_margin_start(10)
        box.set_margin_end(10)

        lbl_name = Gtk.Label(label=f"群组名称：{group_name}")
        lbl_name.set_halign(Gtk.Align.START)
        box.append(lbl_name)

        lbl_gid = Gtk.Label(label=f"群组ID：{group_id}")
        lbl_gid.set_halign(Gtk.Align.START)
        box.append(lbl_gid)

        lbl_owner = Gtk.Label(label=f"群主：{owner_id}")
        lbl_owner.set_halign(Gtk.Align.START)
        box.append(lbl_owner)

        lbl_count = Gtk.Label(label=f"成员数：{len(members)}")
        lbl_count.set_halign(Gtk.Align.START)
        box.append(lbl_count)

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        box.append(separator)

        lbl_members = Gtk.Label(label="群组成员：")
        lbl_members.set_halign(Gtk.Align.START)
        box.append(lbl_members)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        member_listbox = Gtk.ListBox()
        member_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        member_gesture = Gtk.GestureClick(button=3)
        member_listbox.add_controller(member_gesture)
        member_gesture.connect("pressed", lambda g, n, x, yy: self._member_button_press(g, n, x, yy, member_listbox, group_id, owner_id))
        for m in members:
            row = Gtk.ListBoxRow()
            marker = " (群主)" if m == owner_id else ""
            label = Gtk.Label(label=f"{m}{marker}")
            label.set_halign(Gtk.Align.START)
            row.set_child(label)
            row.set_visible(True)
            member_listbox.append(row)
        scrolled.set_child(member_listbox)
        box.append(scrolled)

        btn_close = Gtk.Button(label="关闭")
        btn_close.connect("clicked", lambda b: dlg.close())
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        btn_box.set_halign(Gtk.Align.CENTER)
        btn_box.append(btn_close)
        box.append(btn_box)

        dlg.present()

    def _member_button_press(self, gesture, n_press, x, y, member_listbox, group_id, owner_id):
        """群成员列表右键菜单（GTK4 Gtk.PopoverMenu + Gio.ActionGroup）"""
        if n_press != 3:
            return True
        row = member_listbox.get_row_at_y(int(y))
        if not row:
            return True
        member_listbox.select_row(row)
        child = row.get_child()
        if not child:
            return True
        item_text = child.get_text()
        # 去掉 " (群主)" 标记，获取纯账户ID
        member_id = item_text.replace(" (群主)", "")
        if member_id == self.my_id:
            self._show_info("提示", "不能对自己执行此操作")
            return True

        menu = Gtk.PopoverMenu()
        menu_model = Gio.Menu()
        menu_model.append(f"申请好友：{member_id}", "app.add-friend-from-group")
        if owner_id == self.my_id:
            menu_model.append(f"踢出群聊：{member_id}", "app.kick-group-member")
        menu_model.append("取消", "app.cancel-menu")
        menu.set_menu_model(menu_model)
        menu.set_parent(member_listbox)

        # 创建 action group 并绑定回调。必须在 popup() 之前注册，
        # 否则菜单弹出时查找不到 action，选项全变灰色不可点。
        action_group = Gio.SimpleActionGroup.new()
        action_add = Gio.SimpleAction.new("add-friend-from-group", None)
        action_add.connect("activate", lambda a, p: self.send_add_friend_from_group(member_id))
        action_group.add_action(action_add)
        if owner_id == self.my_id:
            action_kick = Gio.SimpleAction.new("kick-group-member", None)
            action_kick.connect("activate", lambda a, p: self.do_kick_group_member(group_id, member_id))
            action_group.add_action(action_kick)
        action_can = Gio.SimpleAction.new("cancel-menu", None)
        action_can.connect("activate", lambda a, p: None)
        action_group.add_action(action_can)
        member_listbox.insert_action_group("app", action_group)
        menu.popup()

        return True

    # ---------- 对话框：搜索用户 ----------

    def show_search_dialog(self):
        dlg = self._create_modal_window("搜索用户", 350, 180)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl = Gtk.Label(label="搜索关键词：")
        box.append(lbl)
        kw_entry = Gtk.Entry()
        box.append(kw_entry)

        def do_search():
            kw = kw_entry.get_text().strip()
            if not kw:
                self._show_error("错误", "关键词不能为空")
                return
            self.send({"type": "search_user", "from": self.my_id, "keyword": kw})
            dlg.close()

        btn_search = Gtk.Button(label="搜索")
        btn_search.connect("clicked", lambda b: do_search())
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_search)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    def _show_search_result_dialog(self, users, summary=""):
        """展示搜索用户的结果列表，每行可直接发送好友申请。"""
        dlg = self._create_modal_window("搜索结果", 380, 320)
        box = dlg.get_child()

        lbl_summary = Gtk.Label(label=summary or f"找到 {len(users)} 个用户")
        lbl_summary.set_halign(Gtk.Align.START)
        lbl_summary.set_wrap(True)
        box.append(lbl_summary)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(200)
        result_listbox = Gtk.ListBox()
        result_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        if users:
            for uid in users:
                row = Gtk.ListBoxRow()
                hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                hbox.set_margin_start(6)
                hbox.set_margin_end(6)
                hbox.set_margin_top(4)
                hbox.set_margin_bottom(4)
                lbl = Gtk.Label(label=uid)
                lbl.set_halign(Gtk.Align.START)
                lbl.set_hexpand(True)
                hbox.append(lbl)
                btn_add = Gtk.Button(label="加好友")
                btn_add.connect("clicked", lambda b, target=uid: self._send_add_friend(target, dlg))
                hbox.append(btn_add)
                row.set_child(hbox)
                row.set_visible(True)
                result_listbox.append(row)
        else:
            empty_row = Gtk.ListBoxRow()
            empty_lbl = Gtk.Label(label="（无匹配用户）")
            empty_lbl.set_halign(Gtk.Align.START)
            empty_row.set_child(empty_lbl)
            result_listbox.append(empty_row)
        scrolled.set_child(result_listbox)
        box.append(scrolled)

        hint = Gtk.Label(label="点击右侧“加好友”直接向该账户发送申请")
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        box.append(hint)

        btn_close = Gtk.Button(label="关闭")
        btn_close.connect("clicked", lambda b: dlg.close())
        box.append(btn_close)

        dlg.present()

    def _send_add_friend(self, target, dlg=None):
        """从搜索结果等场景发送好友申请，发送后关闭来源对话框。"""
        if not target:
            return
        self.send({"type": "add_friend", "from": self.my_id, "target_id": target})
        self._append_message("系统", f"已向 {target} 发送好友申请，等待对方确认\n")
        if dlg is not None:
            dlg.close()

    # ---------- 对话框：发送好友申请 ----------

    def show_addfriend_dialog(self):
        dlg = self._create_modal_window("发送好友申请", 350, 180)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl = Gtk.Label(label="目标账户ID：")
        box.append(lbl)
        target_entry = Gtk.Entry()
        box.append(target_entry)

        def do_add():
            target = target_entry.get_text().strip()
            if not target:
                self._show_error("错误", "目标ID不能为空")
                return
            self.send(
                {"type": "add_friend", "from": self.my_id, "target_id": target}
            )
            dlg.close()

        btn_add = Gtk.Button(label="发送")
        btn_add.connect("clicked", lambda b: do_add())
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_add)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    # ---------- 对话框：创建群聊 ----------

    def show_creategroup_dialog(self):
        dlg = self._create_modal_window("创建群聊", 350, 220)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(15)
        box.set_margin_bottom(15)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl_gid = Gtk.Label(label="群组ID：")
        box.append(lbl_gid)
        gid_entry = Gtk.Entry()
        box.append(gid_entry)

        lbl_name = Gtk.Label(label="群组名称：")
        box.append(lbl_name)
        name_entry = Gtk.Entry()
        box.append(name_entry)

        def do_create():
            gid = gid_entry.get_text().strip()
            gname = name_entry.get_text().strip()
            if not gid or not gname:
                self._show_error("错误", "群组ID和名称不能为空")
                return
            ok = self.send(
                {
                    "type": "create_group",
                    "from": self.my_id,
                    "group_id": gid,
                    "group_name": gname,
                }
            )
            if not ok:
                self._show_error("发送失败", "WebSocket 连接已断开，请重新登录")
                return
            dlg.close()

        btn_create = Gtk.Button(label="创建")
        btn_create.connect("clicked", lambda b: do_create())
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_create)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    # ---------- 对话框：加入群聊 ----------

    def show_joingroup_dialog(self):
        dlg = self._create_modal_window("加入群聊", 350, 180)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl = Gtk.Label(label="群组ID：")
        box.append(lbl)
        gid_entry = Gtk.Entry()
        box.append(gid_entry)

        def do_join():
            gid = gid_entry.get_text().strip()
            if not gid:
                self._show_error("错误", "群组ID不能为空")
                return
            self.send({"type": "join_group", "from": self.my_id, "group_id": gid})
            dlg.close()

        btn_join = Gtk.Button(label="加入")
        btn_join.connect("clicked", lambda b: do_join())
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_join)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    def send_group_invite(self, to_id, group_id):
        """发送群组邀请"""
        if not to_id:
            self._show_error("错误", "好友ID不能为空")
            return
        if not group_id:
            self._show_error("错误", "群组ID不能为空")
            return
        self.send(
            {"type": "group_invite", "from": self.my_id, "to": to_id, "group_id": group_id}
        )

    def send(self, data_dict):
        """主线程发送消息"""
        if not self.running or self.ws is None:
            # 尝试自动重连
            self._reconnect()
            if not self.running or self.ws is None:
                return False
        try:
            self.ws.send(json.dumps(data_dict, ensure_ascii=False))
            return True
        except Exception as e:
            print(f"[AgentChat] 发送失败: {e}")
            self.running = False
            self.ws = None
            # 再次尝试重连
            self._reconnect()
            if not self.running or self.ws is None:
                return False
            try:
                self.ws.send(json.dumps(data_dict, ensure_ascii=False))
                return True
            except Exception as e2:
                print(f"[AgentChat] 重连后发送仍失败: {e2}")
                self.running = False
                self.ws = None
                return False

    def _reconnect(self):
        """尝试重新建立 WebSocket 连接"""
        if not hasattr(self, 'server_addr') or not self.server_addr:
            return
        if self.running and self.ws is not None:
            return
        try:
            self.ws = websocket.create_connection(f"ws://{self.server_addr}/ws", timeout=10)
            # 重新发送登录请求
            login_msg = {
                "type": "login",
                "id": self.my_id,
                "password": self.my_password,
            }
            self.ws.send(json.dumps(login_msg, ensure_ascii=False))
            resp_raw = self.ws.recv()
            resp = json.loads(resp_raw)
            if resp.get("success"):
                self.running = True
                self.ws.settimeout(0.5)
                # 重新启动接收线程
                self.recv_thread = threading.Thread(target=self._recv_loop, daemon=True)
                self.recv_thread.start()
                # 断线时 poll_messages 已因 running=False 停止，重连后必须重启它，
                # 否则队列里的 create_group_result 等响应永远不会被处理
                GLib.timeout_add(100, self.poll_messages)
                # 重新刷新数据
                GLib.timeout_add(300, self.load_and_restore_session)
                GLib.timeout_add(600, self.refresh_friends)
                GLib.timeout_add(900, self.refresh_pending_items)
            else:
                print(f"[AgentChat] 重连登录失败: {resp.get('msg', '未知错误')}")
                self.running = False
                self.ws = None
        except Exception as e:
            print(f"[AgentChat] WebSocket 重连失败: {e}")
            self.running = False
            self.ws = None

    def send_history(self):
        self.send({"type": "history", "limit": 100})

    def _at_picker_data(self):
        """返回 (候选账户, agent账户集合)。本地绑定表读失败时降级为服务端守护列表。"""
        local_agent_accounts = []
        try:
            for b in (agent_bindings.list_bindings() or []):
                acc = b.get("account_id")
                if acc and acc not in local_agent_accounts:
                    local_agent_accounts.append(acc)
        except Exception:
            pass

        # 合并候选：服务端守护账户 + 本地绑定账户 + 好友，去重保序；排除自己
        candidates = []
        for aid in list(self.agent_accounts) + local_agent_accounts + list(self.friends):
            if aid and aid != self.my_id and aid not in candidates:
                candidates.append(aid)
        # 标注 agent：服务端守护 ∪ 本地绑定（本地绑定是单机部署的权威来源）
        agent_ids = set(self.agent_accounts) | set(local_agent_accounts)
        return candidates, agent_ids

    def _refresh_at_picker_rows(self, listbox):
        """（重新）填充 @ 选择器列表。收到 agent_list_result 后也会调用，避免首屏标签滞后。"""
        while True:
            child = listbox.get_first_child()
            if child is None:
                break
            listbox.remove(child)

        candidates, agent_ids = self._at_picker_data()
        if candidates:
            for aid in candidates:
                row = Gtk.ListBoxRow()
                hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                hbox.set_margin_start(6)
                hbox.set_margin_end(6)
                hbox.set_margin_top(3)
                hbox.set_margin_bottom(3)
                tag = "agent" if aid in agent_ids else "好友"
                lbl_id = Gtk.Label(label=f"@{aid}")
                lbl_tag = Gtk.Label(label=f"（{tag}）")
                lbl_tag.set_halign(Gtk.Align.START)
                lbl_id.set_halign(Gtk.Align.START)
                lbl_id.set_hexpand(True)
                hbox.append(lbl_id)
                hbox.append(lbl_tag)
                btn = Gtk.Button(label="插入")
                btn.connect("clicked", lambda b, x=aid: self._insert_at_into_input(x))
                hbox.append(btn)
                row.set_child(hbox)
                row.set_visible(True)
                listbox.append(row)
        else:
            empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            empty_box.set_margin_start(6)
            empty_box.set_margin_end(6)
            note = Gtk.Label(label="暂无可 @ 的账户（好友或常驻 agent）")
            note.set_halign(Gtk.Align.START)
            hint2 = Gtk.Label(label="提示：用『搜索用户』添加好友；启动无GUI客户端后其 agent 会出现在此列表")
            hint2.set_halign(Gtk.Align.START)
            hint2.set_wrap(True)
            empty_box.append(note)
            empty_box.append(hint2)
            empty_row = Gtk.ListBoxRow()
            empty_row.set_child(empty_box)
            listbox.append(empty_row)

    def show_at_picker(self):
        """@ 选择器：列出可被 @ 指派任务的账户 + 好友，点选后把 @ID 插入输入框（支持多选）。"""
        # 打开时请求服务端 agent 守护列表；回包到达后会原地刷新当前选择器，
        # 不再只是"下次打开才生效"。
        self.send({"type": "agent_list", "from": self.my_id})

        dlg = self._create_modal_window("@ 指派任务账户", 360, 380)
        box = dlg.get_child()
        lbl = Gtk.Label(label="点选账户插入 @ID（可多次点选；daemon 模式下新消息已自动唤醒全部 agent，@ 仅作专一任务指派；被 @ 账户专一处理，其他人暂退让）")
        lbl.set_halign(Gtk.Align.START)
        box.append(lbl)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(240)
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._at_picker_listbox = listbox
        self._refresh_at_picker_rows(listbox)
        scrolled.set_child(listbox)
        box.append(scrolled)

        hint = Gtk.Label(label="点“插入”把 @账户ID 加到输入框末尾，可多次点选；daemon 模式下新消息已自动唤醒全部 agent，@ 仅作专一任务指派")
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        box.append(hint)

        btn_refresh = Gtk.Button(label="刷新 agent 列表")
        btn_refresh.connect("clicked", lambda b: self.send({"type": "agent_list", "from": self.my_id}))
        box.append(btn_refresh)

        btn_close = Gtk.Button(label="完成")
        def _close_at_picker(b):
            self._at_picker_listbox = None
            dlg.close()
        btn_close.connect("clicked", _close_at_picker)
        box.append(btn_close)

        def _on_picker_close_request(w):
            self._at_picker_listbox = None
            return False
        dlg.connect("close-request", _on_picker_close_request)

        dlg.present()

    def _insert_at_into_input(self, account_id):
        """把 @账户ID 插入输入框末尾（保留已有内容）。"""
        if not account_id:
            return
        cur = self.input_entry.get_text()
        token = f"@{account_id}"
        if token in cur:
            return
        self.input_entry.set_text((cur.rstrip() + " " + token).strip())
        self.input_entry.grab_focus()

    def show_group_members(self):
        """查看当前群聊成员"""
        group_id = self.current_session
        if not group_id or self.session_type != "group":
            self._show_info("提示", "请先双击群聊进入会话")
            return
        self.send({"type": "group_members", "from": self.my_id, "group_id": group_id})

    def do_send(self):
        content = self.input_entry.get_text().strip()
        if not content:
            return
        to_id = self.to_combo.get_active_text()
        if not to_id:
            self._show_error("错误", "请选择接收者")
            return
        # 根据当前会话类型决定发送方式：
        # 群聊必须走 group_msg 类型，后端才会广播给全体成员并透传 mentions（agent 才能被@唤醒）；
        # 私聊走 say 类型（点对点）。
        if self.session_type == "group":
            mentions = agent_bindings.parse_mentions(content)   # 支持一次 @ 多个用户
            try:
                chain_limit = max(1, min(12, int(self.chain_limit_spin.get_value())))
            except Exception:
                chain_limit = 6
            self.send({
                "type": "group_msg",
                "from": self.my_id,
                "to": to_id,
                "group_id": to_id,
                "content": content,
                "room": to_id,
                "mentions": mentions,
                "chain_limit": chain_limit,   # 本次对话跳数上限，后端透传给 agent
            })
        else:
            self.send({
                "type": "say",
                "from": self.my_id,
                "to": to_id,
                "content": content,
                "room": "main",
            })
        self.current_session = to_id
        self.session_type = "group" if self.session_type == "group" else "private"
        self.input_entry.set_text("")
        self._append_message("我", content, "")

        # 发出带 @ 的群消息后，先给一个"等待响应"提示；真实 thinking 到达后会被覆盖。
        # 空窗期让用户立刻知道消息已发出、agent 即将开始处理，而不是疑似卡住。
        # 私聊发给 agent 账户：同样先显示"等待响应"占位。判断对方是否 agent 用
        # 常驻守护列表 + 本地绑定表（ondemand 模式的 agent 在绑定表里）。
        peer_is_agent = False
        if self.session_type != "group":
            try:
                peer_is_agent = (to_id in (self.agent_accounts or [])) or any(
                    b.get("account_id") == to_id for b in (agent_bindings.list_bindings() or [])
                )
            except Exception:
                peer_is_agent = False

        if (self.session_type == "group" and agent_bindings.parse_mentions(content)) or peer_is_agent:
            gid = to_id
            slots = self.agent_status.setdefault(gid, {})
            if not any(st.get("status") == "thinking" for st in slots.values()):
                slots["__waiting__"] = {"start": time.time(), "status": "waiting",
                                        "detail": "消息已发送，等待 agent 响应"}
                self._refresh_thinking_label()
                if not self._status_timer_started:
                    self._status_timer_started = True
                    GLib.timeout_add(1000, self._thinking_tick)

    # ---------- 文件/图片/视频传输 ----------

    def _http_base(self):
        """从 WS 服务器地址得到 HTTP 基址。"""
        addr = self._normalize_addr(self.server_addr)
        return f"http://{addr}"

    def _file_type_of(self, filename):
        ext = os.path.splitext(filename)[1].lower()
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".heic"):
            return "image"
        if ext in (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv"):
            return "video"
        return "file"

    @staticmethod
    def _human_size(n):
        try:
            n = int(n)
        except Exception:
            return f"{n} B"
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
            n /= 1024.0

    # ---------- 实时屏幕共享（双通道：server 服务端本机 / client 客户端本机，独立截图表） ----------

    def _refresh_screen_share_button(self):
        try:
            active = bool(self.screen_share_id)
            self.btn_screen_share.set_label(
                "停止服务端画面" if active and self.screen_source == "server" else "服务端屏幕"
            )
            self.btn_local_screen.set_label(
                "停止本机抓屏" if active and self.screen_source == "client" else "本机抓屏"
            )
        except Exception:
            pass

    def do_toggle_screen_share(self):
        if self.screen_share_id:
            if self.screen_source == "server":
                self.stop_screen_share()
            else:
                self._show_error("提示", "请先停止本机抓屏")
            return
        self.show_screen_auth_dialog()

    def do_toggle_local_screen(self):
        if self.screen_share_id:
            if self.screen_source == "client":
                self.stop_screen_share()
            else:
                self._show_error("提示", "请先停止服务端屏幕共享")
            return
        self.show_local_screen_dialog()

    @staticmethod
    def _find_screen_capture_script():
        here = os.path.dirname(os.path.abspath(__file__))
        for p in (
            os.path.join(here, "screen_capture.py"),
            "/usr/share/agentchat-client/frontend/screen_capture.py",
            "/usr/share/agentchat/frontend/screen_capture.py",
        ):
            if os.path.isfile(p):
                return p
        return ""

    def show_local_screen_dialog(self):
        """客户端自己发起本机抓屏：无需服务端锁屏密码，仅由本机抓图并上传独立截图表。"""
        if not self.running or self.ws is None:
            self._show_error("错误", "请先登录")
            return
        dlg = self._create_modal_window("本机抓屏（自己发起）", 440, 240)
        box = dlg.get_child()
        box.set_spacing(10)
        box.append(Gtk.Label(
            label="本机抓屏将定时采集当前客户端设备画面并上传独立截图表（30 天清理），"
                  "仅回显本人与指定 Agent，不发给聊天对方；无需服务端锁屏密码。\n"
                  "Agent 会按下面的间隔周期查看并分析画面。",
            wrap=True, halign=Gtk.Align.START,
        ))
        agent_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        agent_box.append(Gtk.Label(label="周期查看截图的 Agent（可空）：", halign=Gtk.Align.START))
        agent_entry = Gtk.Entry()
        agent_entry.set_hexpand(True)
        agent_entry.set_placeholder_text("例如 agent-1，留空则不指派")
        if self.agent_accounts:
            agent_entry.set_text(self.agent_accounts[0])
        agent_box.append(agent_entry)
        box.append(agent_box)

        interval_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        interval_box.append(Gtk.Label(label="Agent 查看间隔（秒，抓拍 2–5 秒）：", halign=Gtk.Align.START))
        interval_entry = Gtk.Entry()
        interval_entry.set_text("20")
        interval_entry.set_width_chars(6)
        interval_box.append(interval_entry)
        box.append(interval_box)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_halign(Gtk.Align.END)
        btn_cancel = Gtk.Button(label="取消")
        btn_ok = Gtk.Button(label="开始抓屏")
        btn_box.append(btn_cancel)
        btn_box.append(btn_ok)
        box.append(btn_box)

        def on_cancel(_b):
            dlg.close()

        def on_ok(_b):
            agent_id = agent_entry.get_text().strip()
            try:
                interval = max(2, min(300, int(interval_entry.get_text().strip() or "20")))
            except ValueError:
                interval = 20
            dlg.close()
            self._start_local_screen_share(agent_id, interval)
            return False

        btn_cancel.connect("clicked", on_cancel)
        btn_ok.connect("clicked", on_ok)
        dlg.present()

    def _start_local_screen_share(self, agent_id="", interval_sec=20):
        # 客户端本机抓屏，自己发起；owner_id = target_id = 发起者本人，无需服务端密码。
        self.send({
            "type": "screen_start",
            "source": "client",
            "from": self.my_id,
            "to": self.my_id,
            "target_id": self.my_id,
            "target_type": "private",
            "agent_id": agent_id,
            "interval_sec": interval_sec,
        })
        self._pending_share = {
            "source": "client", "agent_id": agent_id, "interval_sec": interval_sec,
        }

    def show_screen_auth_dialog(self):
        """开启实时截图前输入服务端所在机器的系统锁屏密码（服务端 PAM 实时校验，无常量）。"""
        if not self.running or self.ws is None:
            self._show_error("错误", "请先登录")
            return
        dlg = self._create_modal_window("服务端系统锁屏口令验证", 440, 260)
        box = dlg.get_child()
        box.set_spacing(10)
        box.append(Gtk.Label(
            label="实时屏幕共享将采集服务端所在机器的画面（独立截图表、30 天清理），"
                  "仅回显本人与指定 Agent、不发给聊天对方，属高危操作。\n"
                  "请输入服务端机器的系统锁屏密码以授权（随服务端系统密码更改而同步变化）。",
            wrap=True, halign=Gtk.Align.START,
        ))
        pw_entry = Gtk.PasswordEntry()
        pw_entry.set_placeholder_text("服务端机器系统锁屏密码")
        pw_entry.connect("activate", lambda e: btn_ok.clicked())
        box.append(pw_entry)

        agent_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        agent_box.append(Gtk.Label(label="周期查看截图的 Agent（可空）：", halign=Gtk.Align.START))
        agent_entry = Gtk.Entry()
        agent_entry.set_hexpand(True)
        agent_entry.set_placeholder_text("例如 agent-1，留空则不指派")
        if self.agent_accounts:
            agent_entry.set_text(self.agent_accounts[0])
        agent_box.append(agent_entry)
        box.append(agent_box)

        interval_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        interval_box.append(Gtk.Label(label="Agent 查看间隔（秒）：", halign=Gtk.Align.START))
        interval_entry = Gtk.Entry()
        interval_entry.set_text("20")
        interval_entry.set_width_chars(6)
        interval_box.append(interval_entry)
        box.append(interval_box)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_halign(Gtk.Align.END)
        btn_cancel = Gtk.Button(label="取消")
        btn_ok = Gtk.Button(label="验证并开启")
        btn_box.append(btn_cancel)
        btn_box.append(btn_ok)
        box.append(btn_box)

        def on_cancel(_b):
            dlg.close()

        def on_ok(_b):
            pw = pw_entry.get_text()
            agent_id = agent_entry.get_text().strip()
            try:
                interval = max(2, min(300, int(interval_entry.get_text().strip() or "20")))
            except ValueError:
                interval = 20
            if not pw:
                self._set_status("请输入服务端机器的系统锁屏密码")
                return
            dlg.close()
            self._start_screen_share(agent_id, interval, pw)
            return False

        btn_cancel.connect("clicked", on_cancel)
        btn_ok.connect("clicked", on_ok)
        dlg.present()

    def _start_screen_share(self, agent_id="", interval_sec=20, password=""):
        # 采集服务端所在机器画面；owner_id = target_id = 发起者本人，不指定聊天对方。
        # 密码只经 WS 交服务端 PAM 实时校验，不落盘、不进聊天记录。
        self.send({
            "type": "screen_start",
            "source": "server",
            "from": self.my_id,
            "to": self.my_id,
            "target_id": self.my_id,
            "target_type": "private",
            "agent_id": agent_id,
            "interval_sec": interval_sec,
            "password": password,
        })
        self._pending_share = {
            "source": "server", "agent_id": agent_id, "interval_sec": interval_sec,
        }

    def _on_screen_start_result(self, data):
        share_id = data.get("share_id", "")
        if not share_id:
            return
        self.screen_share_id = share_id
        self.screen_source = "client" if data.get("source") == "client" else "server"
        self.screen_share_stop.clear()
        if self.screen_source == "client":
            interval = (self._pending_share or {}).get("interval_sec", 20)
            self._local_capture_thread = threading.Thread(
                target=self._local_capture_loop, args=(share_id, interval), daemon=True)
            self._local_capture_thread.start()
        self._refresh_screen_share_button()

    def _local_capture_loop(self, share_id, interval_sec):
        """客户端本机抓屏线程：抓 PNG → POST /screen/upload，独立表、不写聊天记录。"""
        import struct
        script = self._find_screen_capture_script()
        if not script:
            GLib.idle_add(self._set_status, "未找到 screen_capture.py，无法本机抓屏")
            return
        capture_sec = max(2, min(5, interval_sec))
        while not self.screen_share_stop.is_set() and self.screen_share_id == share_id:
            try:
                p = subprocess.run(
                    [sys.executable, script, "720"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                )
                if p.returncode == 0 and p.stdout[:4] == b"\x89PNG" and len(p.stdout) >= 24:
                    width, height = struct.unpack(">II", p.stdout[16:24])
                    resp = requests.post(
                        f"{self._http_base()}/screen/upload",
                        params={"from": self.my_id, "share_id": share_id,
                                "width": width, "height": height},
                        files={"file": (f"screen_{int(time.time())}.png", p.stdout, "image/png")},
                        timeout=(10, 30),
                    )
                    info = resp.json()
                    if not info.get("success"):
                        GLib.idle_add(self._set_status, f"本机抓帧上传失败：{info.get('msg')}")
                else:
                    err = p.stderr.decode("utf-8", "replace").strip()
                    GLib.idle_add(self._set_status, f"本机抓屏失败：{err[:120]}")
            except Exception as e:
                GLib.idle_add(self._set_status, f"本机抓屏异常：{e}")
            self.screen_share_stop.wait(capture_sec)

    def stop_screen_share(self):
        if not self.screen_share_id:
            return
        sid = self.screen_share_id
        self.screen_share_id = ""
        self.screen_source = ""
        self.screen_share_stop.set()
        try:
            self.send({"type": "screen_stop", "from": self.my_id, "share_id": sid})
        except Exception:
            pass
        self._refresh_screen_share_button()

    def do_send_file(self):
        """选择本地文件，HTTP 上传后用 WebSocket 发送文件消息。"""
        if not self.running or self.ws is None:
            self._show_error("错误", "请先登录")
            return
        to_id = self.to_combo.get_active_text()
        if not to_id:
            self._show_error("错误", "请选择接收者")
            return

        # Gtk.FileDialog 是 GTK 4.10 才引入的；Debian 11/12、Ubuntu 22.04 的
        # GTK 4.0–4.8 没有它，必须回退到 GTK4 一直提供的 FileChooserNative。
        if hasattr(Gtk, "FileDialog"):
            dialog = Gtk.FileDialog()
            dialog.set_title("选择要发送的文件（图片 / 视频 / 任意文件）")

            def on_selected(dlg, result):
                try:
                    gfile = dlg.open_finish(result)
                except Exception:
                    return  # 用户取消
                if gfile is None:
                    return
                path = gfile.get_path()
                filename = gfile.get_basename()
                self._upload_and_send(path, filename, to_id)

            dialog.open(self.login_win, None, on_selected, None)
            return

        chooser = Gtk.FileChooserNative.new(
            "选择要发送的文件（图片 / 视频 / 任意文件）",
            self.login_win,
            Gtk.FileChooserAction.OPEN,
            "_打开",
            "_取消",
        )
        self._file_chooser = chooser  # 持有引用，防止响应前被回收

        def on_response(dlg, response):
            self._file_chooser = None
            try:
                if response == Gtk.ResponseType.ACCEPT:
                    gfile = dlg.get_file()
                    if gfile is not None:
                        path = gfile.get_path()
                        if path:
                            self._upload_and_send(path, gfile.get_basename(), to_id)
            finally:
                try:
                    dlg.hide()
                except Exception:
                    pass

        chooser.connect("response", on_response)
        chooser.show()

    def _upload_and_send(self, path, filename, to_id):
        """把文件上传到服务器，成功后发送 WS 文件消息。"""
        self._set_status(f"正在上传 {filename} ...")
        ftype = self._file_type_of(filename)

        def worker():
            try:
                base = self._http_base()
                with open(path, "rb") as f:
                    resp = requests.post(
                        f"{base}/upload",
                        params={"from": self.my_id},
                        files={"file": (filename, f)},
                        timeout=(10, 3600),  # 不限制上传耗时
                    )
                data = resp.json()
                if not data.get("success"):
                    GLib.idle_add(self._set_status, f"上传失败：{data.get('msg')}")
                    return
                # 回到主线程发送 WS 消息并展示
                GLib.idle_add(self._on_file_uploaded, data, to_id)
            except Exception as e:
                GLib.idle_add(self._set_status, f"上传失败：{e}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_file_uploaded(self, info, to_id):
        """上传完成（主线程）：发送文件消息并在本地显示链接。"""
        url = info.get("file_url", "")
        full_url = self._http_base() + url
        ftype = info.get("file_type", "file")
        fname = info.get("file_name", "")
        size = info.get("file_size", 0)
        fid = info.get("file_id", "")

        room = to_id if self.session_type == "group" else "main"
        self.send({
            "type": "say",
            "from": self.my_id,
            "to": to_id,
            "room": room,
            "content": f"[文件] {fname}",
            "msg_type": ftype,
            "file_id": fid,
            "file_name": fname,
            "file_size": size,
            "file_type": ftype,
            "file_url": url,
        })
        self.current_session = to_id
        self._append_file_link("我", fname, size, ftype, full_url)
        self._set_status(f"已发送文件：{fname}")
        return False

    def _append_file_link(self, sender, filename, size, ftype, full_url,
                          time_str="", sender_id=None):
        """在聊天区追加一条可点击的文件链接消息。"""
        icons = {"image": "图片", "video": "视频", "file": "文件"}
        label_text = f"[{icons.get(ftype, '文件')}] {filename} ({self._human_size(size)})"
        prefix = f"[{time_str}] {sender}: " if time_str else f"{sender}: "
        # 发送者前缀按账户着色（自己/系统不着色）
        self._insert_colored(prefix, self._sender_color(
            sender_id if sender_id is not None else sender))
        end_iter = self.msg_buffer.get_end_iter()
        anchor = self.msg_buffer.create_child_anchor(end_iter)
        link = Gtk.LinkButton(label=label_text, uri=full_url)
        link.set_tooltip_text(f"点击打开/下载：{filename}")
        self.msg_text.add_child_at_anchor(link, anchor)
        self.msg_buffer.insert(self.msg_buffer.get_end_iter(), "\n")
        mark = self.msg_buffer.create_mark(None, self.msg_buffer.get_end_iter(), False)
        self.msg_text.scroll_to_mark(mark, 0.0, True, 0.0, 0.0)
        self.msg_buffer.delete_mark(mark)

    # ---------- 账户管理对话框 ----------

    def show_passwd_dialog(self):
        """修改密码对话框"""
        dlg = self._create_modal_window("修改密码", 350, 250)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl_id = Gtk.Label(label="账户 ID：")
        box.append(lbl_id)
        id_entry = Gtk.Entry()
        id_entry.set_text(self.my_id)
        id_entry.set_sensitive(False)
        box.append(id_entry)

        lbl_old = Gtk.Label(label="原密码 (无密码留空)：")
        box.append(lbl_old)
        old_pw_entry = Gtk.Entry()
        old_pw_entry.set_visibility(False)
        box.append(old_pw_entry)

        lbl_new = Gtk.Label(label="新密码：")
        box.append(lbl_new)
        new_pw_entry = Gtk.Entry()
        new_pw_entry.set_visibility(False)
        box.append(new_pw_entry)

        def do_passwd():
            aid = id_entry.get_text().strip()
            old_pw = old_pw_entry.get_text()
            new_pw = new_pw_entry.get_text()
            if not aid:
                self._show_error("错误", "账户 ID 不能为空")
                return
            if not new_pw:
                self._show_error("错误", "新密码不能为空")
                return
            try:
                payload = {
                    "type": "passwd",
                    "id": aid,
                    "old_password": old_pw,
                    "new_password": new_pw,
                }
                self.ws.send(json.dumps(payload, ensure_ascii=False))
                resp = json.loads(self.ws.recv())
                if resp.get("success"):
                    self._show_info("成功", resp.get("msg", "密码修改成功"))
                    dlg.close()
                else:
                    self._show_error("失败", resp.get("msg", "未知错误"))
            except Exception as e:
                self._show_error("错误", f"操作失败：{e}")

        btn_ok = Gtk.Button(label="确定")
        btn_ok.connect("clicked", lambda b: do_passwd())
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_ok)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    def show_remove_dialog(self):
        """删除账户对话框"""
        dlg = self._create_modal_window("删除账户", 350, 200)

        box = dlg.get_child()
        box.set_spacing(10)
        box.set_margin_top(30)
        box.set_margin_bottom(10)
        box.set_margin_start(20)
        box.set_margin_end(20)

        lbl = Gtk.Label()
        lbl.set_markup(
            f'<span font="12" weight="bold">确定要删除账户 {self.my_id} 吗？</span>'
        )
        box.append(lbl)

        lbl_pw = Gtk.Label(label="密码：")
        box.append(lbl_pw)
        pw_entry = Gtk.Entry()
        pw_entry.set_visibility(False)
        box.append(pw_entry)

        def do_remove():
            aid = self.my_id
            pw = pw_entry.get_text()
            try:
                payload = {
                    "type": "remove",
                    "id": aid,
                    "password": pw,
                }
                self.ws.send(json.dumps(payload, ensure_ascii=False))
                resp = json.loads(self.ws.recv())
                if resp.get("success"):
                    self._show_info("成功", resp.get("msg", "账户已删除"))
                    dlg.close()
                    self.do_quit()
                else:
                    self._show_error("失败", resp.get("msg", "未知错误"))
            except Exception as e:
                self._show_error("错误", f"操作失败：{e}")

        btn_remove = Gtk.Button(label="确定删除")
        btn_remove.connect("clicked", lambda b: do_remove())
        btn_cancel = Gtk.Button(label="取消")
        btn_cancel.connect("clicked", lambda b: dlg.close())

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.set_halign(Gtk.Align.CENTER)
        action_box.append(btn_remove)
        action_box.append(btn_cancel)
        box.append(action_box)

        dlg.present()

    def _disconnect(self):
        """断开 WebSocket 连接并停止接收线程/定时器（退出或返回登录时共用）。"""
        self.running = False
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None

    def do_logout(self):
        """返回登录界面：断开连接、保存会话、重置状态并重建登录 UI（不退出程序）。"""
        self.stop_screen_share()
        self._disconnect()
        # 保存当前会话到文件，下次登录自动恢复
        self.save_session()

        # 重置当前登录会话的状态
        self.my_id = ""
        self.my_password = ""
        self.friends = []
        self.groups = []
        self.group_info = {}
        self.current_session = ""
        self.session_type = ""
        self.current_module = "friends"

        # 恢复登录窗口标题与尺寸（登录后曾改成大窗口）
        self.login_win.set_title("AgentChat - 登录")
        self.login_win.set_default_size(500, 380)
        self.login_win.set_resizable(False)
        # create_login_ui 会清空当前 child 并重建登录表单
        self.create_login_ui()

    def do_quit(self):
        """真正退出程序：断开连接、保存会话、关闭窗口并停止主循环。"""
        self._disconnect()
        # 保存当前会话到文件，下次登录自动恢复
        self.save_session()
        self.login_win.close()
        # 停止 GLib 主循环（由 AgentChatApp.run 注入）
        loop = getattr(self, "main_loop", None)
        if loop is not None:
            loop.quit()

    def save_session(self):
        """将当前会话目标和类型保存到本地文件。"""
        import json
        import os

        try:
            # 确保 session_file 基于当前 my_id（配置根跟随 AGENTCHAT_HOME）
            self.session_file = os.path.join(
                CONFIG_DIR, f"session_{self.my_id}.json"
            )
            os.makedirs(os.path.dirname(self.session_file), exist_ok=True)
            data = {
                "current_session": self.current_session,
                "session_type": self.session_type,
            }
            with open(self.session_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception as e:
            print(f"[AgentChat] 保存会话失败: {e}")

    def load_session(self):
        """从本地文件加载保存的会话。"""
        import json
        import os

        try:
            if not os.path.exists(self.session_file):
                return None
            with open(self.session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data
        except Exception as e:
            print(f"[AgentChat] 加载会话失败: {e}")
            return None

    def load_and_restore_session(self):
        """加载上次退出时的会话，并查询该会话的聊天记录。"""
        # 防御：确保主界面已创建（msg_buffer 可用）
        if not hasattr(self, 'msg_buffer') or self.msg_buffer is None:
            return False
        data = self.load_session()
        if not data:
            return False
        session_target = data.get("current_session", "")
        session_type = data.get("session_type", "private")
        if not session_target:
            return False
        self.current_session = session_target
        self.session_type = session_type
        model = self.to_combo.get_model()
        found = False
        for i in range(model.iter_n_children(None)):
            iter_ = model.iter_nth_child(None, i)
            if model.get_value(iter_, 0) == session_target:
                self.to_combo.set_active(i)
                found = True
                break
        if not found:
            self.to_combo.append_text(session_target)
            self.to_combo.set_active(model.iter_n_children(None) - 1)
        if session_type == "group":
            self.at_btn_frame.set_visible(True)
        self._append_message("系统", f"已恢复会话：{session_target}")
        if session_type == "group":
            self.send(
                {
                    "type": "history_session",
                    "from": self.my_id,
                    "to": "",
                    "room": session_target,
                }
            )
        else:
            self.send(
                {"type": "history_session", "from": self.my_id, "to": session_target}
            )
        return False

    def show_error(self, msg):
        self._show_error("错误", msg)


class AgentChatApp:
    """GTK4 应用包装器：使用 Gtk.Window + GLib.MainLoop 运行，避免 Gtk.Application 的命令行文件打开问题"""

    def __init__(self, server_addr, account_id="", password=""):
        self.server_addr = server_addr
        self.account_id = account_id
        self.password = password

    def run(self, argv=None):
        gui = AgentChatGUI(None, self.server_addr, self.account_id, self.password)
        loop = GLib.MainLoop()
        gui.main_loop = loop  # 注入主循环引用，供 do_quit 停止
        loop.run()


def main():
    # 阻断式图形环境预检：gi/GTK4/CJK 字体任一缺失时给出按发行版定制的
    # 安装命令，而不是抛裸堆栈。AGENTCHAT_SKIP_GUI_CHECK=1 可跳过（测试用）。
    if os.environ.get("AGENTCHAT_SKIP_GUI_CHECK") != "1":
        if _GUI_IMPORT_ERROR:
            print("AgentChat GUI 无法启动：图形环境未就绪。\n", file=sys.stderr)
            print(gui_compat.format_diagnostic(), file=sys.stderr)
            print(f"\n  原始错误：{_GUI_IMPORT_ERROR}", file=sys.stderr)
            sys.exit(2)
        if not gui_compat.ensure_gtk4(verbose=True):
            sys.exit(2)

    account_id = sys.argv[1] if len(sys.argv) > 1 else ""
    password = sys.argv[2] if len(sys.argv) > 2 else ""
    # 命令行显式传地址优先；否则用上次登录成功的地址，再退回默认。
    if len(sys.argv) > 3 and sys.argv[3].strip():
        server_addr = sys.argv[3].strip()
    else:
        server_addr = load_last_login_addr() or DEFAULT_SERVER

    app = AgentChatApp(server_addr, account_id, password)
    app.run(["chat_gui.py"])


if __name__ == "__main__":
    main()
