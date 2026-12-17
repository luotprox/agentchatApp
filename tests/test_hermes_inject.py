#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""③ Hermes ACP 注入跨目录结构/幂等/版本/回退测试（用假 runtime）。"""

import json
import os
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")
TMP = tempfile.mkdtemp(prefix="agentchat-hermes-")
os.environ["AGENTCHAT_HOME"] = os.path.join(TMP, "config")
sys.path.insert(0, AGENTS)

import fix_hermes_acp as fix  # noqa: E402

PASSED = []


def check(name, cond):
    if not cond:
        raise AssertionError(name)
    PASSED.append(name)


def make_wheel(path, version="0.9.0"):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("acp/__init__.py", "# bundled acp\n")
        zf.writestr("acp/core.py", "# core\n")
        zf.writestr(f"agent_client_protocol-{version}.dist-info/METADATA",
                    f"Metadata-Version: 2.1\nName: agent-client-protocol\nVersion: {version}\n")


def make_info(version_dir="1.0.0", payload_dir="hermes-agent-cn-runtime-linux-x64",
              root=None):
    root = root or os.path.join(TMP, "runtime")
    version_path = os.path.join(root, "versions", version_dir)
    internal = os.path.join(version_path, payload_dir, "_internal")
    os.makedirs(internal, exist_ok=True)
    with open(os.path.join(internal, "base_library.zip"), "wb") as f:
        f.write(b"x")
    with open(os.path.join(root, "current.json"), "w", encoding="utf-8") as f:
        json.dump({"path": version_path}, f)
    binary = os.path.join(root, "desktop-bin", "hermes")
    os.makedirs(os.path.dirname(binary), exist_ok=True)
    with open(binary, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\necho 'check OK'\n")
    os.chmod(binary, 0o755)
    home = os.path.join(root, "hermes-home")
    os.makedirs(home, exist_ok=True)
    return {"runtime_root": root, "binary": binary, "home": home}, internal


wheel = os.path.join(TMP, "agent_client_protocol-0.9.0-py3-none-any.whl")
make_wheel(wheel)
info, internal = make_info()
state = os.path.join(TMP, "config", "hermes-acp")

# 1. 目录发现不再写死 payload 目录名
check("发现 _internal", fix.choose_internal(info) == internal)
other_info, other_internal = make_info(
    "2.0.0", "totally-different-layout", root=os.path.join(TMP, "other-runtime"))
check("不同 payload 目录也能发现",
      fix.choose_internal(info) == internal and fix.choose_internal(other_info) == other_internal)

# 2. 首次注入 + 验证
check("首次注入成功", fix.ensure_acp_dependency(info=info, wheel=wheel, state_dir=state))
check("注入了 acp 包", os.path.isfile(os.path.join(internal, "acp", "core.py")))
manifest_path = os.path.join(state, "last_install.json")
check("写入可回退清单", os.path.isfile(manifest_path))
with open(manifest_path, encoding="utf-8") as f:
    manifest = json.load(f)
check("清单记录了新增文件", len(manifest["added"]) >= 2)

# 3. 幂等：版本相同不再注入
check("重复执行仍成功", fix.ensure_acp_dependency(info=info, wheel=wheel, state_dir=state))
with open(manifest_path, encoding="utf-8") as f:
    check("清单未被重复覆盖", json.load(f)["timestamp"] == manifest["timestamp"])

# 4. 低版本检测：拒绝静默降级/覆盖
meta = os.path.join(internal, "agent_client_protocol-0.9.0.dist-info", "METADATA")
with open(meta, "w", encoding="utf-8") as f:
    f.write("Metadata-Version: 2.1\nName: agent-client-protocol\nVersion: 9.9.9\n")
ok, msg = fix.inject_wheel(internal, wheel=wheel, force=False, state_dir=state)
check("已更新版本时跳过", ok and "跳过" in msg)

# 5. force 覆盖会备份，revert 恢复被覆盖内容
target = os.path.join(internal, "acp", "core.py")
with open(target, "w", encoding="utf-8") as f:
    f.write("# local change\n")
ok, msg = fix.inject_wheel(internal, wheel=wheel, force=True, state_dir=state)
check("force 覆盖成功", ok and "覆盖" in msg)
with open(target, encoding="utf-8") as f:
    content = f.read()
check("覆盖后是 wheel 内容", content == "# core\n")
check("回退成功", fix.ensure_acp_dependency(revert=True, info=info, wheel=wheel, state_dir=state))
with open(target, encoding="utf-8") as f:
    check("回退恢复原内容", f.read() == "# local change\n")

# 6. 命令入口接线
with open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8") as f:
    script = f.read()
check("fix-hermes-acp 透传 force/revert", "$HERMES_FIX" in script and '"$@"' in script)

print(f"Hermes 注入兼容：{len(PASSED)} 项通过")
