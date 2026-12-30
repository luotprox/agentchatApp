#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布 AgentChat 发行包到 GitHub 与 Gitee Release。

用法：
    python3 scripts/publish_release.py prepare          # 准备 APK、Gitee 分卷与发行说明
    python3 scripts/publish_release.py github           # 发布到 GitHub（gh CLI，需已登录）
    python3 scripts/publish_release.py gitee            # 发布到 Gitee（令牌读自 ~/.config/gitee/token）
    python3 scripts/publish_release.py all              # 依次执行三步

所有版本/资产均从 dist/ 实际文件推导，不硬编码校验和；不把令牌写入命令行输出。
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
APK_SRC = Path("/home/ltx/WorkBuddy/2026-12-30-16-04-19")
GITEE_API = "https://gitee.com/api/v5/repos/qq2297414100/agentchatApp"
GITEE_LIMIT = 100 * 1024 * 1024

VERSION = "26.12+cn4"
APK_VERSION = "1.0.6"
GH_TAG = f"v{VERSION}-java"
GITEE_TAG = "v26.12-cn4-java"
RELEASE_NAME = f"AgentChat {VERSION} Java 后端版（双通道截图 + Agent 周期分析 + 分离包 + Android APK）"

CORE_ASSETS = [
    f"agentchat_{VERSION}_amd64.deb",
    f"agentchat_{VERSION}_x86_64.AppImage",
    f"agentchat-client_{VERSION}_amd64.deb",
    f"agentchat-client_{VERSION}_x86_64.AppImage",
    f"agentchat-server_{VERSION}_amd64.deb",
    f"agentchat-server_{VERSION}_x86_64.AppImage",
    f"agentchat-server_{VERSION}_x86_64.tar.gz",
    f"agentchat-separated_{VERSION}.zip",
    f"agentchat-source-{VERSION}.zip",
    f"SHA256SUMS-{VERSION}",
    f"AgentChat-{APK_VERSION}-release.apk",
    f"AgentChat-{APK_VERSION}-debug.apk",
    f"AgentChat-{APK_VERSION}-debug.zip",
]

GITEE_SPLIT_ASSETS = [
    f"agentchat-separated_{VERSION}.z01",
    f"agentchat-separated_{VERSION}.z02",
    f"agentchat-separated_{VERSION}.zip",
]

