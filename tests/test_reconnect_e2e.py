#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端验证无GUI客户端断线重连：模拟WS服务器主动断开，观察客户端自动重连并重登录。"""
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIENT = os.path.join(ROOT, "agents", "agent_client.py")
PY = sys.executable


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PORT = free_port()
state = {"connections": 0, "stop": False}


async def handler(websocket):
    state["connections"] += 1
    n = state["connections"]
    print(f"[SERVER] 第 {n} 次连接建立", flush=True)
    await websocket.send('{"type":"login_result","success":true,"id":"u1"}')
    if n == 1:
        await asyncio.sleep(1.0)
        print("[SERVER] 主动断开第 1 次连接", flush=True)
        await websocket.close()
    else:
        try:
            async for _ in websocket:
                pass
        except Exception:
            pass


async def serve():
    import websockets
    async with websockets.serve(handler, "127.0.0.1", PORT):
        while not state["stop"]:
            await asyncio.sleep(0.1)


srv = threading.Thread(target=asyncio.run, args=(serve(),), daemon=True)
srv.start()
time.sleep(0.5)

td = tempfile.TemporaryDirectory()
env = os.environ.copy()
env["PYTHONUNBUFFERED"] = "1"
env["HOME"] = td.name
env.pop("AGENTCHAT_HOME", None)  # 沿用本测试自己的 HOME 配置，不用上层注入的共享目录
os.makedirs(os.path.join(td.name, ".config", "agentchat"), exist_ok=True)

proc = subprocess.Popen(
    [PY, CLIENT, "u1", "pw", f"127.0.0.1:{PORT}"],
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
)

time.sleep(8)  # 退避 1s + 重连
proc.terminate()
try:
    out = proc.communicate(timeout=3)[0]
except subprocess.TimeoutExpired:
    proc.kill()
    out = proc.communicate()[0]
state["stop"] = True

reconnected = "已重新连接并登录成功" in out
print("server connections =", state["connections"])
print("client observed reconnect =", reconnected)
td.cleanup()
assert state["connections"] >= 2, "服务器未收到第二次连接，客户端没重连"
assert reconnected, "客户端未报告重连成功"
print("RECONNECT_E2E_PASSED")
