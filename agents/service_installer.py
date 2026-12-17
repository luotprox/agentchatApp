#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 系统层 systemd 服务定义安装器（服务定义可来自 GitHub，也可显式使用内置模板）。

两种服务定义来源
----------------
1. GitHub 远程源（默认）：服务定义托管在用户自己的 GitHub 仓库，安装时下载、校验、
   渲染占位符后再安装。适合独立迭代定义、无需重新打包的场景，命令为
   `agentchat service source ...` + `install`，或一步到位的 `install-system`。
2. 软件内置模板：位于项目 systemd/ 目录，随软件分发，适合开发/开箱即用，
   命令为 `agentchat service install --builtin`。仅在显式指定 --builtin（或
   fetch <模板名>）时使用，远程拉取失败不会自动回退到内置模板。

注意：仓库 docs/ 下的 .service 仅是给人看的示例；安装器只读 GitHub 下载内容或
项目 systemd/ 内置模板，不读取 docs/。

设计目标 / 与 deb 打包的关系
----------------------------
  - 具备开机自启与崩溃重启（systemd 负责）；
  - 服务定义可独立迭代：改 GitHub 上的 .service 即可，无需重新打包；
  - 异地/无人值守部署适用。
系统级（/etc/systemd/system）服务定义需要管理员权限：normal 用户使用
`install-system` 时，下载/校验/渲染仍在当前用户上下文完成（保证读取到本用户的
源配置、绑定表和路径），只有写 unit、systemctl 和卸载删除这一步经 sudo 提权。
不要用 `sudo agentchat service install --system` 整条执行，否则会错误读取 root
的配置目录并丢失当前用户的实例列表。

源配置
------
~/.config/agentchat/service_source.json（可用 AGENTCHAT_HOME 覆盖）：
  {
    "repo": "USER/REPO",          # 仓库简写，二选一
    "ref": "main",                # 分支/tag，默认 main
    "path": "systemd/agentchat-guard.service",  # 仓库内路径
    "raw_url": "",                # 或直接给完整 raw URL（优先）
    "scope": "user"               # user | system
  }

渲染占位符（service 源码里写这些，安装时替换成本机真实值）
--------
  {{AGENTCHAT_PYTHON}}   本机 Python 解释器绝对路径
  {{AGENTCHAT_CLIENT}}   agents/agent_client.py 绝对路径
  {{AGENTCHAT_GUARD}}    agents/guard_launcher.py 绝对路径
  {{AGENTCHAT_PROJECT}}  项目根目录绝对路径
  {{AGENTCHAT_HOME}}     配置目录（~/.config/agentchat）
  {{AGENTCHAT_ADDR}}     客户端连接地址（server_addr，0.0.0.0 规范化为回环）
  {{AGENTCHAT_LISTEN}}   后端监听地址（0.0.0.0:<端口>，从 server_addr 推断）
  {{AGENTCHAT_USER}}     当前系统用户名

命令
----
  source [url | repo [ref] path]   查看/设置远程源
  fetch [模板.service]             下载/读取内置模板+校验+渲染并预览，不安装
  install [--builtin [模板]] [--system]  安装并 enable/start（--system 为系统级）
  install-system [url | repo [ref] path] 从 GitHub 拉取并安装系统级 systemd（自动 sudo）
  uninstall                        停止→disable→删除已安装文件
  status|init                      显示源/已安装清单/服务状态与 init 兼容诊断
  diagnose                         只读诊断运行环境（PID1/bus/socket/容器）
  builtin                          列出内置模板
  linger on|off|status             systemd 用户级 linger（注销后守护仍存活）

安全约束
--------
  - 仅允许 https（http 仅允许 127.0.0.1 / localhost，便于本地测试）
  - 下载大小上限 256KB；正文必须含 [Service] 与 ExecStart=
  - 拒绝 HTML 错误页（404 返回的 index 页面等）
