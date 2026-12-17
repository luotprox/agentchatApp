#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 守护启动器（daemon 模式用）。

职责：为本地 bindings.json 里的每个绑定账户，在后台启动一个 role=agent 的
agent_client.py 守护进程。守护常驻在线，被 @ / 私聊时自己唤醒对应 agent。

为什么需要独立模块：
  - GUI 选 daemon 登录后要"自动完成 guard start 的效果"，不能在 GTK 主线程里
    用 shell 阻塞执行；用 Python subprocess 直接拉起更可控。
  - 守护必须用 start_new_session=True 脱离 GUI 会话，否则 GUI 退出会把守护
    一起带走（守护本应独立常驻）。

幂等：每个账户一个 PID 文件（~/.config/agentchat/guard/<账户>.pid），
已在运行则跳过，避免重复登录起多个守护。

对外接口：
  start_guards(server_addr=None) -> (started, skipped, failed)  启动全部守护
  stop_guards()                  -> (stopped, missing)          停止全部守护
  guard_status()                 -> {账户: 'running'|'exited'}  查看状态

路径/地址：
  - 配置目录支持 AGENTCHAT_HOME 覆盖（与 wake_mode/bindings 一致）。
  - server_addr 为 0.0.0.0 / ::: / 空时规范化为 127.0.0.1（客户端连接目标
    不能用 0.0.0.0 这类监听地址）。
  - 本机地址连接前清系统代理，避免代理拦截本机 WebSocket。
