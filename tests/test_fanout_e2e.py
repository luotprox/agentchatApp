#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
并行多@（扇出）端到端测试。

验证用户的核心目标：一条群消息同时 @ 多个 agent 时，每个被 @ 的账户
都会各自拉起一个真实独立的 agent 进程，并行处理并回复；未被 @ 的账户不动。

架构（全部真实进程，非模拟函数）：
  - 一个 asyncio + websockets 模拟服务器，实现 AgentChat 客户端依赖的最小协议：
      login -> login_result
      history_session -> history_session_result
      group_members -> group_members_result
      群消息广播 -> group_msg
      接收客户端 agent 回复 -> 收集
  - 启动 N 个独立的 agent_client.py 进程（各自独立 HOME，避免共享配置），
    分别以 alice / bob / carol / dave 登录，前三者绑定 mock agent（真实独立进程），
    dave 不绑定或不被 @。
  - 服务器在全员登录后广播一条同时 @ alice/bob/carol 的群消息。
  - 断言：alice/bob/carol 三个账户各自拉起一个 mock 进程（用回复里的 [mock:PID]
    区分，PID 互不相同证明是三个独立进程），dave 无任何回复。

运行：
  python3 tests/test_fanout_e2e.py
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLIENT = os.path.join(ROOT, "agents", "agent_client.py")
PY = sys.executable  # 用有 websocket-client 的解释器

TARGETS = ["alice", "bob", "carol"]   # 会被 @ 的账户
Bystander = "dave"                     # 不被 @ 的账户（验证不误唤醒）
ALL_USERS = TARGETS + [Bystander]
GROUP_ID = "g_fanout_e2e"


class Hub:
    """最小 WebSocket 服务器：模拟后端必要协议。"""

    def __init__(self):
        self.conns = {}          # ws -> account_id
        self.logged = set()      # 已登录账户
        self.replies = []        # [(from, content)] agent 回复
        self.broadcast_body = None

    async def handler(self, ws):
        try:
            async for raw in ws:
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                t = data.get("type", "")
                if t == "login":
                    uid = data.get("id", "")
                    self.conns[ws] = uid
                    await ws.send(json.dumps({"type": "login_result", "success": True, "id": uid}))
                    self.logged.add(uid)
                elif t == "history_session":
                    # 给一条种子历史，便于确认上下文注入，但不影响扇出判定
                    await ws.send(json.dumps({
                        "type": "history_session_result", "success": True,
                        "room": data.get("room", ""), "to": data.get("to", ""),
                        "messages": [{"from": "human", "to": "", "content": "背景消息", "time": "10:00:00"}],
                        "msg": "ok",
                    }, ensure_ascii=False))
                elif t == "group_members":
                    await ws.send(json.dumps({
                        "type": "group_members_result", "success": True,
                        "group_id": data.get("group_id", ""),
                        "users": ALL_USERS, "group_name": "并发扇出测试群",
                        "target_id": "human",
                    }, ensure_ascii=False))
                elif t == "group_msg":
                    # agent 被唤醒后把回复发回群里（from = 该账户）
                    self.replies.append((data.get("from", ""), data.get("content", "")))
        except Exception:
            pass

    async def broadcast(self, msg):
        for ws in list(self.conns):
            try:
                await ws.send(json.dumps(msg, ensure_ascii=False))
            except Exception:
                pass


