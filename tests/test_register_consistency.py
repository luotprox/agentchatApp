#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""register 双实现一致性回归：主入口 scripts/agentchat 与跨平台无 GUI 客户端
client-dist/agentchat-client/agentchat.py 必须向后端发送完全相同的注册请求。

后端 handleRegister 要求 msg.ID 非空，若只改一处极易出现"一个能注册、一个报账户ID不能为空"。
本测试用假 websocket 模块拦截两边的请求，不连后端、不依赖第三方库，直接比对协议字段。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_SCRIPT = os.path.join(ROOT, "scripts", "agentchat")
HEADLESS_PY = os.path.join(ROOT, "client-dist", "agentchat-client", "agentchat.py")
BACKEND_MAIN = os.path.join(ROOT, "backend", "main.go")

ACCOUNT = "consistency_test_001"
PASSWORD = "s3cr3t"
ADDR = "127.0.0.1:8765"
EXPECTED_PAYLOAD = {"type": "register", "id": ACCOUNT, "password": PASSWORD}
EXPECTED_URL = "ws://%s/ws" % ADDR

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


tmp = tempfile.mkdtemp(prefix="agentchat-register-")
try:
    # 假 websocket：记录 create_connection 的 URL 与 send 的 JSON，并回一个成功响应
    record = os.path.join(tmp, "ws_record.json")
    fake_ws = os.path.join(tmp, "websocket.py")
    with open(fake_ws, "w", encoding="utf-8") as f:
        f.write(
            "import json, os\n"
            "def create_connection(url, timeout=None):\n"
            "    return _FakeWS(url)\n"
            "class _FakeWS:\n"
            "    def __init__(self, url):\n"
            "        self.url = url\n"
            "        self.sent = []\n"
            "    def send(self, payload):\n"
            "        self.sent.append(payload)\n"
            "    def recv(self):\n"
            "        rec = {'url': self.url, 'payloads': self.sent}\n"
            "        with open(os.environ['AGENTCHAT_TEST_WS_RECORD'], 'w', encoding='utf-8') as fh:\n"
            "            json.dump(rec, fh, ensure_ascii=False)\n"
            "        data = json.loads(self.sent[-1])\n"
            "        return json.dumps({'success': True, 'id': data.get('id', ''), 'msg': '账户注册成功'})\n"
            "    def close(self):\n"
            "        pass\n"
        )

    env = os.environ.copy()
    env["PYTHONPATH"] = tmp + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["AGENTCHAT_TEST_WS_RECORD"] = record
    env["AGENTCHAT_PYTHON"] = sys.executable
    env["AGENTCHAT_HOME"] = os.path.join(tmp, "home")

    def run(cmd):
        if os.path.exists(record):
            os.remove(record)
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        captured = None
        if os.path.exists(record):
            with open(record, "r", encoding="utf-8") as fh:
                captured = json.load(fh)
        return p, captured

    main_cmd = [MAIN_SCRIPT, "register", ACCOUNT, PASSWORD, ADDR]
    headless_cmd = [sys.executable, HEADLESS_PY, "register", ACCOUNT, PASSWORD, ADDR]

    p_main, rec_main = run(main_cmd)
    p_headless, rec_headless = run(headless_cmd)

    for label, p, rec in (
        ("主入口 scripts/agentchat", p_main, rec_main),
        ("跨平台客户端 agentchat.py", p_headless, rec_headless),
    ):
        check("%s 注册成功返回" % label, p.returncode == 0 and "注册成功" in p.stdout,
              "rc=%s out=%r err=%r" % (p.returncode, p.stdout, p.stderr))
        check("%s 连接地址正确" % label, rec is not None and rec.get("url") == EXPECTED_URL,
              "rec=%r" % (rec,))
        payloads = rec.get("payloads", []) if rec else []
        check("%s 注册请求字段一致" % label,
              len(payloads) == 1 and json.loads(payloads[0]) == EXPECTED_PAYLOAD,
              "payloads=%r" % (payloads,))

    check("后端 handleRegister 要求账户ID",
          os.path.isfile(BACKEND_MAIN) and 'msg.ID == ""' in open(BACKEND_MAIN, encoding="utf-8").read())

    # 帮助文本不能残留旧写法 register <密码>
    for label, cmd in (
        ("主入口", [MAIN_SCRIPT, "--help"]),
        ("跨平台客户端", [sys.executable, HEADLESS_PY, "--help"]),
    ):
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        txt = p.stdout + p.stderr
        check("%s 帮助文本含账户ID参数" % label,
              "register <账户ID> [密码] [地址:端口]" in txt and "register <密码>" not in txt)

    # 空账户ID：两边都要拒绝且不发请求
    for label, cmd in (
        ("主入口", [MAIN_SCRIPT, "register", "", PASSWORD, ADDR]),
        ("跨平台客户端", [sys.executable, HEADLESS_PY, "register", "", PASSWORD, ADDR]),
    ):
        p, rec = run(cmd)
        check("%s 空账户ID被拒绝且未连接" % label,
              p.returncode != 0 and "注册需要账户ID" in (p.stdout + p.stderr) and rec is None,
              "rc=%s out=%r rec=%r" % (p.returncode, p.stdout, rec))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

failed = [n for n, ok in results if not ok]
print("\n%d passed, %d failed" % (len(results) - len(failed), len(failed)))
sys.exit(1 if failed else 0)
