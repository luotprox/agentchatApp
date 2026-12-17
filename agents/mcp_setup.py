#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 AgentChat MCP server 注入到用户级 ACP 配置（acp.d/_common.json）。

为什么写 _common.json 而不是每个 agent：
  - 加载顺序里用户 acp.d 覆盖内置 profile，且不会被 --build-acp-profiles --force 覆盖；
  - 写 common 一次，所有 ACP agent 都拿到 mcpServers，避免逐个改。

mcpServers 结构用 ACP session/new 要求的数组形式；不同 agent 对字段的容忍度不同，
这里用最通用的 {name, command, args, env} 形式（env 用数组 K=V，最兼容）。

命令：
  mcp install [--addr 127.0.0.1:8765]   注入（幂等，已存在则更新）
  mcp uninstall                         移除 agentchat 这一项
  mcp status                            查看当前注入状态与生成命令
"""
import os
import sys
import json
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import agent_bindings  # noqa: E402

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
USER_ACP_DIR = os.path.join(CONFIG_DIR, "acp.d")
COMMON_FILE = os.path.join(USER_ACP_DIR, "_common.json")
MCP_NAME = "agentchat"
MCP_SERVER_PY = os.path.join(HERE, "mcp_server.py")
SERVER_ADDR_FILE = os.path.join(CONFIG_DIR, "server_addr")
# 默认开启开关：缺省即开启；仅显式写入 enabled=false 才关闭。
# agent_bindings.reload_acp_profiles() 会读取它决定是否在公共 protocol 里补 MCP 条目。
SETTINGS_FILE = os.path.join(CONFIG_DIR, "mcp_settings.json")


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="mcp.", suffix=".json.tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _read_common():
    try:
        with open(COMMON_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError, OSError):
        return {}


def _python_cmd():
    """用当前 venv 的解释器拉起 MCP server；回退 python3。"""
    py = os.environ.get("AGENTCHAT_PYTHON") or sys.executable or "python3"
    return py


def _server_addr(explicit=None):
    addr = explicit or ""
    if not addr:
        try:
            with open(SERVER_ADDR_FILE, "r", encoding="utf-8") as f:
                addr = f.read().strip()
        except (FileNotFoundError, OSError):
            addr = ""
    if not addr or addr.startswith("--") or ":" not in addr:
        addr = "127.0.0.1:8765"
    host, sep, port = addr.rpartition(":")
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return f"{host}:{port}"


def make_entry(addr=None):
    """构造 mcpServers 数组里的 agentchat 条目。"""
    return {
        "name": MCP_NAME,
        "command": _python_cmd(),
        "args": [MCP_SERVER_PY, "--addr", _server_addr(addr)],
        "env": [],
    }


def _write_enabled(enabled):
    """持久化默认开关。缺省（文件不存在）即开启，这里只在显式 on/off 时写。"""
    _atomic_write(SETTINGS_FILE, {"enabled": bool(enabled)})


def set_default(enabled):
    """设置 MCP 默认开启/关闭。关闭时会一并移除用户 _common.json 的显式条目。"""
    _write_enabled(enabled)
    if enabled:
        return install()
    return uninstall()


def install(addr=None):
    """显式注入（幂等）。同时把默认开关打开。"""
    _write_enabled(True)
    data = _read_common()
    proto = data.setdefault("protocol", {})
    servers = proto.get("mcpServers") or []
    if not isinstance(servers, list):
        servers = []
    servers = [s for s in servers if not (isinstance(s, dict) and s.get("name") == MCP_NAME)]
    entry = make_entry(addr)
    servers.append(entry)
    proto["mcpServers"] = servers
    _atomic_write(COMMON_FILE, data)
    agent_bindings.reload_acp_profiles()
    return True, entry


def uninstall():
    """关闭默认并移除用户显式条目。"""
    _write_enabled(False)
    data = _read_common()
    proto = data.get("protocol") or {}
    servers = proto.get("mcpServers") or []
    kept = [s for s in servers if not (isinstance(s, dict) and s.get("name") == MCP_NAME)]
    removed = len(servers) - len(kept)
    if "protocol" in data:
        data["protocol"]["mcpServers"] = kept
    _atomic_write(COMMON_FILE, data)
    agent_bindings.reload_acp_profiles()
    return True, removed


def status():
    enabled = agent_bindings.mcp_default_enabled()
    data = _read_common()
    servers = ((data.get("protocol") or {}).get("mcpServers") or [])
    explicit = [s for s in servers if isinstance(s, dict) and s.get("name") == MCP_NAME]
    # 实际生效状态：默认开启，或用户显式注入了条目
    effective = enabled or bool(explicit)
    print("默认状态：" + ("开启（新配置/重置后自动注入，所有 agent 生效）" if enabled else "已关闭"))
    print("当前生效：" + ("是——agent 会话可主动调用聊天查询工具" if effective else "否"))
    print("开关文件：" + SETTINGS_FILE)
    print("MCP 配置文件：" + COMMON_FILE)
    if explicit:
        print("用户显式注入条目：")
        for s in explicit:
            print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        print("用户显式条目：无（使用软件内置默认条目）")
    print("\n可用工具（agent 可主动调用）：")
    try:
        import mcp_server
        for t in mcp_server.TOOLS:
            print(f"  - {t['name']}：{t['description']}")
    except Exception as e:
        print("  （读取工具列表失败：" + str(e) + "）")
    return effective


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    args = argv[1:]
    try:
        if cmd == "install":
            addr = None
            if "--addr" in args:
                i = args.index("--addr")
                if i + 1 < len(args):
                    addr = args[i + 1]
            ok, entry = install(addr)
            print("✓ 已注入 AgentChat MCP 到用户 ACP 配置（所有 agent 生效，幂等）：")
            print(json.dumps(entry, ensure_ascii=False, indent=2))
            print("提示：重启 agent 守护或重新登录后，agent 会话即可主动调用聊天查询工具。")
            return 0
        if cmd == "uninstall":
            ok, removed = uninstall()
            print("✓ 已关闭 AgentChat MCP 默认注入，并移除用户显式条目。")
            return 0
        if cmd in ("on", "enable"):
            ok, _ = set_default(True)
            print("✓ 已开启 AgentChat MCP 默认注入（所有 agent 会话生效；重启 agent 守护或重新登录后生效）。")
            return 0
        if cmd in ("off", "disable"):
            ok, _ = set_default(False)
            print("✓ 已关闭 AgentChat MCP 默认注入（重启 agent 守护或重新登录后生效）。")
            return 0
        if cmd == "status":
            status()
            return 0
        print("用法：mcp on|off|status | install [--addr 127.0.0.1:8765] | uninstall")
        print("  MCP 默认开启；on/off 只切换开关，install/uninstall 是显式注入的兼容写法。")
        return 2
    except Exception as e:
        print(f"✗ 操作失败：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
