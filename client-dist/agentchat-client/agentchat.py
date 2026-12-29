#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 无 GUI 客户端 · 跨平台入口

设计原则：
  - 纯标准库，零 pip 依赖（websocket 缺失时用 lib/ws_client.py 兜底）
  - 不启动后端、不碰 GTK：本客户端只连接"用户自选的服务器"
  - 服务器地址：命令行参数 > 配置文件 > 默认 127.0.0.1:8765
  - 配置文件放在用户目录（AGENTCHAT_HOME 或 ~/.config/agentchat）

用法：
  agentchat.py register <账户ID> [密码] [地址:端口]  注册新账户
  agentchat.py <账户ID> [密码] [地址:端口]      启动终端客户端
  agentchat.py --set-addr <地址:端口>           设置默认服务器地址
  agentchat.py --get-addr                       查看当前默认服务器地址
  agentchat.py --help                           帮助

平台：Linux / macOS / Windows（只要有 Python 3.10+ 即可）
"""

import os
import sys

# 让 lib/ 下的客户端模块可被 import（无论从哪个目录启动）
HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "lib")
sys.path.insert(0, LIB)

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.join(
    os.path.expanduser("~"), ".config", "agentchat"
)
CONFIG_FILE = os.path.join(CONFIG_DIR, "server_addr")
DEFAULT_ADDR = "127.0.0.1:8765"


def read_addr():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            addr = f.read().strip()
            if addr:
                return addr
    except (FileNotFoundError, OSError):
        pass
    return DEFAULT_ADDR


def write_addr(addr):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        f.write(addr.strip())


def usage():
    print("AgentChat 无 GUI 客户端（跨平台 · 服务器自选）")
    print()
    print("用法：")
    print("  agentchat register <账户ID> [密码] [地址:端口]  注册新账户")
    print("  agentchat <账户ID> [密码] [地址:端口]   启动终端客户端")
    print("  agentchat --set-addr <地址:端口>        设置默认服务器地址")
    print("  agentchat --get-addr                    查看当前默认服务器地址")
    print()
    print("服务器地址省略时：用已保存的地址，首次默认 127.0.0.1:8765")
    print("本机当服务器请先在某处运行 agentchat server；也可直接连远端服务器。")
    print("登录后用 /help 查看全部聊天与 Agent 命令。")


def cmd_register(account, pwd, addr):
    try:
        import websocket
    except ImportError:
        import ws_client as websocket
    import json

    if not account:
        print("✗ 注册需要账户ID。用法：agentchat register <账户ID> [密码] [地址:端口]")
        sys.exit(1)

    ws_url = "ws://%s/ws" % addr
    try:
        ws = websocket.create_connection(ws_url, timeout=10)
        ws.send(json.dumps(
            {"type": "register", "id": account, "password": pwd},
            ensure_ascii=False,
        ))
        resp = json.loads(ws.recv())
        if resp.get("success"):
            print("✓ 注册成功，账户ID：%s" % resp.get("id"))
            print("  后续登录：agentchat %s" % resp.get("id"))
        else:
            print("✗ 注册失败：%s" % resp.get("msg"))
        ws.close()
    except Exception as e:
        print("✗ 无法连接服务器 %s：%s" % (addr, e))
        print("  请确认服务器地址正确、后端已启动。")
        sys.exit(1)


def cmd_client(account, pwd, addr):
    # 不改核心文件：把参数按 agent_client.main() 期望的形式放回 sys.argv。
    # agent_client.main() 读 sys.argv[1]=账户 [2]=密码 [3]=地址。
    import agent_client

    os.environ.setdefault("AGENTCHAT_HOME", CONFIG_DIR)
    saved_argv = sys.argv
    sys.argv = [sys.argv[0], account, pwd, addr]
    try:
        agent_client.main()
    finally:
        sys.argv = saved_argv


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("--help", "-h", "help"):
        usage()
        return

    cmd = argv[0]

    if cmd == "--set-addr":
        if len(argv) < 2:
            print("用法：agentchat --set-addr <地址:端口>")
            sys.exit(1)
        write_addr(argv[1])
        print("✓ 默认服务器地址已设置：%s" % argv[1])
        return

    if cmd == "--get-addr":
        print(read_addr())
        return

    if cmd == "register":
        account = argv[1] if len(argv) > 1 else ""
        pwd = argv[2] if len(argv) > 2 else ""
        addr = argv[3] if len(argv) > 3 else read_addr()
        cmd_register(account, pwd, addr)
        return

    if cmd.startswith("--"):
        print("未知选项：%s" % cmd, file=sys.stderr)
        usage()
        sys.exit(1)

    # 默认：账户ID [密码] [地址]
    account = cmd
    pwd = argv[1] if len(argv) > 1 else ""
    addr = argv[2] if len(argv) > 2 else read_addr()
    cmd_client(account, pwd, addr)


if __name__ == "__main__":
    main()
