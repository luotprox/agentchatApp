#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复 Hermes 中文桌面版 bundled runtime 的 ACP 依赖。

背景：
  Hermes 桌面版本身是 GUI 外壳，同安装目录带有 PyInstaller 打包的 CLI runtime。
  `hermes acp --check` 需要的 agent-client-protocol 不能直接 pip install，
  必须把随包 wheel 解包到 runtime 的 `_internal` 目录。

本版针对发行版差异做了三点加固：
  1. 不再假定固定目录名 `<version>/hermes-agent-cn-runtime-linux-x64/_internal`，
     而是在 runtime 根目录下搜索真正的 `_internal`，优先 current.json 指向的版本；
  2. 注入前读取 dist-info 版本：版本相同或更新就跳过，避免重复注入/降级；
  3. 记录注入清单并支持 --revert 回退；--force 覆盖前先备份原文件。

用法：
  python3 agents/fix_hermes_acp.py [--force] [--revert] [--no-check]
  agentchat --fix-hermes-acp [--force|--revert]
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import agent_bindings  # noqa: E402

WHEEL = os.path.join(HERE, "vendor", "agent_client_protocol-0.9.0-py3-none-any.whl")
STATE_DIR = os.path.join(agent_bindings.CONFIG_DIR, "hermes-acp")
MANIFEST = os.path.join(STATE_DIR, "last_install.json")


def wheel_version(wheel=WHEEL):
    """从 wheel 文件名解析版本号。"""
    m = re.search(r"agent_client_protocol-([0-9][^-]*)-", os.path.basename(wheel))
    return m.group(1) if m else ""


def _version_key(value):
    """粗略数字版本比较键，够用于'是否比随包 wheel 新'的判断。"""
    return tuple(int(x) for x in re.findall(r"\d+", str(value or ""))[:4])


