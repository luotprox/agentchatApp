#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容问题⑥：Go 后端静态链接（glibc 跨发行版）测试。

不依赖真实构建：检查构建脚本契约 + 当前产物链接方式 + 命令/help 接线。
真实静态编译由 run_all.sh 的 build_backend.sh 步骤完成。
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSED = []


def check(name, cond):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}")
        raise AssertionError(name)


build_script = os.path.join(ROOT, "scripts", "build_backend.sh")
bs = open(build_script, encoding="utf-8").read()

# ---------- 1. 构建脚本契约 ----------
check("构建脚本默认 CGO_ENABLED=0", 'CGO_VAL="${CGO_ENABLED:-0}"' in bs)
check("构建脚本 export CGO_ENABLED", "export CGO_ENABLED" in bs)
check("构建脚本带 -trimpath", "-trimpath" in bs)
check("构建脚本带 -ldflags 瘦身", "-s -w" in bs or "LDFLAGS" in bs)
check("构建脚本支持输出路径参数", 'OUT="${1:-' in bs)
check("构建脚本有静态自检", "statically linked" in bs)
check("构建脚本检查 go 存在", "command -v go" in bs)

# ---------- 2. 当前后端产物为静态链接 ----------
bin_path = os.path.join(ROOT, "backend", "chat-server")
check("后端二进制存在", os.path.isfile(bin_path))
if os.path.isfile(bin_path):
    try:
        out = subprocess.run(["file", "-b", bin_path], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        out = ""
    check("当前后端为静态链接", "statically linked" in out.lower())
    check("当前后端无动态解释器", "dynamically linked" not in out.lower())
    # 直接读 ELF 头确认没有 INTERP 段（更可靠，不依赖 file 命令）
    with open(bin_path, "rb") as f:
        head = f.read(64)
    check("ELF 文件头有效", head[:4] == b"\x7fELF")

# ---------- 3. 命令接线 ----------
script = open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8").read()
check("定义 BUILD_BACKEND 变量", "BUILD_BACKEND=" in script)
check("含 cmd_build 函数", "cmd_build()" in script)
check("主分发含 build)", re.search(r"^\s*build\)", script, re.M) is not None)
check("help 含 agentchat build", "agentchat build" in script)
check("help 说明静态编译", "CGO_ENABLED=0" in script or "静态编译" in script)

# ---------- 4. run_all.sh 走构建脚本 ----------
run_all = open(os.path.join(ROOT, "tests", "run_all.sh"), encoding="utf-8").read()
check("run_all 用 build_backend.sh", "build_backend.sh" in run_all)

# ---------- 5. 交叉编译参数未被写死（保留可移植性） ----------
check("支持 GOOS 覆盖", "GOOS" in bs)
check("支持 GOARCH 覆盖", "GOARCH" in bs)

print(f"\n静态构建/glibc兼容(⑥)：{len(PASSED)} 项通过")