def write_bindings(home, uid):
    cfg = os.path.join(home, ".config", "agentchat")
    os.makedirs(cfg, exist_ok=True)
    data = {
        "version": 1,
        "bindings": [{
            "account_id": uid, "agent_type": "mock", "mode": "mock",
            "label": "Mock", "created_at": "2026-12-13 00:00:00", "session_id": "",
        }],
    }
    with open(os.path.join(cfg, "bindings.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


async def main():
    import websockets
    hub = Hub()
    server = await websockets.serve(hub.handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    tmp = tempfile.mkdtemp(prefix="fanout_e2e_")
    procs = []
    accounts = ["alice", "bob", "carol", "dave"]
    try:
        for uid in accounts:
            home = os.path.join(tmp, uid)
            os.makedirs(home, exist_ok=True)
            write_bindings(home, uid)
            env = os.environ.copy()
            env["HOME"] = home
            # 每个账户必须用自己的配置目录；否则会被上层 run_all.sh 注入的
            # AGENTCHAT_HOME 覆盖，四个进程共用同一份 bindings 导致扇出失败。
            env.pop("AGENTCHAT_HOME", None)
            p = subprocess.Popen(
                [PY, CLIENT, uid, "", f"127.0.0.1:{port}"],
                env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            procs.append((uid, p))

        # 等所有客户端登录
        deadline = time.time() + 25
        while time.time() < deadline and len(hub.logged) < len(accounts):
            await asyncio.sleep(0.2)
        logged_ok = set(hub.logged) >= set(accounts)

        # 广播一条同时 @ 三人的群消息；chain_limit=1 关掉链式，专注验证纯扇出
        await hub.broadcast({
            "type": "group_msg",
            "from": "human", "to": "", "group_id": "g_fanout",
            "content": "@alice @bob @carol 请各自独立处理",
            "mentions": ["alice", "bob", "carol"],
            "chain_limit": 1, "msg_type": "", "chain_path": "",
            "time": "14:22:00",
        })

        # 等至少 3 条回复
        deadline = time.time() + 40
        while time.time() < deadline and len(hub.replies) < 3:
            await asyncio.sleep(0.3)

        # 收集每个账户的回复
        by_from = {}
        for frm, content in hub.replies:
            by_from.setdefault(frm, []).append(content)

        print("=" * 64)
        print("多进程并发扇出 · 端到端测试")
        print("=" * 64)
        print(f"登录成功账户: {sorted(hub.logged)}")
        print(f"收到回复的账户: {sorted(by_from)}  共 {len(hub.replies)} 条")

        errors = []
        if not logged_ok:
            errors.append(f"并非所有客户端都登录: {sorted(hub.logged)}")
        for uid in ["alice", "bob", "carol"]:
            if uid not in by_from:
                errors.append(f"{uid} 被@但未回复")
        if "dave" in by_from:
            errors.append(f"dave 未被@却回复了: {by_from['dave']}")

        # 验证是真实独立 mock 进程：从回复里提取 PID，要求三个 PID 互不相同
        pids = {}
        for uid in ["alice", "bob", "carol"]:
            texts = by_from.get(uid, [])
            m = None
            for tx in texts:
                m = re.search(r"\[mock:(\d+)\]", tx)
                if m:
                    break
            if not m:
                errors.append(f"{uid} 回复里没有 [mock:PID] 标记，不能证明拉起了独立进程")
            else:
                pids[uid] = m.group(1)
        if len(set(pids.values())) < 3:
            errors.append(f"mock 进程 PID 非全不同（疑似复用了同一进程）: {pids}")

        print(f"各账户拉起的 mock 进程 PID: {pids}")

        # 打印一个回复样本
        for uid in ["alice", "bob", "carol"]:
            if by_from.get(uid):
                sample = by_from[uid][0]
                print(f"  {uid} 回复样本: {sample[:90]}...")

        if errors:
            print("\n结果: FAIL")
            for e in errors:
                print("  - " + e)
            # 打印子进程输出末尾辅助诊断
            for uid, p in procs:
                p.terminate()
            await asyncio.sleep(0.5)
            for uid, p in procs:
                try:
                    out = p.stdout.read()
                except Exception:
                    out = ""
                if out:
                    print(f"  [{uid} 输出末尾]: ...{out[-500:]}")
            return 1
        else:
            print("\n结果: PASS —— 一条@三人的消息，三个独立客户端进程各自拉起独立 agent 进程并回复，未被@的 dave 静默。")
            return 0
    finally:
        for uid, p in procs:
            if p.poll() is None:
                p.terminate()
        for uid, p in procs:
            try:
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        server.close()
        await server.wait_closed()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
