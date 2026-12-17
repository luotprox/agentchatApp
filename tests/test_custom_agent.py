#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自定义 agent 全链路测试：CRUD + 校验 + 探测 + 别名 + 绑定，隔离 HOME 不污染真实配置。"""
import os
import sys
import tempfile

_TMP = tempfile.TemporaryDirectory()
os.environ["HOME"] = _TMP.name
os.environ.pop("AGENTCHAT_HOME", None)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

import agent_bindings as ab  # noqa: E402

failures = []


def check(name, cond, detail=""):
    print(f"  {'OK' if cond else 'FAIL'}  {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


# 造一个可执行文件作为自定义 agent 本体，放在非标准目录（PATH 之外）
bindir = os.path.join(_TMP.name, "opt", "mybot", "bin")
os.makedirs(bindir, exist_ok=True)
fake = os.path.join(bindir, "mybot")
with open(fake, "w") as f:
    f.write("#!/bin/sh\nexit 0\n")
os.chmod(fake, 0o755)

print("=" * 60)
print("自定义 agent 全链路测试")
print("=" * 60)

# 1. 添加：binary_path 绝对路径 + 别名
ok, msg = ab.add_custom_agent(
    "mybot", label="My Bot", mode="acp", acp_cmd="mybot acp",
    binary_path=fake, aliases=["my-bot", "mbot"], cred_env="MYBOT_API_KEY",
)
check("添加自定义 agent", ok, msg[:70])
check("进入 AGENT_CATALOG", "mybot" in ab.AGENT_CATALOG)
check("alias my-bot 生效", ab.normalize_agent_type("my-bot") == "mybot")
check("alias mbot 生效", ab.normalize_agent_type("mbot") == "mybot")
check("出现在 list_custom_agents", any(p["id"] == "mybot" for p in ab.list_custom_agents()))

# 2. 探测：非标准目录的 binary_path 能被找到
det = ab.detect_agents()["mybot"]
check("binary_path 探测命中", det.get("found") and det.get("path") == fake, det.get("path", ""))

# 3. 命令解析：命令头被替换为探测到的绝对路径
resolved = ab.resolve_acp_command("mybot")
check("命令解析为绝对路径", resolved.startswith(fake), resolved)

# 4. 绑定：自定义 agent 探测到后可正常绑定（默认校验通过）
ok, msg = ab.bind_agent("u_custom", "mybot")
check("自定义 agent 可绑定", ok, msg[:60])
check("绑定记录写入", ab.get_binding("u_custom", "mybot") is not None)

# 5. id 校验：非法 id / 覆盖内置被拒绝
ok, _ = ab.add_custom_agent("Bad ID!", acp_cmd="x acp")
check("非法 id 被拒绝", not ok)
ok, _ = ab.add_custom_agent("hermes", acp_cmd="x acp")  # 内置
check("覆盖内置 agent 被拒绝", not ok)

# 6. ACP 模式缺 acp_cmd 被拒绝
ok, _ = ab.add_custom_agent("noacmd", mode="acp")
check("缺 acp_cmd 被拒绝", not ok)

# 7. 明文 Key 被拒绝
ok, _ = ab.add_custom_agent("leaky", acp_cmd="x acp", cred_env="sk-abc123secret")
check("明文 Key 被拒绝", not ok)

# 8. binary_path 不存在被拒绝
ok, _ = ab.add_custom_agent("badpath", acp_cmd="x acp", binary_path="/no/such/binary")
check("不存在的 binary_path 被拒绝", not ok)

# 9. 删除：从目录与 profile 移除，绑定记录保留
ok, msg = ab.remove_custom_agent("mybot")
check("删除自定义 agent", ok, msg[:50])
check("从 AGENT_CATALOG 移除", "mybot" not in ab.AGENT_CATALOG)
check("list 不再包含", not any(p["id"] == "mybot" for p in ab.list_custom_agents()))
check("删除后绑定记录保留", ab.get_binding("u_custom", "mybot") is not None)

_TMP.cleanup()

if failures:
    print("\n结果: FAIL —— " + "; ".join(failures))
    sys.exit(1)
print("\n结果: PASS —— 自定义 agent 添加/探测/别名/绑定/删除全链路通过，校验项均生效。")
sys.exit(0)
