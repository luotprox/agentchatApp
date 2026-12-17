#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
服务端按需拉起（B 模式）的一次性 agent worker。

由 Go 后端在「被 @ 的账户离线 + 本机有绑定 + wake_mode=ondemand」时 exec：
  python3 ondemand_worker.py <账户ID> <群ID> <发起人ID> <消息内容> \
      [--server addr:port] [--mentions a,b] [--chain-depth N] \
      [--chain-limit N] [--chain-path a,b] [--time "..."]

流程：以目标账户身份连接服务端 →
  - 群聊（默认）：复用 agent_client 的 _auto_wake_worker
    （读完整群历史 + 群成员作上下文 → 调 agent → 把回复发回群，含链式防环）
  - 私聊（--private）：调用 _auto_wake_private_worker
    （读双向私聊历史作上下文 → 调 agent → 把回复发回私聊对方）
→ 等待回复线程完成 → 断开退出。不进入交互式输入循环。

设计要点：
  - 复用现有唤醒链路，B/C 两种模式行为完全一致（同一份上下文逻辑）。
  - 以被 @ / 被私聊账户身份发消息，天然账户隔离。
  - 短命进程：回复发出即退出，不留常驻守护。
"""

import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_client
import collab_settings


def _wait_login(timeout=10.0):
    waited = 0.0
    while not agent_client.ws_connected and not agent_client.auth_failed and waited < timeout:
        time.sleep(0.1)
        waited += 0.1
    return agent_client.ws_connected and not agent_client.auth_failed


def _load_server_addr(explicit):
    if explicit:
        return explicit
    try:
        return agent_client.load_server_addr()
    except Exception:
        return "127.0.0.1:8765"


def main():
    ap = argparse.ArgumentParser(description="AgentChat 按需拉起 agent worker")
    ap.add_argument("account_id")
    # 群聊调用：group_id from_id content（3 个位置参数）
    # 私聊调用：peer_id content（2 个位置参数，后端传 accountID fromID content 时
    # 会把 peer 放这里；为兼容后端传参格式，私聊走 --private 时复用 group_id/from_id）
    ap.add_argument("group_id")
    ap.add_argument("from_id", nargs="?", default="")
    ap.add_argument("content", nargs="?", default="")
    ap.add_argument("--server", default="")
    ap.add_argument("--mentions", default="")
    ap.add_argument("--chain-depth", type=int, default=0)
    ap.add_argument("--chain-limit", type=int, default=0)
    ap.add_argument("--chain-path", default="")
    ap.add_argument("--time", default="")
    ap.add_argument("--private", action="store_true",
                    help="私聊模式：group_id 位置为对方账户，from_id 位置为消息内容")
    args = ap.parse_args()

    my_id = args.account_id
    addr = _load_server_addr(args.server)

    # 注入 agent_client 的模块级全局：账户、连接地址、关闭标志。
    # CLIENT_ROLE 保持 agent，使本 worker 的连接进入 agentClients（不计入在线列表）。
    agent_client.my_id = my_id
    agent_client.my_password = ""
    agent_client.ws_url_global = f"ws://{addr}/ws"
    agent_client.running = True
    agent_client.RECONNECT_ENABLED = False  # 一次性任务，失败不重连

    mentions = [m for m in (args.mentions or "").split(",") if m]
    chain_path = [p for p in (args.chain_path or "").split(",") if p]

    try:
        import websocket  # websocket-client（首选）
    except ImportError:
        # 后端选定的解释器可能只有标准库；用项目自带最小 WebSocket 实现兜底。
        import ws_client as websocket
    # 本机地址绕过系统代理：websocket-client 会读 HTTP(S)_PROXY，若环境里配了
    # 代理（如访问外网 agent 所需），连本机服务端会被代理拦截返回 502。
    host = addr.split(":")[0] if ":" in addr else addr
    if host in ("127.0.0.1", "localhost", "::1", ""):
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
            os.environ.pop(k, None)
        os.environ["no_proxy"] = "*"
        os.environ["NO_PROXY"] = "*"
    try:
        ws = websocket.create_connection(agent_client.ws_url_global, timeout=15)
    except Exception as e:
        print(f"[ondemand] 连接服务端失败：{e}", file=sys.stderr)
        return 2
    agent_client.ws_conn = ws

    # 登录（role=agent，不计在线列表）
    import json as _json
    try:
        login_msg = {"type": "login", "id": my_id, "password": ""}
        role = getattr(agent_client, "CLIENT_ROLE", "agent")
        if role:
            login_msg["role"] = role
        ws.send(_json.dumps(login_msg, ensure_ascii=False))
    except Exception as e:
        print(f"[ondemand] 登录发送失败：{e}", file=sys.stderr)
        return 2

    # 启动 WebSocket 接收线程（历史/群成员响应需要它）
    recv_thread = threading.Thread(target=_recv_only, args=(ws,), daemon=True)
    recv_thread.start()

    if not _wait_login(10.0):
        print(f"[ondemand] 账户 {my_id} 登录失败或超时", file=sys.stderr)
        return 3

    cfg = collab_settings.get_settings(my_id)
    try:
        if args.private:
            # 私聊：后端传 accountID fromID content --private
            #   -> group_id 槽位 = fromID(对方账户)，from_id 槽位 = content(消息内容)
            peer_id = args.group_id
            private_content = args.from_id
            print(f"[ondemand] 私聊模式：以 {my_id} 回复 {peer_id}：{private_content[:40]}",
                  file=sys.stderr)
            agent_client._auto_wake_private_worker(peer_id, private_content, cfg=cfg)
        else:
            # 群聊：它内部读历史、调 agent、把回复发回群。
            agent_client._auto_wake_worker(
                args.group_id, args.from_id, args.content,
                chain_depth=args.chain_depth, cfg=cfg, chain_path=chain_path,
            )
    except Exception as e:
        print(f"[ondemand] 唤醒 worker 异常：{e}", file=sys.stderr)

    # 给后台发送一点时间落地，然后退出
    time.sleep(0.5)
    try:
        ws.close()
    except Exception:
        pass
    agent_client.running = False
    return 0


def _recv_only(ws):
    """仅运行 on_message 回调的接收循环，不跑 _ws_supervisor 的连接管理。"""
    try:
        while agent_client.running:
            try:
                raw = ws.recv()
            except Exception:
                break
            if not raw:
                break
            agent_client.on_message(ws, raw)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
