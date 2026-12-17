#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AgentChat MCP server（stdio）：补上"agent 主动读聊天系统"的能力缺口。

背景
----
ACP 唤醒时给 agent 的只是当前会话的历史快照，agent 无法主动去查别的会话、
好友列表、群列表、群成员等。后端已有这些只读查询 API，本 server 把它们包装成
标准 MCP 工具，通过 ACP 的 protocol.mcpServers 注入给每个 agent。

设计要点
--------
- 传输：MCP stdio（JSON-RPC 2.0，逐行 JSON）。methods: initialize / tools/list /
  tools/call / ping / shutdown。
- 数据：用一条 WebSocket 连接后端；后端查询 API 只按 msg.From 过滤、不强制登录，
  因此用一个虚拟身份（--account，默认 agentchat-mcp）只读查询，不占用 clients /
  agentClients 在线槽位，也不触发唤醒/未读。
- 只读：只暴露查询工具，不提供任何写操作（发消息/踢人等），避免误操作。
- 无状态依赖：地址从 ~/.config/agentchat/server_addr 或 --addr 读取，0.0.0.0 规范
  成 127.0.0.1；本机连接清代理，避免被代理拦截。

用法
----
    python3 agents/mcp_server.py [--addr 127.0.0.1:8765] [--account 001]

由 acp.json 的 protocol.mcpServers 以 stdio 方式拉起：
    {"name":"agentchat","command":"python3","args":[".../mcp_server.py"],"env":[]}
