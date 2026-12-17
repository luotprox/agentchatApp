#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯标准库 WebSocket 客户端单测：用假服务端验证握手/帧/分片/ping/close。

假服务端只用 socket + struct，不依赖任何第三方库，也不连真实后端。
"""
import base64
import hashlib
import os
import socket
import struct
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

import ws_client as wc  # noqa: E402

PASSED = []
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def check(name, cond):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}")
        raise AssertionError(name)


def srv_send_frame(conn, opcode, payload, fin=True):
    """服务端发送帧（不 mask）。"""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    n = len(payload)
    b0 = (0x80 if fin else 0) | opcode
    if n < 126:
        hdr = struct.pack("!BB", b0, n)
    elif n < 65536:
        hdr = struct.pack("!BBH", b0, 126, n)
    else:
        hdr = struct.pack("!BBQ", b0, 127, n)
    conn.sendall(hdr + payload)


def srv_recv_exact(conn, n):
    buf = b""
    while len(buf) < n:
        c = conn.recv(n - len(buf))
        if not c:
            raise EOFError
        buf += c
    return buf


def srv_read_frame(conn):
    b0, b1 = srv_recv_exact(conn, 2)
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack("!H", srv_recv_exact(conn, 2))[0]
    elif n == 127:
        n = struct.unpack("!Q", srv_recv_exact(conn, 8))[0]
    mask = srv_recv_exact(conn, 4) if masked else None
    data = srv_recv_exact(conn, n) if n else b""
    if mask:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return fin, opcode, data, masked


def start_fake_server(handler):
    """起一个临时假 WS 服务端，返回 (host, port, stop_fn, error_box)。"""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    err_box = {}

    def loop():
        try:
            conn, _ = srv.accept()
            conn.settimeout(5)
            # 读握手请求
            req = b""
            while b"\r\n\r\n" not in req:
                c = conn.recv(4096)
                if not c:
                    break
                req += c
            key = ""
            for line in req.decode("latin-1").split("\r\n"):
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            if not key:
                err_box["key"] = "missing"
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            conn.sendall(
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode()
            )
            handler(conn)
            conn.close()
        except Exception as e:
            err_box["handler"] = repr(e)
        finally:
            srv.close()

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return "127.0.0.1", port, t, err_box


# ---------- 1. URL 解析 ----------
h, p, path = wc._parse_ws_url("ws://127.0.0.1:8765/ws")
check("解析 ws URL", (h, p, path) == ("127.0.0.1", 8765, "/ws"))
h, p, path = wc._parse_ws_url("ws://localhost/ws?x=1")
check("默认端口 80 + query", (h, p, path) == ("localhost", 80, "/ws?x=1"))
try:
    wc._parse_ws_url("http://127.0.0.1:8765/ws")
    check("拒绝非 ws scheme", False)
except wc.WebSocketError:
    check("拒绝非 ws scheme", True)


# ---------- 2. 握手 + 文本收发（客户端帧必须 mask） ----------
def h_echo(conn):
    fin, opcode, data, masked = srv_read_frame(conn)
    check("客户端文本帧带 mask", masked is True)
    check("客户端帧 opcode=text", opcode == wc.OP_TEXT)
    srv_recv_exact(conn, 0)  # noop
    srv_send = data.decode("utf-8")
    srv_recv_exact(conn, 0)
    check("客户端发送内容正确", srv_send == '{"type":"ping","from":"mcp"}')
    srv_recv_exact(conn, 0)
    # 回一条 text，含中文，验证 UTF-8
    srv_send_frame(conn, wc.OP_TEXT, '{"type":"pong","msg":"你好 agent"}')

host, port, t, box = start_fake_server(h_echo)
ws = wc.create_connection(f"ws://{host}:{port}/ws", timeout=5)
ws.send('{"type":"ping","from":"mcp"}')
reply = ws.recv()
check("recv 返回文本", reply == '{"type":"pong","msg":"你好 agent"}')
ws.close()
t.join(timeout=6)
check("握手流程无异常", "handler" not in box and "key" not in box)


# ---------- 3. 分片消息 + 扩展长度 ----------
def h_frag(conn):
    srv_read_frame(conn)  # 读客户端请求
    # 分三片发一条长消息（触发客户端累积重组）
    long_text = ("A" * 200) + "中" * 300  # 超 126，触发 16bit 长度
    b = long_text.encode("utf-8")
    third = len(b) // 3
    srv_send_frame(conn, wc.OP_TEXT, b[:third], fin=False)
    srv_send_frame(conn, wc.OP_CONT, b[third:2 * third], fin=False)
    srv_send_frame(conn, wc.OP_CONT, b[2 * third:], fin=True)

host, port, t, box = start_fake_server(h_frag)
ws = wc.create_connection(f"ws://{host}:{port}/ws", timeout=5)
ws.send("go")
got = ws.recv()
check("分片重组完整", len(got) >= 200 and got.endswith("中"))
ws.close()
t.join(timeout=6)
check("分片流程无异常", "handler" not in box)


# ---------- 4. ping 自动回 pong，再收真正的消息 ----------
def h_ping(conn):
    srv_read_frame(conn)
    srv_send_frame(conn, wc.OP_PING, b"heartbeat")
    fin, opcode, data, masked = srv_read_frame(conn)
    check("ping 后自动回 pong", opcode == wc.OP_PONG and data == b"heartbeat")
    srv_send_frame(conn, wc.OP_TEXT, "after-ping")

host, port, t, box = start_fake_server(h_ping)
ws = wc.create_connection(f"ws://{host}:{port}/ws", timeout=5)
ws.send("go")
check("跳过 ping 后拿到真消息", ws.recv() == "after-ping")
ws.close()
t.join(timeout=6)
check("ping 流程无异常", "handler" not in box)


# ---------- 5. close 帧让 recv 抛关闭异常 ----------
def h_close(conn):
    srv_read_frame(conn)
    srv_send_frame(conn, wc.OP_CLOSE, b"")

host, port, t, box = start_fake_server(h_close)
ws = wc.create_connection(f"ws://{host}:{port}/ws", timeout=5)
ws.send("bye")
closed = False
try:
    ws.recv()
except wc.WebSocketConnectionClosed:
    closed = True
check("close 帧触发关闭异常", closed)
ws.close()
t.join(timeout=6)


# ---------- 6. settimeout(0.5) 后空闲 recv 抛超时异常（GUI 接收线程依赖） ----------
import time  # noqa: E402


def h_idle(conn):
    srv_read_frame(conn)  # 读客户端请求后保持连接打开、不发任何帧
    conn.settimeout(3)
    try:
        conn.recv(1)
    except socket.timeout:
        pass


host, port, t, box = start_fake_server(h_idle)
ws = wc.create_connection(f"ws://{host}:{port}/ws", timeout=5)
ws.send("idle")
ws.settimeout(0.3)
check("settimeout 更新超时值", ws.timeout == 0.3 and ws._raise_timeout is True)
timed_out = False
_t0 = time.time()
try:
    ws.recv()
except wc.WebSocketTimeoutException:
    timed_out = True
check("settimeout 后空闲 recv 抛超时异常", timed_out and (time.time() - _t0) < 2.5)
ws.close()
t.join(timeout=6)


# ---------- 7. mcp_server 回退接线（静态检查） ----------
mcp = open(os.path.join(ROOT, "agents", "mcp_server.py"), encoding="utf-8").read()
check("mcp_server 尝试导入 websocket-client", "import websocket" in mcp)
check("mcp_server 回退到 ws_client", "import ws_client as websocket" in mcp)
check("mcp_server 有后端标记", "_WS_BACKEND" in mcp)

print(f"\n纯标准库 WebSocket：{len(PASSED)} 项通过")
