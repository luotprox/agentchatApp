#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""远程服务定义安装器单测 + 脚本/文档静态接入检查。

不访问真实 GitHub、不碰真实 systemd：用临时目录 + 注入的下载器/systemctl mock
验证核心逻辑：
  - URL 安全校验（https 允许 / http 仅本机 / file 拒绝）
  - 源配置解析与 raw URL 拼接（raw_url 直给 / repo+path / repo+ref+path）
  - 内容校验（[Service]、ExecStart、拒绝 HTML、空内容）
  - 占位符渲染与未识别占位符检测
  - 实例化 unit 列表（普通服务 / 模板服务 / 无实例）
  - 安装/卸载清单（写入目标目录、幂等记录、精确删除）
  - agentchat 脚本接入 service 子命令；文档与模板齐全
"""
import contextlib
import io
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
tmp = tempfile.mkdtemp(prefix="service_installer_test_")
os.environ["AGENTCHAT_HOME"] = tmp
import service_installer as s

# --- URL 安全校验 ---
check("https 允许", s.validate_url("https://raw.githubusercontent.com/a/b/main/x.service") is True)
check("http 本机允许", s.validate_url("http://127.0.0.1:8000/x.service") is True)
try:
    s.validate_url("http://example.com/x.service")
    check("http 外站拒绝", False)
except ValueError:
    check("http 外站拒绝", True)
try:
    s.validate_url("file:///etc/passwd")
    check("file 协议拒绝", False)
except ValueError:
    check("file 协议拒绝", True)

# --- 源解析 ---
src1 = s.parse_source_args(["https://raw.githubusercontent.com/u/r/main/systemd/a.service"])
check("raw_url 直给解析", src1 and src1["raw_url"].startswith("https://"))
src2 = s.parse_source_args(["u/r", "systemd/a.service"])
check("仓库+路径解析", src2["repo"] == "u/r" and src2["path"] == "systemd/a.service" and src2["ref"] == "main")
src3 = s.parse_source_args(["u/r", "dev", "systemd/a.service"])
check("仓库+分支+路径解析", src3["ref"] == "dev")
check("无参数表示仅查看", s.parse_source_args([]) is None)
check("raw URL 拼接", s.build_raw_url(src2) == "https://raw.githubusercontent.com/u/r/main/systemd/a.service")
check("raw_url 优先", s.build_raw_url(src1) == src1["raw_url"])

# --- 内容校验 ---
unit_ok = "[Unit]\nDescription=test\n[Service]\nExecStart=/usr/bin/true\n[Install]\nWantedBy=multi-user.target\n"
check("合法 unit 通过", s.validate_service(unit_ok) is True)
for bad, label in [
    ("", "空内容拒绝"),
    ("<html>404</html>", "HTML 错误页拒绝"),
    ("[Unit]\nDescription=x\n", "缺 Service 段拒绝"),
    ("[Service]\nRestart=always\n", "缺 ExecStart 拒绝"),
]:
    try:
        s.validate_service(bad)
        check(label, False)
    except ValueError:
        check(label, True)

# --- 下载（用注入 opener，不联网）---
class _Resp:
    def __init__(self, text):
        self.headers = {"Content-Length": str(len(text.encode("utf-8")))}
        self._data = text.encode("utf-8")
    def read(self, n):
        return self._data[:n]
    def close(self):
        pass

class _Opener:
    def __init__(self, text):
        self.text = text
    def urlopen(self, req, timeout=None):
        return _Resp(self.text)

text = s.download("https://example.com/a.service", opener=_Opener(unit_ok))
check("下载返回文本", text == unit_ok)

# --- 占位符渲染 ---
ctx = {
    "AGENTCHAT_PYTHON": "/opt/venv/bin/python3",
    "AGENTCHAT_CLIENT": "/opt/app/agents/agent_client.py",
    "AGENTCHAT_ADDR": "127.0.0.1:8765",
}
tpl = "ExecStart={{AGENTCHAT_PYTHON}} {{AGENTCHAT_CLIENT}} %i \"\" {{AGENTCHAT_ADDR}}\nX={{UNKNOWN}}"
rendered = s.render_service(tpl, ctx)
check("占位符渲染", rendered.startswith("ExecStart=/opt/venv/bin/python3 /opt/app/agents/agent_client.py %i \"\" 127.0.0.1:8765"))
check("%i 不被渲染", "%i" in rendered)
check("未识别占位符检测", s.unrendered_placeholders(rendered) == ["{{UNKNOWN}}"])

# build_context 不在服务地址文件存在时用默认；0.0.0.0 转回环
with open(s.SERVER_ADDR_FILE, "w", encoding="utf-8") as f:
    f.write("0.0.0.0:9999")
bctx = s.build_context()
check("build_context 地址规范化", bctx["AGENTCHAT_ADDR"] == "127.0.0.1:9999")
check("build_context 路径非空", bctx["AGENTCHAT_CLIENT"].endswith("agent_client.py") and bctx["AGENTCHAT_HOME"] == tmp)

# --- 实例化 unit 列表 ---
check("普通服务单 unit", s._units_to_enable("agentchat.service", ["a", "b"]) == ["agentchat.service"])
check("模板服务实例化", s._units_to_enable("agentchat-guard@.service", ["opencode", "codex"]) ==
      ["agentchat-guard@opencode.service", "agentchat-guard@codex.service"])
check("模板服务无实例保留模板", s._units_to_enable("agentchat-guard@.service", []) == ["agentchat-guard@.service"])

# --- 账户 ID 读取 ---
with open(os.path.join(tmp, "bindings.json"), "w", encoding="utf-8") as f:
    json.dump({"bindings": [
        {"account_id": "opencode"}, {"account_id": "hermes"}, {"account_id": "opencode"},
    ]}, f)
check("账户ID去重保序", s.load_account_ids() == ["opencode", "hermes"])

# --- 安装/卸载（用 mock systemctl，不碰真实 systemd）---
calls = []
def fake_ctl(scope, *args):
    calls.append((scope, args))
    return (True, "")

ok, notes = s.install_service("agentchat-guard@.service", unit_ok, scope="user",
                              start=True, systemctl=fake_ctl, instances=["opencode", "codex"])
check("安装成功", ok is True)
check("写入目标目录", os.path.exists(os.path.join(os.path.expanduser("~/.config/systemd/user"), "agentchat-guard@.service")))
check("enable 两个实例", sum(1 for sc, a in calls if a[0] == "enable") == 2)
check("start 两个实例", sum(1 for sc, a in calls if a[0] == "start") == 2)
inst = s.load_installed()
check("清单记录两个 unit", len(inst.get("services", [])) == 2 and inst.get("scope") == "user")

ok2, notes2 = s.uninstall_service(systemctl=fake_ctl)
check("卸载成功", ok2 is True)
check("卸载后清单清除", not os.path.exists(s.INSTALLED_FILE))
check("卸载后目标文件删除", not os.path.exists(os.path.join(os.path.expanduser("~/.config/systemd/user"), "agentchat-guard@.service")))

# --- 源配置读写 ---
s.save_source(src2)
check("源配置持久化", s.load_source()["repo"] == "u/r")

# --- 系统级安装/卸载（GitHub 远程源 + sudo 提权，不写真实 /etc）---
fake_systemd = {"name": "systemd", "running": True, "detail": "测试"}
sys_calls = []
captured_unit = {}

def fake_sys_runner(cmd, timeout=10):
    sys_calls.append(list(cmd))
    if "install" in cmd:
        stage, target = cmd[-2], cmd[-1]
        captured_unit["stage"] = stage
        captured_unit["target"] = target
        with open(stage, encoding="utf-8") as f:
            captured_unit["text"] = f.read()
    return (0, "")

ok, notes = s.install_system_service("agentchat-guard@.service", unit_ok,
                                     instances=["opencode", "codex"], init=fake_systemd,
                                     runner=fake_sys_runner, euid=1000)
check("系统级安装成功", ok is True)
check("系统级 unit 写入 /etc/systemd/system",
      captured_unit.get("target") == "/etc/systemd/system/agentchat-guard@.service")
check("系统级安装内容为渲染结果", captured_unit.get("text") == unit_ok)
check("系统级安装清理临时文件", not os.path.exists(captured_unit.get("stage", "")))
check("系统级 install 经 sudo", bool(sys_calls) and sys_calls[0][:3] == ["sudo", "--", "install"]
      and sys_calls[0][-1] == "/etc/systemd/system/agentchat-guard@.service")
enables = [c for c in sys_calls if "enable" in c]
starts = [c for c in sys_calls if "start" in c]
check("系统级 enable 两个实例经 sudo",
      len(enables) == 2 and all(c[:4] == ["sudo", "--", "systemctl", "enable"] for c in enables))
check("系统级 start 两个实例经 sudo",
      len(starts) == 2 and all(c[:4] == ["sudo", "--", "systemctl", "start"] for c in starts))
check("系统级 daemon-reload 经 sudo", ["sudo", "--", "systemctl", "daemon-reload"] in sys_calls)
inst_sys = s.load_installed()
check("系统级清单记录 scope 与实例",
      inst_sys.get("scope") == "system"
      and inst_sys.get("services") == ["agentchat-guard@opencode.service", "agentchat-guard@codex.service"])

sys_calls.clear()
ok, notes = s.uninstall_service(runner=fake_sys_runner, euid=1000, systemd_running=True)
check("系统级卸载成功", ok is True)
check("系统级卸载经 sudo 停用/删除",
      ["sudo", "--", "systemctl", "stop", "agentchat-guard@opencode.service"] in sys_calls
      and ["sudo", "--", "rm", "-f", "--", "/etc/systemd/system/agentchat-guard@.service"] in sys_calls)
check("系统级卸载清除清单", not os.path.exists(s.INSTALLED_FILE))

# root 环境直接执行，不再套 sudo
root_calls = []
def root_runner(cmd, timeout=10):
    root_calls.append(list(cmd))
    return (0, "")
ok, notes = s.install_system_service("agentchat-server.service", unit_ok, instances=[],
                                     init=fake_systemd, runner=root_runner, euid=0)
check("root 系统级安装不套 sudo", ok is True and root_calls and all(c[0] != "sudo" for c in root_calls))
s.uninstall_service(runner=root_runner, euid=0, systemd_running=True)
check("root 系统级卸载不套 sudo", any(c[0] == "rm" for c in root_calls))

# 非 systemd 环境拒绝系统级 unit
ok, notes = s.install_system_service("agentchat-server.service", unit_ok,
                                     init={"name": "openrc", "running": True, "detail": "测试"},
                                     runner=fake_sys_runner, euid=1000)
check("非 systemd 拒绝系统级安装", ok is False and any("无法安装系统级" in n for n in notes))

# --- install-system 一步命令（mock 下载与安装器）---
orig_download, orig_install_sys = s.download, s.install_system_service
cmd_captured = {}
def fake_download(url, **kw):
    cmd_captured["url"] = url
    return unit_ok
def fake_install_sys(name, rendered, **kw):
    cmd_captured["name"] = name
    cmd_captured["rendered"] = rendered
    return True, ["mock-installed"]
s.download, s.install_system_service = fake_download, fake_install_sys
try:
    with contextlib.redirect_stdout(io.StringIO()):
        rc = s.cmd_install_system(["u/r", "dev", "systemd/agentchat-guard@.service"])
finally:
    s.download, s.install_system_service = orig_download, orig_install_sys
check("install-system 拼接 raw 地址并调用系统级安装",
      rc == 0
      and cmd_captured.get("url") == "https://raw.githubusercontent.com/u/r/dev/systemd/agentchat-guard@.service"
      and cmd_captured.get("name") == "agentchat-guard@.service"
      and cmd_captured.get("rendered") == unit_ok)
try:
    s.cmd_install_system(["--builtin"])
    check("install-system 拒绝 --builtin", False)
except ValueError:
    check("install-system 拒绝 --builtin", True)

# --- 静态检查：脚本入口 + 文档 + 模板 ---
with open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8") as f:
    script = f.read()
check("脚本含 service 分发", "cmd_service" in script and "service)" in script)
check("脚本含 service_installer 路径", "SERVICE_INSTALLER=" in script)
check("脚本含 install-system 帮助", "service install-system" in script)
check("脚本路径打包友好", "AGENTCHAT_PROJECT" in script and "BASH_SOURCE" in script)
doc = os.path.join(ROOT, "docs", "远程服务定义安装说明.md")
check("主文档存在", os.path.exists(doc))

passed = sum(1 for _, c in results if c)
failed = len(results) - passed
print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(0 if failed == 0 else 1)