"""

import os
import json
import signal
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT = os.path.dirname(_HERE)
AGENT_CLIENT = os.path.join(_HERE, "agent_client.py")
CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
GUARD_PID_DIR = os.path.join(CONFIG_DIR, "guard")
BINDINGS_FILE = os.path.join(CONFIG_DIR, "bindings.json")
LOG_DIR = CONFIG_DIR


def normalize_server_addr(addr):
    """把监听地址形式的 0.0.0.0/::: 规范成可连接的回环地址。"""
    if not addr:
        return "127.0.0.1:8765"
    host, sep, port = addr.rpartition(":")
    if not sep:
        # 无端口，补 8765
        return (addr if addr not in ("0.0.0.0", "::", "") else "127.0.0.1") + ":8765"
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return f"{host}:{port}"


def _load_binding_ids():
    """读 bindings.json，返回去重保序的账户 ID 列表。"""
    ids = []
    try:
        with open(BINDINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        for b in data.get("bindings", []):
            aid = b.get("account_id", "")
            if aid and aid not in ids:
                ids.append(aid)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return ids


def _pid_alive(pid):
    """判断 PID 是否对应一个存活且非僵尸的进程。

    zombie（<defunct>）虽能被 kill -0 探测到，但已不工作，必须视为死亡，
    否则幂等检查会误判"守护在运行"而永远不再拉起。
    """
    try:
        # Linux：/proc/<pid>/stat 第三个字段是进程状态，Z 表示僵尸
        stat_path = f"/proc/{pid}/stat"
        if os.path.exists(stat_path):
            with open(stat_path, "r", encoding="utf-8") as f:
                fields = f.read().split()
            if len(fields) >= 3 and fields[2] == "Z":
                return False
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def _pidfile(aid):
    return os.path.join(GUARD_PID_DIR, f"{aid}.pid")


def _read_pid(aid):
    try:
        with open(_pidfile(aid), "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except (FileNotFoundError, ValueError, OSError):
        return None


def _write_pid(aid, pid):
    os.makedirs(GUARD_PID_DIR, exist_ok=True)
    with open(_pidfile(aid), "w", encoding="utf-8") as f:
        f.write(str(pid))


def _cleanup_pid(aid):
    try:
        os.unlink(_pidfile(aid))
    except OSError:
        pass


def _python_exe():
    """优先用当前解释器（GUI/无GUI 用的 venv），回退 sys.executable。"""
    py = os.environ.get("AGENTCHAT_PYTHON") or sys.executable
    return py or "python3"


def _systemd_manages(aid):
    """判断账户 aid 是否已由 systemd 实例在管（active）。

    后端禁止同账户同角色重复登录，所以 systemd 实例在线时软件层必须让位，
    否则第二个守护登录会被拒（"该账户已在线"）并陷入重连。
    这里只读查询 systemctl is-active，不修改任何服务状态。
    """
    if os.environ.get("AGENTCHAT_IGNORE_SYSTEMD") == "1":
        return False
    try:
        r = subprocess.run(
            ["systemctl", "--user", "is-active", f"agentchat-guard@{aid}.service"],
            capture_output=True, text=True, timeout=5,
        )
        return r.returncode == 0 and (r.stdout or "").strip() == "active"
    except (FileNotFoundError, subprocess.SubprocessError):
        return False


def _spawn_guard(aid, addr):
    """后台启动一个守护，返回 (ok, pid_or_error)。"""
    env = os.environ.copy()
    env["AGENTCHAT_ROLE"] = "agent"
    # 本机连接清代理：websocket-client 会读 HTTP(S)_PROXY，若环境为外网 agent
    # 配了代理，连本机服务端会被代理拦截（502）。
    host = addr.split(":")[0] if ":" in addr else addr
    if host in ("127.0.0.1", "localhost", "::1", ""):
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
            env.pop(k, None)
        env["no_proxy"] = "*"
        env["NO_PROXY"] = "*"

    logf = open(os.path.join(LOG_DIR, f"guard_{aid}.log"), "a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [_python_exe(), AGENT_CLIENT, aid, "", addr],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # 脱离 GUI 会话：GUI 退出后守护仍常驻
        )
        _write_pid(aid, proc.pid)
        return True, proc.pid
    except Exception as e:
        logf.close()
        return False, str(e)


def start_guards(server_addr=None, ids=None):
    """
    启动全部绑定账户的守护。返回 (started, skipped, failed) 三个账户 ID 列表。
      - started：本次新启动
      - skipped：已在运行（PID 文件有效）
      - failed ：启动异常
    """
    addr = normalize_server_addr(server_addr)
    accounts = ids if ids is not None else _load_binding_ids()
    started, skipped, failed = [], [], []
    for aid in accounts:
        # systemd 已接管该账户时让位，避免同账户双守护互相顶掉。
        if _systemd_manages(aid):
            skipped.append(aid)
            continue
        old = _read_pid(aid)
        if old and _pid_alive(old):
            skipped.append(aid)
            continue
        ok, pid_or_err = _spawn_guard(aid, addr)
        if ok:
            started.append(aid)
        else:
            failed.append(aid)
    return started, skipped, failed


def stop_guards():
    """停止全部守护。返回 (stopped, missing)。"""
    stopped, missing = [], []
    if not os.path.isdir(GUARD_PID_DIR):
        return stopped, missing
    for pf in os.listdir(GUARD_PID_DIR):
        if not pf.endswith(".pid"):
            continue
        aid = pf[:-4]
        pid = _read_pid(aid)
        if pid and _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
                stopped.append(aid)
            except OSError:
                missing.append(aid)
        else:
            missing.append(aid)
        _cleanup_pid(aid)
    return stopped, missing


def guard_status():
    """返回 {账户: 'running'|'exited'}。"""
    result = {}
    if not os.path.isdir(GUARD_PID_DIR):
        return result
    for pf in os.listdir(GUARD_PID_DIR):
        if not pf.endswith(".pid"):
            continue
        aid = pf[:-4]
        pid = _read_pid(aid)
        result[aid] = "running" if (pid and _pid_alive(pid)) else "exited"
    return result


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    addr_arg = sys.argv[2] if len(sys.argv) > 2 else None
    if cmd == "start":
        s, k, f = start_guards(addr_arg)
        print(f"已启动: {s}")
        print(f"已跳过(在运行): {k}")
        print(f"启动失败: {f}")
    elif cmd == "stop":
        s, m = stop_guards()
        print(f"已停止: {s}")
        print(f"未运行: {m}")
    else:
        st = guard_status()
        if not st:
            print("当前无守护进程。")
        for aid, state in st.items():
            print(f"[{aid}] {state}")
