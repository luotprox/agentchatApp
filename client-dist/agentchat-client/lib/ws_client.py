#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小 WebSocket 客户端（纯标准库，兼容 websocket-client 的核心接口）。

为什么需要它
-----------
MCP server 由 agent 通过 acp.json 拉起，用的是 agent 侧的解释器 —— 我们无法保证
那个解释器装了 websocket-client。与其要求每个 agent 环境都 pip 装包，不如提供
一个零依赖的兜底：只实现本项目需要的 four methods（create_connection/send/recv/
close）与 ws:// 明文连接，覆盖 RFC 6455 的握手、masked 帧、126/127 扩展长度、
分片、ping/pong、close。

接口与 websocket-client 对齐（mcp_server.py 可无差别使用）：
    ws = create_connection(url, timeout=8)
    ws.send("...")        # 客户端帧自动 mask
    text = ws.recv()      # 返回 str；收到 close 帧时抛 WebSocketConnectionClosed
    ws.close()

不覆盖：wss/TLS、permessage-deflate 压缩、HTTP 代理。本项目后端是本机 ws://，
无需这些；需要时 mcp_server 会优先用真正的 websocket-client。
"""

import base64
import hashlib
import os
import socket
import struct
import threading
import time
from urllib.parse import urlparse

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


class WebSocketError(Exception):
    """WebSocket 通用错误。"""


class WebSocketConnectionClosed(WebSocketError):
    """连接已关闭。"""


class WebSocketTimeout(WebSocketError):
    """等待帧超时。"""


# websocket-client 异常别名：GUI / 客户端按 `websocket.WebSocketTimeoutException`
# 捕获轮询超时，这里保持同一名字，使纯标准库兜底可无差别替换。
WebSocketTimeoutException = WebSocketTimeout
WebSocketConnectionClosedException = WebSocketConnectionClosed


class WebSocket:
    """一个已握手的 WebSocket 连接。线程安全：recv 与 send 可并发。"""

    def __init__(self, sock, timeout=8):
        self.sock = sock
        self.timeout = timeout
        self._buf = b""           # 握手后可能残留的字节
        self._recv_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._closed = False
        self._frag_opcode = None  # 分片累积时的首帧 opcode
        self._frag_parts = []
        self._raise_timeout = False  # WebSocketApp 模式需要超时异常驱动 ping/重连

    # ---------- 底层读写 ----------

    def _recv_exact(self, n):
        """精确读 n 字节；socket 超时按本项目语义继续等待（保持 reader 长连接）。"""
        while len(self._buf) < n:
            if self._closed:
                raise WebSocketConnectionClosed("连接已关闭")
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if self._raise_timeout:
                    raise WebSocketTimeout("接收超时")
                continue  # 空闲时不打断 reader 线程
            except OSError as e:
                raise WebSocketConnectionClosed(f"socket 读取失败: {e}")
            if not chunk:
                raise WebSocketConnectionClosed("对端关闭了连接")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _read_frame(self):
        """读一帧，返回 (fin, opcode, payload_bytes)。"""
        b0, b1 = self._recv_exact(2)
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else None
        payload = self._recv_exact(length) if length else b""
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def _send_frame(self, opcode, payload, fin=True):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        length = len(payload)
        b0 = (0x80 if fin else 0x00) | opcode
        mask = os.urandom(4)  # 客户端帧必须 mask
        if length < 126:
            header = struct.pack("!BB", b0, 0x80 | length)
        elif length < 65536:
            header = struct.pack("!BBH", b0, 0x80 | 126, length)
        else:
            header = struct.pack("!BBQ", b0, 0x80 | 127, length)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self._send_lock:
            if self._closed:
                raise WebSocketConnectionClosed("连接已关闭")
            self.sock.sendall(header + mask + masked)

    # ---------- 对外接口（兼容 websocket-client） ----------

    def send(self, text):
        """发送文本帧。返回发送字节数（对齐 websocket-client 语义）。"""
        if isinstance(text, str):
            data = text.encode("utf-8")
        else:
            data = bytes(text)
        self._send_frame(OP_TEXT, data)
        return len(data)

    def recv(self):
        """阻塞读一条完整消息（可能由多个分片帧组成），返回 str。"""
        with self._recv_lock:
            while True:
                fin, opcode, payload = self._read_frame()
                if opcode == OP_PING:
                    # 收到 ping 立即回 pong，继续等待真正的消息
                    try:
                        self._send_frame(OP_PONG, payload)
                    except WebSocketError:
                        pass
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_CLOSE:
                    # 回一个 close 后标记关闭，让 reader 循环退出
                    try:
                        self._send_frame(OP_CLOSE, b"")
                    except WebSocketError:
                        pass
                    self._closed = True
                    raise WebSocketConnectionClosed("收到 close 帧")
                if opcode == OP_CONT:
                    self._frag_parts.append(payload)
                elif opcode in (OP_TEXT, OP_BINARY):
                    self._frag_parts = [payload]
                    self._frag_opcode = opcode
                else:
                    continue  # 忽略未知控制帧
                if fin:
                    raw = b"".join(self._frag_parts)
                    self._frag_parts = []
                    if self._frag_opcode == OP_BINARY:
                        return raw
                    return raw.decode("utf-8", "replace")

    def settimeout(self, value):
        """对齐 websocket-client 的 settimeout(value)。

        GUI 登录后调用 settimeout(0.5)，并依赖 recv() 在空闲 0.5s 后抛
        WebSocketTimeoutException 来驱动后台接收线程的轮询/退出检查。这里同时
        更新 socket 超时并打开 _raise_timeout，使 recv() 的超时语义与
        websocket-client 一致（未调用本方法前 recv 超时会静默重试，保持长连接）。
        """
        self.timeout = value
        if self.sock is not None:
            try:
                self.sock.settimeout(value)
            except OSError:
                pass
        self._raise_timeout = value is not None

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _parse_ws_url(url):
    """解析 ws://host:port/path，返回 (host, port, path)。非 ws 或非法地址抛错。"""
    parsed = urlparse(url)
    if parsed.scheme != "ws":
        raise WebSocketError(f"仅支持 ws:// 明文连接（got {parsed.scheme!r}）；wss 请用 websocket-client")
    host = parsed.hostname
    if not host:
        raise WebSocketError(f"无法从 URL 解析主机: {url}")
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    return host, port, path