# Gitee 仓库附件配额 1 GiB（旧版本已占用约 590 MiB），故精选“分卷整包（含全部
# 分离客户端/服务端包）+ 一体化 AppImage + 客户端 deb + 源码 + 校验和 + APK”，
# 省略与一体化 AppImage 功能重复的 42.8 MiB 一体化 deb（GitHub 提供完整全量资产）。
GITEE_CORE_ASSETS = [
    f"SHA256SUMS-{VERSION}",
    f"agentchat-client_{VERSION}_amd64.deb",
    f"agentchat-source-{VERSION}.zip",
    f"AgentChat-{APK_VERSION}-release.apk",
    f"AgentChat-{APK_VERSION}-debug.apk",
    f"AgentChat-{APK_VERSION}-debug.zip",
    f"agentchat_{VERSION}_x86_64.AppImage",
]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def prepare():
    # 1. 复制 Android APK 交付物到 dist/
    for name in (f"AgentChat-{APK_VERSION}-release.apk",
                 f"AgentChat-{APK_VERSION}-debug.apk",
                 f"AgentChat-{APK_VERSION}-debug.zip"):
        src = APK_SRC / name
        dst = DIST / name
        if src.is_file() and not dst.is_file():
            shutil.copy2(src, dst)
            print(f"✓ 已复制 APK 交付物：{dst.name}")

    # 2. 为 Gitee 生成 90 MiB 分卷（单附件上限 100 MB）
    full = DIST / f"agentchat-separated_{VERSION}.zip"
    split_dir = DIST / "gitee-split"
    split_dir.mkdir(parents=True, exist_ok=True)
    parts = [split_dir / f"agentchat-separated_{VERSION}{ext}" for ext in (".z01", ".z02", ".zip")]
    for p in parts:
        if p.is_file():
            p.unlink()
    # zip -s 90m <full> --out <split_dir>/<basename>.zip 生成 .z01/.z02/.zip
    out_base = split_dir / f"agentchat-separated_{VERSION}.zip"
    run(["zip", "-s", "90m", str(full), "--out", str(out_base)], cwd=DIST)
    for p in parts:
        if not p.is_file():
            raise RuntimeError(f"分卷生成失败：{p}")
        if p.stat().st_size >= GITEE_LIMIT:
            raise RuntimeError(f"分卷超过 Gitee 100MB 上限：{p}")
        print(f"✓ Gitee 分卷：{p.name} ({p.stat().st_size / 1024 / 1024:.1f} MiB)")

    # 3. 写发行说明（自动附 SHA-256）
    body = [
        f"# AgentChat {VERSION}",
        "",
        "## 本次更新",
        "- **双通道实时截图**：`screen_start.source=server` 采集服务端所在机器画面（输入服务端系统锁屏密码，"
        "经 Linux PAM 实时校验）；`source=client` 由客户端自己发起抓拍本机画面上传（桌面 `screen_capture.py` / "
        "Android MediaProjection，无需服务端密码）。两通道均 `owner_id=target_id=发起者`，仅回显本人与指定 Agent。",
        "- **Agent 周期查看与分析画面**：修正旧版反向指令文案；`ScreenAgentNudgeService` 随新帧下发含来源、"
        "完整 URL 与最近 3 帧的 `screen_instruction`；Agent 下载帧、对比变化并交给绑定的 agent runtime 分析异常原因，"
        "静默帧不刷屏，画面静止时周期兜底巡检。",
        "- **独立存储与清理**：`screen_frames` / `screen_sessions` 新增 `source` 列（平滑升级），"
        "`ScreenRetentionService` 每 6 小时清理超过 30 天（默认）旧帧与无引用文件。",
        "- **客户端/服务端分离包**：纯客户端与纯服务端各有 deb / AppImage，服务端另有绿色 tar.gz；"
        "客户端含无 PAM 依赖的 `screen_capture.py`，不含后端/Agent/JRE/服务端 `screen_auth.py`。",
        "- **Android 客户端 APK 1.0.6**：Kotlin + Compose + OkHttp，聊天页可选「服务端机器画面」或「本机手机画面」。",
        "",
        "## 下载",
        "| 文件 | 说明 |",
        "|---|---|",
        f"| `agentchat-client_{VERSION}_amd64.deb` / `_x86_64.AppImage` | 纯客户端（含本机抓屏 `screen_capture.py`，不含服务端 screen_auth.py） |",
        f"| `agentchat-server_{VERSION}_amd64.deb` / `_x86_64.AppImage` / `_x86_64.tar.gz` | 纯服务端（Java 21 自包含后端 + `scripts/screen_auth.py` PAM 本机采集 + Agent 运行时） |",
        f"| `agentchat_{VERSION}_amd64.deb` / `_x86_64.AppImage` | 一体化单机包（服务端 + GUI） |",
        f"| `agentchat-separated_{VERSION}.zip` | 分离版整包（GitHub 完整单 zip；Gitee 见 .z01/.z02/.zip 分卷） |",
        f"| `agentchat-source-{VERSION}.zip` | 项目源码（含 Android 客户端源码） |",
        f"| `AgentChat-{APK_VERSION}-release.apk` / `-debug.apk` / `-debug.zip` | Android 手机客户端 |",
        "",
        f"Gitee 分卷还原：`zip -s 0 agentchat-separated_{VERSION}.zip --out agentchat-separated-full.zip`；"
        "因 Gitee 仓库附件配额限制，Gitee Release 仅保留分卷整包、一体化包、客户端 deb、源码、校验和与 APK，"
        "其余独立客户端/服务端 deb、AppImage、tar.gz 均包含在分卷整包内（GitHub Release 提供全部单文件）。",
        "",
        "## SHA-256 校验和",
        "```text",
    ]
    for name in CORE_ASSETS:
        p = DIST / name
        if p.is_file():
            body.append(f"{sha256(p)}  {name}")
    body += ["```", "", "MIT License；第三方声明见 THIRD_PARTY_NOTICES.md。"]
    notes = DIST / f"RELEASE-NOTES-{VERSION}.md"
    notes.write_text("\n".join(body) + "\n", encoding="utf-8")
    print(f"✓ 已生成发行说明：{notes}")
    return notes