def installed_version(internal):
    """读取 _internal 里已注入的 agent-client-protocol 版本，没有则返回空串。"""
    for d in sorted(glob.glob(os.path.join(internal, "agent_client_protocol-*.dist-info"))):
        meta = os.path.join(d, "METADATA")
        try:
            with open(meta, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.lower().startswith("version:"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
        m = re.search(r"-([0-9][^-]*)\.dist-info$", d)
        if m:
            return m.group(1)
    return ""


def find_internal_dirs(info):
    """定位 runtime 的 PyInstaller _internal 目录，按'当前版本优先'排序。"""
    root = info.get("runtime_root") or ""
    if not root or not os.path.isdir(root):
        return []

    preferred = ""
    try:
        with open(os.path.join(root, "current.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        path = str(data.get("path") or "").strip()
        if path and os.path.isdir(path):
            preferred = os.path.realpath(path)
    except (OSError, ValueError):
        pass

    found = []
    for dirpath, dirnames, _ in os.walk(root):
        if os.path.basename(dirpath) != "_internal":
            continue
        # PyInstaller 的 _internal 一定带 base_library.zip；极小概率没有时也接受
        # 非空目录，避免未来 runtime 结构微调就完全失效。
        if os.listdir(dirpath):
            found.append(os.path.realpath(dirpath))
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__",)]

    found = sorted(set(found))
    if preferred:
        found.sort(key=lambda p: (0 if p.startswith(preferred + os.sep) or p == preferred else 1, p))
    return found


def choose_internal(info):
    """选一个最适合注入的 _internal 目录。"""
    dirs = find_internal_dirs(info)
    if not dirs:
        return ""
    for d in dirs:
        if os.path.isfile(os.path.join(d, "base_library.zip")):
            return d
    return dirs[0]


def verify_check(info):
    """跑 hermes acp --check，返回 (ok, 输出)。"""
    env = os.environ.copy()
    env["HERMES_HOME"] = info["home"]
    try:
        proc = subprocess.run(
            [info["binary"], "acp", "--check"],
            capture_output=True, text=True, timeout=40, env=env,
        )
    except Exception as e:
        return False, f"检查失败：{e}"
    output = (proc.stdout or proc.stderr or "").strip()
    ok = proc.returncode == 0 and "check OK" in output
    return ok, output or "检查无输出"


def _write_atomic(path, data):
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="manifest.", suffix=".json.tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def inject_wheel(internal, wheel=WHEEL, force=False, state_dir=STATE_DIR):
    """把 wheel 解包到 _internal，返回 (ok, 说明)。"""
    if not os.path.isfile(wheel):
        return False, f"缺少随包依赖：{wheel}"
    if not internal or not os.path.isdir(internal):
        return False, f"_internal 目录不存在：{internal}"

    existing = installed_version(internal)
    bundled = wheel_version(wheel)
    if existing and not force:
        if _version_key(existing) >= _version_key(bundled):
            return True, f"已安装 agent-client-protocol {existing}（随包 {bundled}），跳过注入"
        return False, (f"已安装 agent-client-protocol {existing}，低于随包 {bundled}；"
                       "如需覆盖请用 --force（会先备份）")

    backup_root = os.path.join(state_dir, "backups", time.strftime("%Y%m%d-%H%M%S"))
    manifest = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "internal": internal,
        "wheel": wheel,
        "wheel_version": bundled,
        "previous_version": existing,
        "added": [],
        "replaced": {},
        "created_dirs": [],
    }
    created_dirs = []
    try:
        with zipfile.ZipFile(wheel, "r") as zf:
            for name in zf.namelist():
                if name.endswith("/"):
                    continue
                rel = os.path.normpath(name.replace("\\", "/"))
                if os.path.isabs(rel) or rel.startswith("..") or not rel:
                    continue  # 拒绝 wheel 里的越界路径
                target = os.path.join(internal, *rel.split("/"))
                parent = os.path.dirname(target)
                while parent and not os.path.isdir(parent) and parent.startswith(internal):
                    created_dirs.append(parent)
                    parent = os.path.dirname(parent)
                os.makedirs(os.path.dirname(target), exist_ok=True)

                if os.path.exists(target):
                    if not force:
                        continue
                    backup = os.path.join(backup_root, rel)
                    os.makedirs(os.path.dirname(backup), exist_ok=True)
                    shutil.copy2(target, backup)
                    manifest["replaced"][target] = backup
                else:
                    manifest["added"].append(target)
                payload = zf.read(name)
                with open(target, "wb") as f:
                    f.write(payload)
    except (OSError, zipfile.BadZipFile) as e:
        return False, f"解包失败：{e}"

    manifest["created_dirs"] = sorted(set(created_dirs), key=lambda p: p.count(os.sep))
    _write_atomic(os.path.join(state_dir, "last_install.json"), manifest)
    return True, (f"注入完成：新增 {len(manifest['added'])} 个文件，"
                  f"覆盖 {len(manifest['replaced'])} 个文件（已备份）")


def revert_injection(state_dir=STATE_DIR):
    """按最近一次注入清单回退，返回 (ok, 说明)。"""
    manifest_path = os.path.join(state_dir, "last_install.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        return False, "没有可回退的注入清单"

    removed = 0
    for target in manifest.get("added", []):
        try:
            if os.path.isfile(target):
                os.unlink(target)
                removed += 1
        except OSError as e:
            return False, f"删除新增文件失败：{target}：{e}"

    restored = 0
    for target, backup in (manifest.get("replaced") or {}).items():
        try:
            if os.path.isfile(backup):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(backup, target)
                restored += 1
            else:
                print(f"[Hermes ACP] 备份不存在，未恢复：{backup}", file=sys.stderr)
        except OSError as e:
            return False, f"恢复备份失败：{target}：{e}"

    for d in sorted(manifest.get("created_dirs") or [], key=lambda p: p.count(os.sep), reverse=True):
        try:
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass

    try:
        os.replace(manifest_path, os.path.join(
            state_dir, "reverted-" + time.strftime("%Y%m%d-%H%M%S") + ".json"))
    except OSError:
        pass
    return True, f"回退完成：删除新增 {removed} 个，恢复覆盖 {restored} 个"


def ensure_acp_dependency(force=False, revert=False, do_check=True, info=None,
                          wheel=WHEEL, state_dir=STATE_DIR):
    """主入口：回退或注入，并可选运行 --check 验证。"""
    info = info if info is not None else agent_bindings.hermes_desktop_info()
    if not info:
        print("[Hermes ACP] 未找到 Hermes 中文桌面版 bundled runtime。")
        return False
    os.makedirs(state_dir, exist_ok=True)

    if revert:
        ok, msg = revert_injection(state_dir)
        print(f"[Hermes ACP] {msg}")
        if not ok:
            return False
    else:
        internal = choose_internal(info)
        if not internal:
            print(f"[Hermes ACP] 未找到 runtime _internal 目录：{info['runtime_root']}")
            return False
        if os.path.isdir(os.path.join(state_dir, "last_install.json")):
            print("[Hermes ACP] 注入清单路径被目录占用，请检查配置目录。")
            return False
        ok, msg = inject_wheel(internal, wheel=wheel, force=force, state_dir=state_dir)
        print(f"[Hermes ACP] {msg}")
        if not ok:
            return False

    if not do_check:
        print("[Hermes ACP] 已跳过 --check 验证。")
        return True

    ok, output = verify_check(info)
    print(output)
    if ok:
        print("[Hermes ACP] 验证通过，可以绑定使用。")
    else:
        print("[Hermes ACP] 仍不可用，请查看上面的输出。")
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="修复/回退 Hermes 桌面版 ACP 依赖")
    parser.add_argument("--force", action="store_true", help="版本较低时覆盖并备份原文件")
    parser.add_argument("--revert", action="store_true", help="按注入清单回退")
    parser.add_argument("--no-check", action="store_true", help="不运行 hermes acp --check")
    args = parser.parse_args(argv)
    return 0 if ensure_acp_dependency(
        force=args.force, revert=args.revert, do_check=not args.no_check) else 1


if __name__ == "__main__":
    sys.exit(main())