"""
import os
import sys
import json
import re
import socket
import getpass
import tempfile
import subprocess
import urllib.request
import urllib.parse

import init_compat  # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
_PROJECT = os.environ.get("AGENTCHAT_PROJECT") or os.path.dirname(_HERE)
CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
SOURCE_FILE = os.path.join(CONFIG_DIR, "service_source.json")
INSTALLED_FILE = os.path.join(CONFIG_DIR, "service_installed.json")
CACHE_DIR = os.path.join(CONFIG_DIR, "services")
SERVER_ADDR_FILE = os.path.join(CONFIG_DIR, "server_addr")

MAX_BYTES = 256 * 1024
PLACEHOLDER_RE = re.compile(r"\{\{[A-Z_]+\}\}")

# 随软件内置的 systemd 服务模板（开发与开箱即用场景，无需 GitHub 远程源）。
# 只在显式 --builtin / fetch <模板> 时使用；远程拉取失败不会自动回退到内置模板。
BUILTIN_SYSTEMD_DIR = os.path.join(_PROJECT, "systemd")
BUILTIN_SERVICES = ("agentchat-guard@.service", "agentchat-server.service")


# ---------------- 配置目录与源 ----------------

def _ensure_dirs():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)


def _atomic_write(path, text, mode=0o644):
    _ensure_dirs()
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".svc_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def default_source():
    """未配置时的源：给一个明确的占位，提示用户指向自己的仓库。"""
    return {
        "repo": "",
        "ref": "main",
        "path": "systemd/agentchat-guard.service",
        "raw_url": "",
        "scope": "user",
    }


def load_source():
    try:
        with open(SOURCE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        base = default_source()
        base.update(data)
        return base
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default_source()


def save_source(src):
    _atomic_write(SOURCE_FILE, json.dumps(src, ensure_ascii=False, indent=2) + "\n", 0o600)


def parse_source_args(args):
    """把命令参数解析成 source 字典。
      []                          -> None（表示仅查看）
      [raw_url]                   -> raw_url 直给
      [repo, path]                -> repo + 默认 ref + path
      [repo, ref, path]           -> repo + ref + path
    """
    if not args:
        return None
    src = default_source()
    if len(args) == 1 and "://" in args[0]:
        src["raw_url"] = args[0]
        return src
    if len(args) == 2:
        src["repo"], src["path"] = args[0], args[1]
        return src
    if len(args) >= 3:
        src["repo"], src["ref"], src["path"] = args[0], args[1], args[2]
        return src
    raise ValueError("用法：service source [raw_url] 或 [仓库 路径] 或 [仓库 分支 路径]")


def build_raw_url(src):
    """由源配置拼出最终 raw URL。"""
    raw = (src.get("raw_url") or "").strip()
    if raw:
        return raw
    repo = (src.get("repo") or "").strip().strip("/")
    if not repo:
        raise ValueError("尚未配置远程源。用 agentchat service source <仓库> <路径> 设置。")
    ref = (src.get("ref") or "main").strip() or "main"
    path = (src.get("path") or "").strip().lstrip("/")
    if not path:
        raise ValueError("源配置缺少 path（仓库内 service 文件路径）。")
    return f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"


# ---------------- 下载与安全校验 ----------------

def validate_url(url):
    """仅允许 https；http 仅允许本机（测试用）。"""
    p = urllib.parse.urlparse(url)
    if p.scheme == "https":
        return True
    if p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    raise ValueError("服务定义源必须是 https 地址（本地测试可用 http://127.0.0.1）。")


def download(url, timeout=20, opener=None):
    """下载远程文本。opener 可注入以便测试（如 urllib.request.build_opener）。"""
    validate_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "AgentChat-ServiceInstaller/1.0"})
    op = opener or urllib.request
    resp = op.urlopen(req, timeout=timeout)
    try:
        length = resp.headers.get("Content-Length")
        if length and int(length) > MAX_BYTES:
            raise ValueError(f"远程文件过大（{length} 字节 > {MAX_BYTES} 上限）。")
        data = resp.read(MAX_BYTES + 1)
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if len(data) > MAX_BYTES:
        raise ValueError("远程文件超过大小上限。")
    text = data.decode("utf-8", errors="strict")
    return text


def validate_service(text):
    """校验下载内容确实是 systemd unit，而非 HTML 错误页等。"""
    if not text or not text.strip():
        raise ValueError("远程内容为空。")
    stripped = text.lstrip()
    if stripped.startswith("<") or stripped.lower().startswith("<!doctype"):
        raise ValueError("远程返回看起来是 HTML 页面，不是 systemd 服务定义（检查仓库路径/分支）。")
    if "[Service]" not in text:
        raise ValueError("服务定义缺少 [Service] 段。")
    if not re.search(r"^\s*ExecStart\s*=", text, re.MULTILINE):
        raise ValueError("服务定义缺少 ExecStart= 指令。")
    return True


# ---------------- 占位符渲染 ----------------

def build_context():
    """用本机真实路径构造占位符上下文，保证打包到任意目录都能正确渲染。"""
    py = os.environ.get("AGENTCHAT_PYTHON") or sys.executable or "python3"
    addr = "127.0.0.1:8765"
    try:
        with open(SERVER_ADDR_FILE, "r", encoding="utf-8") as f:
            a = f.read().strip()
        if a:
            addr = a
    except (FileNotFoundError, OSError):
        pass
    # 0.0.0.0 是监听地址，不能当连接目标
    if addr.startswith("0.0.0.0:"):
        addr = "127.0.0.1:" + addr.split(":", 1)[1]
    # 后端监听地址：始终监听所有网卡 + 与客户端相同的端口，供异机接入。
    # 端口从（规范化前的）server_addr 推断，缺省 8765。
    raw_addr = "127.0.0.1:8765"
    try:
        with open(SERVER_ADDR_FILE, "r", encoding="utf-8") as f:
            a = f.read().strip()
        if a:
            raw_addr = a
    except (FileNotFoundError, OSError):
        pass
    port = raw_addr.rsplit(":", 1)[-1] if ":" in raw_addr else "8765"
    if not port.isdigit():
        port = "8765"
    listen = f"0.0.0.0:{port}"
    try:
        user = getpass.getuser()
    except Exception:
        user = os.environ.get("USER", "")
    return {
        "AGENTCHAT_PYTHON": py,
        "AGENTCHAT_USER": user,
        "AGENTCHAT_CLIENT": os.path.join(_HERE, "agent_client.py"),
        "AGENTCHAT_GUARD": os.path.join(_HERE, "guard_launcher.py"),
        "AGENTCHAT_PROJECT": _PROJECT,
        "AGENTCHAT_HOME": CONFIG_DIR,
        "AGENTCHAT_ADDR": addr,
        "AGENTCHAT_LISTEN": listen,
    }


def render_service(text, ctx=None):
    """替换 {{KEY}} 占位符；未识别的占位符原样保留并可在安装时提示。"""
    ctx = ctx or build_context()
    out = text
    for key, val in ctx.items():
        out = out.replace("{{" + key + "}}", str(val))
    return out


def unrendered_placeholders(text):
    return sorted(set(PLACEHOLDER_RE.findall(text)))


# ---------------- 安装 / 卸载 / 状态 ----------------

def _systemd_dir(scope):
    if scope == "system":
        return "/etc/systemd/system"
    return os.path.expanduser("~/.config/systemd/user")


def _systemctl(scope, *args):
    """执行 systemctl；返回 (ok, 输出)。无 systemd 时返回 (False, 提示)。"""
    cmd = ["systemctl"]
    if scope != "system":
        cmd.append("--user")
    cmd.extend(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return (r.returncode == 0, (r.stdout or r.stderr).strip())
    except FileNotFoundError:
        return (False, "未找到 systemctl 命令")
    except subprocess.TimeoutExpired:
        return (False, "systemctl 调用超时")


def _service_name(filename):
    base = os.path.basename(filename)
    return base if base.endswith(".service") else base + ".service"


def load_installed():
    try:
        with open(INSTALLED_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def save_installed(info):
    _atomic_write(INSTALLED_FILE, json.dumps(info, ensure_ascii=False, indent=2) + "\n", 0o600)


def load_account_ids():
    """从本地 bindings.json 读去重保序的账户 ID，用于实例化服务的实例名。"""
    ids = []
    path = os.path.join(CONFIG_DIR, "bindings.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        for b in data.get("bindings", []):
            aid = b.get("account_id", "")
            if aid and aid not in ids:
                ids.append(aid)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return ids


def _units_to_enable(name, instances):
    """返回实际要 enable/start 的 unit 列表。
      - 普通服务 xxx.service -> [xxx.service]
      - 模板服务 xxx@.service + instances=[a,b] -> [xxx@a.service, xxx@b.service]
      - 模板服务但无实例 -> [xxx@.service]（仅写入模板，不实例化）
    """
    if "@" in name and instances:
        base = name[:-len(".service")] if name.endswith(".service") else name
        base = base[:-1] if base.endswith("@") else base
        return [f"{base}@{i}.service" for i in instances]
    return [name]


def install_service(filename, rendered, scope="user", start=True, systemctl=None,
                    instances=None, init=None, runner=None):
    """按当前 init 安装远程服务定义。

      systemd：写 unit 并 enable/start；
      非 systemd（OpenRC/runit/sysvinit）：不写 systemd unit，改为在
      ~/.config/agentchat/init/ 生成启动/服务脚本并给出该 init 的启用命令。

      systemctl / init / runner 均可注入（测试用），不碰真实系统服务。
    """
    ctl = systemctl or _systemctl
    init = init or init_compat.detect_init()
    name = _service_name(filename)
    if instances is None:
        instances = load_account_ids()

    notes = []

    # ---- 非 systemd：生成 init 无关脚本，绝不再往 systemd 目录写假 unit ----
    if init.get("name") != "systemd":
        gen = init_compat.generate_launch_scripts(
            rendered, name, instances,
            target_root=os.path.join(CONFIG_DIR, "init"),
        )
        if gen.get("error"):
            return False, [gen["error"]]
        notes.append(f"当前 init 为 {init['name']}（{init.get('detail', '')}），不写 systemd unit。")
        notes.append(f"已在 {os.path.join(CONFIG_DIR, 'init')} 生成 {len(gen['files'])} 个启动脚本（未自动启用）。")
        notes.extend(gen["hints"])
        save_installed({
            "files": gen["files"], "services": [], "scope": scope,
            "template": name, "mode": "non-systemd", "init": init["name"],
            "hints": gen["hints"], "accounts": gen["accounts"],
        })
        return True, notes

    # ---- systemd ----
    target_dir = _systemd_dir(scope)
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, name)
    _atomic_write(target, rendered, 0o644)
    units = _units_to_enable(name, instances)

    has_systemd = init.get("running", os.path.isdir("/run/systemd/system"))
    if not has_systemd:
        notes.append("systemd 未作为 PID 1 运行，已写入 unit 但跳过 enable/start。")
        notes.append("待启用的 unit：" + ", ".join(units))
        save_installed({"files": [target], "services": units, "scope": scope, "template": name})
        return True, notes

    ctl(scope, "daemon-reload")
    for unit in units:
        ok, out = ctl(scope, "enable", unit)
        notes.append(("已启用 " if ok else "启用失败：") + unit + ("" if ok else f" ({out})"))
        if start:
            ok2, out2 = ctl(scope, "start", unit)
            notes.append(("已启动 " if ok2 else "启动失败：") + unit + ("" if ok2 else f" ({out2})"))

    # 用户级 systemd：linger 决定用户注销后守护是否存活。
    if scope != "system":
        ustat = init_compat.systemd_user_status(runner)
        if ustat.get("linger") == "no":
            notes.append("⚠ 用户未开启 linger，注销后守护会被停止；可执行 agentchat service linger on。")
        elif not ustat.get("bus_ok") and ustat.get("bus_detail"):
            notes.append("⚠ 用户级 systemd 不可用：" + ustat["bus_detail"])

    save_installed({"files": [target], "services": units, "scope": scope, "template": name})
    return True, notes


# ---------------- 系统级 systemd 安装（提权路径） ----------------

def _run_cmd(cmd, runner=None, timeout=120):
    """执行外部命令，返回 (returncode, 输出)；runner 可注入用于测试。"""
    if runner is not None:
        rc, out = runner(cmd, timeout=timeout)
        return rc, (out or "")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or r.stderr or "").strip()
    except FileNotFoundError:
        return 127, f"命令不存在：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"命令超时：{cmd[0]}"


def _privileged_argv(argv, euid=None):
    """已是 root 直接执行；普通用户经 sudo 只提权这一条命令。"""
    if euid is None:
        euid = os.geteuid()
    if euid == 0:
        return list(argv)
    # -- 防止后续参数被 sudo 当作选项解析
    return ["sudo", "--"] + list(argv)


def _run_privileged(argv, runner=None, euid=None):
    return _run_cmd(_privileged_argv(argv, euid), runner=runner)


def install_system_service(filename, rendered, start=True, systemctl=None,
                           runner=None, euid=None, instances=None, init=None,
                           target_dir=None):
    """安装系统级 systemd 单元到 /etc/systemd/system（普通用户经 sudo 提权）。

    rendered 必须在调用用户上下文中生成；这里只负责写 unit、daemon-reload、
    enable/start，并把清单记到当前用户配置目录（供 status/uninstall 使用）。
    返回 (ok, notes)，失败原因放在 notes 中；外部命令与权限均可注入测试。
    """
    init = init or init_compat.detect_init()
    if init.get("name") != "systemd":
        return False, [f"当前 init 为 {init.get('name')}（{init.get('detail', '')}），"
                       "无法安装系统级 systemd 单元。"]
    name = _service_name(filename)
    if instances is None:
        instances = load_account_ids()
    units = _units_to_enable(name, instances)
    target_dir = target_dir or _systemd_dir("system")
    target = os.path.join(target_dir, name)
    notes = []

    # 先写普通用户可读的临时文件，再交给 sudo install 落盘：
    # 渲染阶段无需 root，也不会因整条命令 sudo 而误读 root 的配置/绑定表。
    fd, stage = tempfile.mkstemp(prefix="agentchat-unit-", suffix=".service")
    rc, out = 1, ""
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(rendered)
        os.chmod(stage, 0o644)
        rc, out = _run_privileged(["install", "-m", "0644", "--", stage, target],
                                  runner=runner, euid=euid)
    finally:
        try:
            os.unlink(stage)
        except OSError:
            pass
    if rc != 0:
        return False, [f"写入 {target} 失败：{out or f'退出码 {rc}'}"]

    has_systemd = init.get("running", os.path.isdir("/run/systemd/system"))
    if not has_systemd:
        notes.append("systemd 未作为 PID 1 运行，已写入 unit 但跳过 enable/start。")
        notes.append("待启用的 unit：" + ", ".join(units))
        save_installed({"files": [target], "services": units, "scope": "system",
                        "template": name})
        return True, notes

    def priv_ctl(*args):
        if systemctl is not None:
            return systemctl("system", *args)
        rc2, out2 = _run_privileged(["systemctl"] + list(args), runner=runner, euid=euid)
        return rc2 == 0, out2

    ok_reload, out_reload = priv_ctl("daemon-reload")
    if not ok_reload:
        notes.append(f"daemon-reload 失败：{out_reload}")
    for unit in units:
        ok, out = priv_ctl("enable", unit)
        notes.append(("已启用 " if ok else "启用失败：") + unit + ("" if ok else f" ({out})"))
        if start:
            ok2, out2 = priv_ctl("start", unit)
            notes.append(("已启动 " if ok2 else "启动失败：") + unit + ("" if ok2 else f" ({out2})"))

    save_installed({"files": [target], "services": units, "scope": "system",
                    "template": name})
    return True, notes


def uninstall_service(systemctl=None, runner=None, euid=None, systemd_running=None):
    ctl = systemctl or _systemctl
    info = load_installed()
    if not info:
        return False, ["没有已安装的服务定义。"]
    notes = []
    scope = info.get("scope", "user")
    mode = info.get("mode", "systemd")
    if systemd_running is None:
        systemd_running = os.path.isdir("/run/systemd/system")
    has_systemd = mode == "systemd" and systemd_running

    def ctl_any(*args):
        # 系统级单元默认经 sudo 操作；用户级保持原 systemctl --user 路径
        if scope == "system" and systemctl is None:
            rc, out = _run_privileged(["systemctl"] + list(args), runner=runner, euid=euid)
            return rc == 0, out
        return ctl(scope, *args)

    for name in info.get("services", []):
        if has_systemd:
            ctl_any("stop", name)
            ctl_any("disable", name)
            notes.append(f"已停用 {name}")
    for path in info.get("files", []):
        if scope == "system":
            rc, out = _run_privileged(["rm", "-f", "--", path], runner=runner, euid=euid)
            if rc == 0:
                notes.append(f"已删除 {path}")
            else:
                notes.append(f"删除失败 {path}: {out}")
            continue
        try:
            os.unlink(path)
            notes.append(f"已删除 {path}")
        except FileNotFoundError:
            pass
        except OSError as e:
            notes.append(f"删除失败 {path}: {e}")
    if mode == "non-systemd":
        notes.append("已删除非 systemd 启动脚本；init 中的启用项（如 rc-update）需手动移除。")
    if has_systemd:
        ctl_any("daemon-reload")
    try:
        os.unlink(INSTALLED_FILE)
    except OSError:
        pass
    return True, notes


# ---------------- 命令实现 ----------------

def cmd_source(args):
    src = load_source()
    new = parse_source_args(args)
    if new is None:
        print("当前远程服务定义源：")
        print(json.dumps(src, ensure_ascii=False, indent=2))
        try:
            print("解析出的 raw URL：", build_raw_url(src))
        except ValueError as e:
            print("raw URL：", str(e))
        print("\n设置示例：")
        print("  agentchat service source https://raw.githubusercontent.com/USER/REPO/main/systemd/agentchat-guard.service")
        print("  agentchat service source USER/REPO systemd/agentchat-guard.service")
        return
    src.update(new)
    save_source(src)
    print("✓ 已保存远程源：")
    print(json.dumps(src, ensure_ascii=False, indent=2))
    try:
        print("解析出的 raw URL：", build_raw_url(src))
    except ValueError as e:
        print("提示：", str(e))


def _fetch_and_render(src=None, builtin=None):
    """取服务定义并渲染。builtin 为内置模板文件名时直接从软件目录读取。"""
    if builtin:
        raw = load_builtin(builtin)
        if not raw:
            raise ValueError(f"未找到内置服务模板：{builtin}（可用：{', '.join(builtin_service_options())}）")
        validate_service(raw)
        return f"builtin://{builtin}", raw, render_service(raw, build_context())
    src = src or load_source()
    url = build_raw_url(src)
    raw = download(url)
    validate_service(raw)
    ctx = build_context()
    rendered = render_service(raw, ctx)
    return url, raw, rendered


def cmd_fetch(args=None):
    args = list(args or [])
    builtin = args[0] if args and not args[0].startswith("--") and args[0].endswith(".service") else None
    url, raw, rendered = _fetch_and_render(builtin=builtin)
    name = builtin or _service_filename(load_source())
    _atomic_write(os.path.join(CACHE_DIR, name), rendered, 0o644)
    left = unrendered_placeholders(rendered)
    print(f"✓ 已获取并校验：{url}")
    print(f"✓ 已渲染本地路径，缓存到：{os.path.join(CACHE_DIR, name)}")
    if left:
        print("⚠ 未识别的占位符（将原样保留）：" + ", ".join(left))
    print("-" * 50)
    print(rendered)


def builtin_service_options():
    """列出随软件内置的服务模板文件名。"""
    try:
        return sorted(n for n in os.listdir(BUILTIN_SYSTEMD_DIR) if n.endswith(".service"))
    except OSError:
        return []


def load_builtin(name):
    """读取内置模板原文；找不到返回空串。"""
    if not name or "/" in name or ".." in name:
        return ""
    path = os.path.join(BUILTIN_SYSTEMD_DIR, os.path.basename(name))
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (FileNotFoundError, OSError):
        return ""


def _service_filename(src):
    path = src.get("raw_url") or src.get("path") or "agentchat-guard.service"
    name = os.path.basename(urllib.parse.urlparse(path).path) if "://" in path else os.path.basename(path)
    return name or "agentchat-guard.service"


def _source_label(url):
    return "内置模板" if str(url).startswith("builtin://") else "GitHub 远程源"


def _report_system_install(url, name, rendered, accounts, left=None):
    """执行系统级安装并输出结果；返回进程退出码。"""
    ok, notes = install_system_service(name, rendered, start=True, instances=accounts)
    if not ok:
        print("✗ 系统级安装失败：", file=sys.stderr)
        for n in notes:
            print("  - " + n, file=sys.stderr)
        return 1
    print(f"✓ 已从{_source_label(url)}安装系统级 systemd 单元：{url}")
    if "@" in _service_name(name):
        print(f"  实例化账户（来自本地绑定表）：{', '.join(accounts) if accounts else '（绑定表为空，仅写入模板）'}")
    print(f"  目标：{os.path.join(_systemd_dir('system'), _service_name(name))}")
    print("  作用域：system（写入与 systemctl 已按需提权）")
    for n in notes:
        print("  -", n)
    if left:
        print("⚠ 未识别的占位符：" + ", ".join(left))
    return 0


def cmd_install(args):
    scope = "system" if "--system" in args else load_source().get("scope", "user")
    use_builtin = "--builtin" in args
    builtin = None
    if use_builtin:
        # --builtin 后可跟具体模板名，默认用 guard 模板
        for a in args:
            if a.endswith(".service"):
                builtin = a
                break
        builtin = builtin or "agentchat-guard@.service"
    url, raw, rendered = _fetch_and_render(builtin=builtin)
    src = load_source()
    name = builtin or _service_filename(src)
    left = unrendered_placeholders(rendered)
    accounts = load_account_ids()
    if scope == "system":
        return _report_system_install(url, name, rendered, accounts, left)
    ok, notes = install_service(name, rendered, scope=scope, start=True, instances=accounts)
    installed = load_installed()
    print(f"✓ 已从{_source_label(url)}安装服务定义：{url}")
    if "@" in _service_name(name):
        print(f"  实例化账户（来自本地绑定表）：{', '.join(accounts) if accounts else '（绑定表为空，仅写入模板）'}")
    if installed.get("mode") == "non-systemd":
        print(f"  生成目录：{os.path.join(CONFIG_DIR, 'init')}（未自动启用，按下方提示操作）")
        print(f"  init 类型：{installed.get('init', 'unknown')}")
    else:
        print(f"  目标：{os.path.join(_systemd_dir(scope), _service_name(name))}")
        print(f"  作用域：{scope}")
    for n in notes:
        print("  -", n)
    if left:
        print("⚠ 未识别的占位符：" + ", ".join(left))
    return 0


def cmd_install_system(args):
    """从 GitHub 远程源一步安装系统级 systemd 单元。

    源码参数同 service source（raw URL 或 仓库 [分支] 路径），不传则用已保存源；
    传入的源只是本次使用，不覆盖已保存配置。当前用户上下文完成下载/校验/渲染，
    写 /etc/systemd/system 与 systemctl 时按需 sudo。
    """
    args = list(args or [])
    if "--builtin" in args:
        raise ValueError("install-system 仅支持 GitHub 远程源；内置模板请用："
                         "agentchat service install --builtin --system")
    unknown = [a for a in args if a.startswith("--")]
    if unknown:
        raise ValueError("install-system 不支持的选项：" + ", ".join(unknown))
    src = parse_source_args(args) if args else load_source()
    url, raw, rendered = _fetch_and_render(src)
    name = _service_filename(src)
    accounts = load_account_ids()
    return _report_system_install(url, name, rendered, accounts,
                                  unrendered_placeholders(rendered))


def cmd_uninstall():
    ok, notes = uninstall_service()
    if not ok:
        print(notes[0] if notes else "无需卸载。")
        return
    print("✓ 已卸载远程安装的服务定义：")
    for n in notes:
        print("  -", n)


def _socket_listening(path):
    """判断某 AF_UNIX socket 是否有进程监听（只读，连不上即视为无服务）。"""
    if not path or not os.path.exists(path):
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            s.connect(path)
            return True
        finally:
            s.close()
    except OSError:
        return False


def diagnose_detail(runner=None):
    """只读诊断 systemd 用户级 bus 连通性，返回结构化结果。

    检查项对齐人工排查清单：PID1、/run/systemd/system、XDG_RUNTIME_DIR、
    DBUS 地址、private/bus socket、systemctl --user 握手、loginctl 状态、
    systemd --user 进程、容器 cgroup 特征。所有项均为只读。
    """
    init = init_compat.detect_init()
    ustat = init_compat.systemd_user_status(runner)

    uid = os.getuid()
    xdg = os.environ.get("XDG_RUNTIME_DIR", "")
    dbus_addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    runtime = xdg or f"/run/user/{uid}"
    private = os.path.join(runtime, "systemd", "private")
    bus_sock = os.path.join(runtime, "bus")

    # PID1（容器里常不是 systemd）
    pid1 = ""
    try:
        with open("/proc/1/comm", "r", encoding="utf-8") as f:
            pid1 = f.read().strip()
    except OSError:
        pass

    # 容器特征：cgroup 或容器标记文件
    container = False
    container_hint = ""
    try:
        with open("/proc/1/cgroup", "r", encoding="utf-8") as f:
            cg = f.read()
        if re.search(r"docker|containerd|lxc|kubepods|/cosmic-files-applet\.scope", cg):
            container = True
            container_hint = "PID1 cgroup 位于某个 scope 内，疑似容器/沙箱 namespace 隔离"
    except OSError:
        pass
    for marker in ("/.dockerenv", "/run/.containerenv"):
        if os.path.exists(marker):
            container = True
            container_hint = f"检测到容器标记 {marker}"

    # systemd --user 进程
    user_proc = ""
    if runner is None:
        try:
            r = subprocess.run(["ps", "-u", str(uid), "-o", "pid=,comm=", ],
                               capture_output=True, text=True, timeout=5)
            for line in (r.stdout or "").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] in ("systemd",):
                    user_proc = parts[0]
                    break
        except (OSError, subprocess.SubprocessError):
            pass

    checks = [
        {"name": "init 系统", "ok": init.get("name") == "systemd" and init.get("running"),
         "value": f"{init.get('name')}（{init.get('detail', '')}）"},
        {"name": "PID 1", "ok": pid1 == "systemd", "value": pid1 or "未知"},
        {"name": "/run/systemd/system", "ok": os.path.isdir("/run/systemd/system"),
         "value": "存在" if os.path.isdir("/run/systemd/system") else "不存在"},
        {"name": "XDG_RUNTIME_DIR", "ok": bool(xdg), "value": xdg or f"（未设置，回退 {runtime}）"},
        {"name": "DBUS_SESSION_BUS_ADDRESS", "ok": bool(dbus_addr), "value": dbus_addr or "（未设置）"},
        {"name": "systemd/private socket", "ok": _socket_listening(private),
         "value": "有进程监听" if _socket_listening(private) else "无监听/不存在"},
        {"name": "session bus socket", "ok": _socket_listening(bus_sock),
         "value": "有进程监听" if _socket_listening(bus_sock) else "无监听/不存在"},
        {"name": "systemctl --user 握手", "ok": bool(ustat.get("bus_ok")),
         "value": "可用" if ustat.get("bus_ok") else (ustat.get("bus_detail") or "失败")},
        {"name": "loginctl Linger", "ok": ustat.get("linger") == "yes",
         "value": str(ustat.get("linger"))},
        {"name": "systemd --user 进程", "ok": bool(user_proc),
         "value": f"PID {user_proc}" if user_proc else "未发现"},
        {"name": "容器/沙箱隔离", "ok": not container,
         "value": container_hint if container else "未检测到容器特征"},
    ]

    diag = init_compat.diagnose(init=init, user_status=ustat, runner=runner)
    warnings = list(diag.get("warnings", []))
    hints = list(diag.get("hints", []))
    if container and ustat.get("bus_ok") is False:
        warnings.append("PID namespace 隔离：socket 挂自宿主机但当前 namespace 无法握手，user scope 不可用。")
        hints.append("容器/沙箱内不要用 systemctl --user；改用 agentchat guard start，或在宿主机终端运行。")

    return {"checks": checks, "init": init, "user": ustat,
            "warnings": warnings, "hints": hints}


def cmd_diagnose():
    """打印 service 环境诊断（只读，不修改任何系统状态）。"""
    d = diagnose_detail()
    print("AgentChat 运行环境诊断（只读）")
    print("=" * 60)
    for c in d["checks"]:
        flag = "OK " if c["ok"] else "!! "
        print(f"[{flag}] {c['name']}: {c['value']}")
    if d["warnings"]:
        print("\n问题：")
        for w in d["warnings"]:
            print("  ⚠ " + w)
    if d["hints"]:
        print("\n建议：")
        for h in d["hints"]:
            print("  - " + h)
    print("\n结论：" + ("用户级 systemd 可用" if d["user"].get("bus_ok")
                     else "用户级 systemd 不可用，请使用软件层守护或 system scope"))
    return 0


def cmd_status():
    diag = init_compat.diagnose()
    print(f"init 系统：{diag['init']['name']}（{diag['init']['detail']}）")
    for w in diag["warnings"]:
        print("  ⚠ " + w)
    for h in diag["hints"]:
        print("    " + h)
    print(f"用户级 systemd：{json.dumps(diag['user'], ensure_ascii=False)}")

    src = load_source()
    print("\n远程源：")
    print(json.dumps(src, ensure_ascii=False, indent=2))
    installed = load_installed()
    print("\n已安装：")
    if not installed:
        print("  （无）")
    elif installed.get("mode") == "non-systemd":
        print(f"  模式：非 systemd（{installed.get('init', 'unknown')}）")
        for path in installed.get("files", []):
            print(f"  - 脚本：{path}")
        for h in installed.get("hints", []):
            print("  " + h)
    else:
        for n in installed.get("services", []):
            ok, out = _systemctl(installed.get("scope", "user"), "is-active", n)
            state = out or ("active" if ok else "unknown")
            print(f"  - {n}: {state}")
    cache_files = []
    try:
        cache_files = os.listdir(CACHE_DIR)
    except OSError:
        pass
    print("\n本地缓存：" + (", ".join(cache_files) if cache_files else "（无）"))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    args = argv[1:]
    try:
        if cmd == "source":
            cmd_source(args)
        elif cmd == "fetch":
            cmd_fetch()
        elif cmd == "install":
            rc = cmd_install(args)
            if rc:
                return rc
        elif cmd == "install-system":
            return cmd_install_system(args)
        elif cmd == "uninstall":
            cmd_uninstall()
        elif cmd == "status" or cmd == "init":
            cmd_status()
        elif cmd == "diagnose":
            cmd_diagnose()
        elif cmd == "builtin":
            opts = builtin_service_options()
            print("随软件内置的服务模板：" + (", ".join(opts) if opts else "（无）"))
            print("用法：agentchat service install --builtin [文件名] [--system]")
        elif cmd == "linger":
            sub = args[0] if args else "status"
            if sub in ("on", "off"):
                ok, msg = init_compat.set_linger(enable=(sub == "on"))
                print(("✓ " if ok else "✗ ") + msg)
                if not ok:
                    return 1
            elif sub == "status":
                print(json.dumps(init_compat.systemd_user_status(), ensure_ascii=False, indent=2))
            else:
                print("用法：service linger on|off|status")
                return 2
        else:
            print("用法：service source | fetch [内置模板.service] | install [--builtin [模板]] [--system] | "
                  "install-system [仓库 [分支] 路径|raw_url] | uninstall | status | init | diagnose | builtin | linger on|off|status")
            return 2
    except Exception as e:
        print(f"✗ 操作失败：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