def github(notes_path):
    assets = [DIST / n for n in CORE_ASSETS if (DIST / n).is_file()]
    try:
        run(["gh", "release", "view", GH_TAG], cwd=ROOT)
        exists = True
    except subprocess.CalledProcessError:
        exists = False
    if exists:
        run(["gh", "release", "upload", GH_TAG, "--clobber"] + [str(a) for a in assets], cwd=ROOT)
        print(f"✓ 已更新 GitHub Release {GH_TAG}")
    else:
        cmd = ["gh", "release", "create", GH_TAG, "--title", RELEASE_NAME,
               "--notes-file", str(notes_path)] + [str(a) for a in assets]
        run(cmd, cwd=ROOT)
        print(f"✓ 已创建 GitHub Release {GH_TAG}")
    for a in assets:
        print(f"  - {a.name} ({a.stat().st_size / 1024 / 1024:.1f} MiB)")


def gitee_api(url, data=None, method="GET", timeout=60):
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
    else:
        body = None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("User-Agent", "agentchat-release-uploader")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8").strip()
        return json.loads(raw) if raw else {}


def gitee_upload(token, release_id, path):
    url = f"{GITEE_API}/releases/{release_id}/attach_files"
    boundary = "----AgentChatBoundary7MA4YWxk"
    # Gitee 会把 multipart filename 里的 '+' 当成空格，必须写成 %2B 才能保留 '+'
    safe_name = path.name.replace("+", "%2B")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="access_token"\r\n\r\n{token}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("User-Agent", "agentchat-release-uploader")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    with urllib.request.urlopen(req, timeout=900) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    if not (result.get("browser_download_url") or result.get("name")):
        raise RuntimeError(f"上传 {path.name} 失败：{result}")
    print(f"  ✓ {path.name} ({path.stat().st_size / 1024 / 1024:.1f} MiB)")


def gitee(notes_path):
    token = (Path.home() / ".config/gitee/token").read_text(encoding="utf-8").strip()
    body = notes_path.read_text(encoding="utf-8")
    existing = None
    try:
        rels = gitee_api(f"{GITEE_API}/releases?per_page=30", data={"access_token": token})
        for rel in rels:
            if rel.get("tag_name") == GITEE_TAG:
                existing = gitee_api(f"{GITEE_API}/releases/{rel['id']}",
                                     data={"access_token": token})
                break
    except Exception:
        pass
    if existing:
        rid = existing["id"]
        gitee_api(f"{GITEE_API}/releases/{rid}",
                  data={"access_token": token, "tag_name": GITEE_TAG,
                        "name": RELEASE_NAME, "body": body}, method="PATCH")
        print(f"✓ 已更新 Gitee Release {GITEE_TAG} (id={rid})")
    else:
        created = gitee_api(f"{GITEE_API}/releases", data={
            "access_token": token,
            "tag_name": GITEE_TAG,
            "name": RELEASE_NAME,
            "body": body,
            "target_commitish": "main",
            "prerelease": False,
        }, method="POST")
        if not created.get("id"):
            raise RuntimeError(f"创建 Gitee Release 失败：{created}")
        rid = created["id"]
        print(f"✓ 已创建 Gitee Release {GITEE_TAG} (id={rid})")

    # 清理既有附件（避免上次失败留下的空格名/重复资产占用 1 GiB 配额）
    try:
        old = gitee_api(f"{GITEE_API}/releases/{rid}/attach_files", data={"access_token": token})
        for a in old:
            gitee_api(f"{GITEE_API}/releases/{rid}/attach_files/{a['id']}",
                      data={"access_token": token}, method="DELETE")
        print(f"✓ 已清理旧附件 {len(old)} 个")
    except Exception as e:
        print(f"  ⚠ 清理旧附件时出现异常：{e}", file=sys.stderr)

    split_dir = DIST / "gitee-split"
    assets = [DIST / n for n in GITEE_CORE_ASSETS if (DIST / n).is_file()]
    assets += [split_dir / n for n in GITEE_SPLIT_ASSETS if (split_dir / n).is_file()]
    for a in assets:
        if a.stat().st_size >= GITEE_LIMIT:
            print(f"  ⚠ 跳过超过 100MB 的资产：{a.name}", file=sys.stderr)
            continue
        gitee_upload(token, rid, a)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "github", "gitee", "all"])
    args = parser.parse_args()
    notes = prepare()
    if args.action in ("github", "all"):
        github(notes)
    if args.action in ("gitee", "all"):
        gitee(notes)
    print("全部完成")