def create_connection(url, timeout=8, **kwargs):
    """发起 ws:// 握手，成功返回 WebSocket。签名兼容 websocket-client。"""
    host, port, path = _parse_ws_url(url)
    # 本机连接绕过代理：websocket-client 默认会读 HTTP_PROXY，这里不引入该行为
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    )
    try:
        sock.sendall(request.encode("ascii"))
        # 读到响应头结束
        header = b""
        while b"\r\n\r\n" not in header:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                raise WebSocketTimeout("WebSocket 握手超时")
            if not chunk:
                raise WebSocketError("握手期间对端关闭连接")
            header += chunk
            if len(header) > 65536:
                raise WebSocketError("握手响应头过大")
        raw_head, rest = header.split(b"\r\n\r\n", 1)
        lines = raw_head.decode("latin-1").split("\r\n")
        status = lines[0]
        if " 101 " not in status and not status.endswith(" 101"):
            raise WebSocketError(f"握手失败: {status}")
        expect = base64.b64encode(
            hashlib.sha1((key + _GUID).encode("ascii")).digest()
        ).decode("ascii")
        accept = ""
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() == "sec-websocket-accept":
                    accept = v.strip()
        if accept != expect:
            raise WebSocketError("Sec-WebSocket-Accept 校验失败（可能不是 WebSocket 服务）")
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise

    ws = WebSocket(sock, timeout=timeout)
    ws._buf = rest  # 保留握手后已读到的帧字节
    return ws


class WebSocketApp:
    """websocket-client.WebSocketApp 的最小兼容实现（仅覆盖本项目用法）。

    agent_client.py 依赖 WebSocketApp(url, on_open/on_message/on_error/on_close)
    与 run_forever()/send()/close()。没有 websocket-client 时用本类顶上，
    这样无 GUI 客户端也不强制要求 pip 装包。
    """

    def __init__(self, url, on_open=None, on_message=None, on_error=None, on_close=None, **kwargs):
        self.url = url
        self.on_open = on_open
        self.on_message = on_message
        self.on_error = on_error
        self.on_close = on_close
        self.ws = None
        self._running = False

    def send(self, data):
        if self.ws is None:
            raise WebSocketConnectionClosed("连接尚未建立")
        return self.ws.send(data)

    def close(self):
        self._running = False
        if self.ws is not None:
            self.ws.close()

    def run_forever(self, ping_interval=0, ping_timeout=10, **kwargs):
        self._running = True
        try:
            self.ws = create_connection(self.url, timeout=ping_timeout or 10)
            # 让读循环在空闲时抛超时，以便按 ping_interval 发心跳、并检查停止标志。
            self.ws._raise_timeout = True
            if self.on_open:
                self.on_open(self)
            last_ping = time.time()
            while self._running:
                if ping_interval and time.time() - last_ping >= ping_interval:
                    try:
                        self.ws._send_frame(OP_PING, b"")
                    except WebSocketError:
                        pass
                    last_ping = time.time()
                try:
                    raw = self.ws.recv()
                except WebSocketTimeoutException:
                    continue
                except WebSocketConnectionClosed as e:
                    if self.on_error:
                        self.on_error(self, e)
                    break
                except Exception as e:
                    if self.on_error:
                        self.on_error(self, e)
                    break
                if raw is None:
                    break
                if self.on_message:
                    self.on_message(self, raw)
        except Exception as e:
            if self.on_error:
                self.on_error(self, e)
        finally:
            if self.on_close:
                self.on_close(self, 1000, "")
            if self.ws is not None:
                self.ws.close()
