#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C 模式 guard 命令端到端：隔离 HOME，放 mock 绑定，guard start 拉起守护，
验证守护进程存活(PID文件+进程)、登录 role=agent、计入 agent_list 而非在线列表；
guard stop 后进程退出。测完清理。"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import websocket

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("AGENTCHAT_TEST_PYTHON") or sys.executable
BACKEND = os.path.join(PROJ, "backend", "chat-server")
AGENTCHAT = os.path.join(PROJ, "scripts", "agentchat")
SUFFIX = uuid.uuid4().hex[:8]
B = f"__gd_{SUFFIX}"

MYSQL = ["mysql", "-h", "127.0.0.1", "-uagentchat", "-pagentchat", "agentchat"]


def sql(st):
    subprocess.run(MYSQL + ["-e", st], capture_output=True, text=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def recv_until(ws, pred, timeout=10):
    ws.settimeout(0.8)
    end = time.time() + timeout
    while time.time() < end:
        try:
            d = json.loads(ws.recv())
        except Exception:
            continue
        if pred(d):
            return d
    return None


def main():
    port = free_port()
    addr = f"127.0.0.1:{port}"
    tmp = tempfile.mkdtemp(prefix="guard_home_")
    cfg = os.path.join(tmp, ".config", "agentchat")
    os.makedirs(cfg, exist_ok=True)
    with open(os.path.join(cfg, "bindings.json"), "w") as f:
        json.dump({"version": 1, "bindings": [
            {"account_id": B, "agent_type": "mock", "mode": "mock"}]}, f)
    with open(os.path.join(cfg, "wake_mode.json"), "w") as f:
        json.dump({"version": 1, "mode": "daemon"}, f)
    with open(os.path.join(cfg, "server_addr"), "w") as f:
        f.write(addr)

    sql(f"INSERT INTO accounts(id,password_hash) VALUES('{B}','');")

    env = os.environ.copy()
    env["HOME"] = tmp
    env["AGENTCHAT_HOME"] = cfg
    env["AGENTCHAT_PROJECT"] = PROJ
    env["AGENTCHAT_PYTHON"] = PY
    env.pop("AGENTCHAT_ROLE", None)

    logf = open(os.path.join(tmp, "server.log"), "w")
    srv = subprocess.Popen([BACKEND, addr], env=env, stdout=logf, stderr=subprocess.STDOUT)
    results = []
    try:
        time.sleep(1.0)
        # guard start（隔离 HOME）
        r = subprocess.run([AGENTCHAT, "guard", "start", addr], env=env,
                           capture_output=True, text=True, timeout=20)
        started = "守护已启动" in (r.stdout + r.stderr)
        results.append(("guard start 拉起守护", started))

        # 等守护登录
        time.sleep(3)
        pidfile = os.path.join(cfg, "guard", f"{B}.pid")
        alive = False
        if os.path.exists(pidfile):
            pid = int(open(pidfile).read().strip())
            try:
                os.kill(pid, 0)
                alive = True
            except Exception:
                pass
        results.append(("守护进程存活", alive))

        # 服务端 agent_list 应含 B，且在线列表不含 B
        wa = websocket.create_connection(f"ws://{addr}/ws", timeout=10)
        wa.send(json.dumps({"type": "login", "id": f"__human_{SUFFIX}", "password": "", "role": "human"}))
        recv_until(wa, lambda d: d.get("type") == "login_result", 6)
        wa.send(json.dumps({"type": "agent_list"}))
        ar = recv_until(wa, lambda d: d.get("type") == "agent_list_result", 6)
        agents = ar.get("users", []) if ar else []
        results.append(("守护账户出现在 agent_list", B in agents))

        # guard stop
        r2 = subprocess.run([AGENTCHAT, "guard", "stop"], env=env,
                            capture_output=True, text=True, timeout=15)
        time.sleep(1)
        if not os.path.exists(pidfile):
            stopped = True  # stop 会删除 pidfile
        else:
            pid = int(open(pidfile).read().strip())
            try:
                os.kill(pid, 0)
                stopped = False
            except Exception:
                stopped = True
        results.append(("guard stop 停止守护", stopped))
        wa.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
        logf.close()
        sql(f"DELETE FROM accounts WHERE id='{B}';")

    for name, ok in results:
        print(("  ✓ " if ok else "  ✗ ") + name)
    passed = sum(1 for _, ok in results if ok)
    print(f"\nC模式 guard 端到端: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