"""
import json
import os
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    import websocket  # websocket-client（首选：支持 wss/压缩等完整能力）
    _WS_BACKEND = "websocket-client"
except ImportError:
    try:
        # 纯标准库兜底：agent 用哪个解释器拉起 MCP 都不可控，
        # 不能假设每个解释器都装了 websocket-client。
        import ws_client as websocket  # noqa: F401
        _WS_BACKEND = "stdlib-ws"
    except ImportError:
        websocket = None
        _WS_BACKEND = "none"

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
SERVER_ADDR_FILE = os.path.join(CONFIG_DIR, "server_addr")
DEFAULT_ADDR = "127.0.0.1:8765"


def _server_addr(explicit=None):
    addr = explicit or os.environ.get("AGENTCHAT_ADDR", "")
    if not addr:
        try:
            with open(SERVER_ADDR_FILE, "r", encoding="utf-8") as f:
                addr = f.read().strip()
        except (FileNotFoundError, OSError):
            addr = ""
    # server_addr 里的历史内容可能是 "--GUI" 之类的非地址值，过滤掉
    if not addr or addr.startswith("--") or ":" not in addr:
        addr = DEFAULT_ADDR
    host, sep, port = addr.rpartition(":")
    if not sep:
        return "127.0.0.1:8765"
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return f"{host}:{port}"


def _ws_url(addr):
    return f"ws://{addr}/ws"


class ChatQuery:
    """通过一个独立 WebSocket 连接只读查询后端；不 login，不占在线槽。"""

    def __init__(self, addr, account="mcp-reader", timeout=8):
        self.addr = _ws_url(_server_addr(addr))
        self.account = account or "mcp-reader"
        self.timeout = timeout
        self.ws = None
        self._lock = threading.Lock()
        self._waiters = {}  # result_type -> Queue（后端消息无 id，按 type 匹配）
        self._reader = None
        self._closed = False

    def connect(self):
        if websocket is None:
            return False, "缺少 WebSocket 客户端：既无 websocket-client 也无内置 stdlib 兜底（检查 agents/ws_client.py 是否随包）"
        url = self.addr
        try:
            ws = websocket.create_connection(url, timeout=self.timeout)
        except Exception as e:
            # 兜底路径：部分部署把 ws 挂在根路径
            try:
                ws = websocket.create_connection(
                    url.rsplit("/ws", 1)[0], timeout=self.timeout)
            except Exception as e2:
                return False, f"连接后端失败：{e}；根路径重试：{e2}"
        self.ws = ws
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        return True, ""

    def _read_loop(self):
        while not self._closed and self.ws is not None:
            try:
                raw = self.ws.recv()
            except Exception:
                break
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except (ValueError, TypeError):
                continue
            key = msg.get("type", "")
            with self._lock:
                waiter = self._waiters.get(key)
                if waiter is not None:
                    try:
                        waiter.put_nowait(msg)
                    except Exception:
                        pass

    def query(self, msg_type, extra=None, result_type=None, timeout=None):
        """发一条查询并返回 result 消息；result_type 用于无 id 的后端消息匹配。"""
        if self.ws is None:
            ok, err = self.connect()
            if not ok:
                return None, err
        import queue
        q = queue.Queue()
        payload = {"type": msg_type, "from": self.account}
        if extra:
            payload.update(extra)
        # 后端 result 消息不回传 id，用 result_type 作为等待 key
        key = result_type or (msg_type + "_result")
        with self._lock:
            self._waiters[key] = q
        try:
            self.ws.send(json.dumps(payload, ensure_ascii=False))
        except Exception as e:
            with self._lock:
                self._waiters.pop(key, None)
            return None, f"发送查询失败：{e}"
        try:
            return q.get(timeout=timeout or self.timeout), ""
        except queue.Empty:
            with self._lock:
                self._waiters.pop(key, None)
            return None, f"查询超时（{msg_type}）"

    def close(self):
        self._closed = True
        try:
            if self.ws is not None:
                self.ws.close()
        except Exception:
            pass
        self.ws = None


TOOLS = [
    {
        "name": "agentchat_list_friends",
        "description": "查询当前账户的好友列表。返回好友 ID 与昵称。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "agentchat_list_groups",
        "description": "查询当前账户所在的群列表。返回群 ID 与群名。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "agentchat_group_members",
        "description": "查询指定群的成员列表。",
        "inputSchema": {
            "type": "object",
            "properties": {"group_id": {"type": "string", "description": "群 ID"}},
            "required": ["group_id"],
        },
    },
    {
        "name": "agentchat_session_history",
        "description": "读取某个会话的历史消息。target 填对方账户 ID（私聊）或群 ID（群聊）；"
                       "session_type=private 查私聊双向历史，=group 查群历史。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "对方账户 ID 或群 ID"},
                "session_type": {"type": "string", "enum": ["private", "group"],
                                 "description": "会话类型，默认 private"},
                "limit": {"type": "integer", "description": "最多返回条数，默认 100"},
            },
            "required": ["target"],
        },
    },
    {
        "name": "agentchat_list_online_agents",
        "description": "查询当前常驻在线的 agent 守护账户列表（可被 @ 唤醒的 agent）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def _tool_result(ok, data, err=""):
    if not ok:
        return {"content": [{"type": "text", "text": f"查询失败：{err}"}], "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}]}


def call_tool(query, name, args):
    """把一个 MCP 工具调用翻译成后端查询，返回 MCP content 结构。"""
    try:
        if name == "agentchat_list_friends":
            resp, err = query.query("friend_list", result_type="friend_list_result")
            if resp is None:
                return _tool_result(False, None, err)
            return _tool_result(True, {"friends": resp.get("friends") or [],
                                       "note": resp.get("msg", "")})
        if name == "agentchat_list_groups":
            resp, err = query.query("group_list", result_type="group_list_result")
            if resp is None:
                return _tool_result(False, None, err)
            return _tool_result(True, {"groups": resp.get("users") or resp.get("groups") or [],
                                       "note": resp.get("msg", "")})
        if name == "agentchat_group_members":
            gid = (args or {}).get("group_id", "")
            if not gid:
                return _tool_result(False, None, "缺少 group_id")
            resp, err = query.query("group_members", {"group_id": gid}, "group_members_result")
            if resp is None:
                return _tool_result(False, None, err)
            return _tool_result(True, {"group_id": gid,
                                       "group_name": resp.get("group_name", ""),
                                       "members": resp.get("users") or resp.get("members") or [],
                                       "note": resp.get("msg", "")})
        if name == "agentchat_session_history":
            target = (args or {}).get("target", "")
            if not target:
                return _tool_result(False, None, "缺少 target")
            stype = (args or {}).get("session_type", "private")
            limit = int((args or {}).get("limit") or 100)
            if stype == "group":
                extra = {"to": "", "room": target, "limit": limit}
            else:
                extra = {"to": target, "room": "", "limit": limit}
            resp, err = query.query("history_session", extra, "history_session_result")
            if resp is None:
                return _tool_result(False, None, err)
            return _tool_result(True, {"messages": resp.get("Messages") or resp.get("messages") or [],
                                       "note": resp.get("Msg", "")})
        if name == "agentchat_list_online_agents":
            resp, err = query.query("agent_list", result_type="agent_list_result")
            if resp is None:
                return _tool_result(False, None, err)
            return _tool_result(True, resp.get("agents") or resp.get("users") or resp)
        return _tool_result(False, None, f"未知工具：{name}")
    except Exception as e:
        return _tool_result(False, None, str(e))


def serve(addr=None, account=None):
    """stdio 主循环：逐行读 JSON-RPC，逐行写响应。"""
    query = ChatQuery(addr=addr, account=account)
    out = sys.stdout

    def send(obj):
        out.write(json.dumps(obj, ensure_ascii=False) + "\n")
        out.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except (ValueError, TypeError):
            send({"jsonrpc": "2.0", "id": None,
                  "error": {"code": -32700, "message": "parse error"}})
            continue
        rid = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agentchat", "version": "1.0"},
            }})
        elif method in ("notifications/initialized", "initialized"):
            continue  # 通知，无响应
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            result = call_tool(query, name, args)
            send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif method == "shutdown":
            send({"jsonrpc": "2.0", "id": rid, "result": None})
            query.close()
            break
        else:
            send({"jsonrpc": "2.0", "id": rid,
                  "error": {"code": -32601, "message": f"method not found: {method}"}})
    query.close()
    return 0


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="AgentChat MCP server (stdio)")
    p.add_argument("--addr", default=None, help="后端地址 127.0.0.1:8765")
    p.add_argument("--account", default="mcp-reader", help="查询用的虚拟身份（不登录）")
    args = p.parse_args(argv)
    return serve(addr=args.addr, account=args.account)


if __name__ == "__main__":
    sys.exit(main())
