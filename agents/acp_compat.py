#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ACP agent 的跨发行版兼容层。

解决三类"换机器/升级 agent 后静默失效"的问题：

1. 同一 agent 在不同版本里 ACP 入口可能是子命令，也可能是独立二进制
   （如 `opencode acp` / `codex-acp`）。这里按顺序实际握手探测，把**当前版本
   真正可用**的命令固化到用户 profile，而不是永远相信内置目录里的字符串。
2. 不同发行版安装 agent 的前置工具不同（nodejs/pipx/cargo），按包家族给出
   安装提示，且不假装知道第三方 agent 的官方包名。
3. 探测只做标准 ACP initialize 握手，成功即返回；不做 prompt，不花钱、
   不发消息。

用法：
  python3 agents/acp_compat.py check <agent> [--fix] [--json] [--timeout 12]
  python3 agents/acp_compat.py check --all [--json]
  python3 agents/acp_compat.py hint <agent> [--json]
"""

import argparse
import json
import os
import select
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import agent_bindings  # noqa: E402
import env_setup  # noqa: E402

# 按 agent 版本演进整理的候选入口；探测会逐个验证，猜错不会破坏绑定。
# 内置目录/acp.json 的 acp_cmd 与用户 profile 的 acp_cmd_candidates 优先于这里。
ACP_COMMAND_CANDIDATES = {
    "claude": ["claude-agent-acp", "claude acp"],
    "codex": ["codex-acp", "codex acp"],
    "opencode": ["opencode acp"],
    "hermes": ["hermes acp"],
    "kimi": ["kimi acp"],
    "kiro": ["kiro-cli acp"],
    "qwen": ["qwen --acp", "qwen acp"],
    "gemini": ["gemini --acp", "gemini acp"],
    "copilot": ["copilot --acp --stdio", "copilot --acp"],
    "cursor": ["agent acp"],
    "grok": ["grok agent stdio", "grok-build agent stdio"],
    "goose": ["goose acp"],
    "augment": ["auggie --acp", "auggie acp"],
    "junie": ["junie --acp true", "junie --acp"],
    "qoder": ["qoder --acp", "qoder acp"],
}

# 只写能站得住脚的安装方式；不确定的 agent 一律指向官方文档，
# 避免给出"看起来像命令、实际装不上"的提示。
ACP_INSTALL_SPECS = {
    "claude": {
        "method": "official",
        "install": "按 Anthropic 官方方式安装 Claude Code，并确保 claude-agent-acp 在 PATH 中",
        "url": "https://docs.anthropic.com/en/docs/claude-code/setup",
        "notes": "ACP 入口可能是独立二进制 claude-agent-acp，也可能是 claude acp 子命令；用 acp-check 自动判定。",
    },
    "codex": {
        "method": "official",
        "install": "按 OpenAI 官方方式安装 Codex，并确保 codex-acp 或 codex acp 可用",
        "url": "https://github.com/openai/codex",
        "notes": "不同版本 ACP 入口不同；用 acp-check 自动判定。",
    },
    "opencode": {
        "method": "npm",
        "install": "npm install -g opencode-ai",
        "url": "https://opencode.ai/docs/",
        "notes": "ACP 入口为 opencode acp。",
    },
    "hermes": {
        "method": "official",
        "install": "安装 Hermes 桌面版后执行 agentchat --fix-hermes-acp；脚本会自动定位 runtime",
        "url": "",
        "notes": "桌面版 runtime 是 PyInstaller 打包，ACP 依赖需注入 _internal；升级后重跑 fix 即可。",
    },
    "qwen": {
        "method": "npm",
        "install": "npm install -g @qwen-code/qwen-code",
        "url": "https://github.com/QwenLM/qwen-code",
        "notes": "ACP 入口为 qwen --acp。",
    },
    "gemini": {
        "method": "npm",
        "install": "npm install -g @google/gemini-cli",
        "url": "https://github.com/google-gemini/gemini-cli",
        "notes": "ACP 入口为 gemini --acp。",
    },
    "copilot": {
        "method": "npm",
        "install": "npm install -g @github/copilot",
        "url": "https://github.com/github/copilot-cli",
        "notes": "ACP 入口为 copilot --acp --stdio。",
    },
}

# 前置工具按发行版包家族给出；真正的 agent 安装命令保持与发行版无关。
PREREQ_COMMANDS = {
    "npm": {
        "debian": "sudo apt install nodejs npm",
        "redhat": "sudo dnf install nodejs npm",
        "arch": "sudo pacman -S nodejs npm",
        "suse": "sudo zypper install nodejs npm",
        "alpine": "sudo apk add nodejs npm",
        "unknown": "请用发行版包管理器安装 Node.js 与 npm",
    },
    "pipx": {
        "debian": "sudo apt install pipx",
        "redhat": "sudo dnf install pipx",
        "arch": "sudo pacman -S pipx",
        "suse": "sudo zypper install pipx",
        "alpine": "sudo apk add pipx",
        "unknown": "请用发行版包管理器安装 pipx",
    },
    "cargo": {
        "debian": "sudo apt install cargo",
        "redhat": "sudo dnf install cargo",
        "arch": "sudo pacman -S rustup",
        "suse": "sudo zypper install cargo",
        "alpine": "sudo apk add cargo",
        "unknown": "请用发行版包管理器安装 Rust/cargo",
    },
    "official": {},
    "generic": {},
}

GENERIC_ACP_DOCS = "https://agentclientprotocol.com/get-started/agents"


def install_hint(agent_type, family=None, os_release_path="/etc/os-release"):
    """返回某 agent 在当前发行版上的安装提示 dict。"""
    atype = agent_bindings.normalize_agent_type(agent_type)
    info = agent_bindings.AGENT_CATALOG.get(atype, {}) or {}
    spec = ACP_INSTALL_SPECS.get(atype, {})
    method = spec.get("method") or "generic"
    fam = family or env_setup.distro_family(env_setup.parse_os_release(os_release_path))
    label = info.get("label") or atype
    bins = info.get("bins") or []
    head = bins[0] if bins else atype
    candidates = candidate_commands(atype)

    if spec.get("install"):
        install = spec["install"]
    else:
        install = f"请按 {label} 官方文档安装，并确保 {head} 在 PATH 中"
    url = spec.get("url") or GENERIC_ACP_DOCS
    return {
        "agent": atype,
        "label": label,
        "distro_family": fam,
        "bins": bins,
        "acp_cmd_candidates": candidates,
        "prerequisite": PREREQ_COMMANDS.get(method, {}).get(fam, ""),
        "install": install,
        "official_url": url,
        "notes": spec.get("notes", ""),
    }


def _as_list(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def candidate_commands(agent_type, configured=""):
    """汇总候选命令并去重：显式命令 > 用户 profile > 内置目录 > 兼容表。"""
    atype = agent_bindings.normalize_agent_type(agent_type)
    catalog = agent_bindings.AGENT_CATALOG.get(atype, {}) or {}
    prof = agent_bindings.ACP_PROFILES.get(atype, {}) or {}
    raw = []
    raw.append((configured or "").strip())
    raw.extend(_as_list(prof.get("acp_cmd_candidates")))
    raw.append(str(catalog.get("acp_cmd") or "").strip())
    raw.extend(_as_list(catalog.get("acp_cmd_candidates")))
    raw.extend(ACP_COMMAND_CANDIDATES.get(atype, []))

    out = []
    seen = set()
    for cmd in raw:
        if not cmd or cmd in seen:
            continue
        seen.add(cmd)
        resolved = agent_bindings.resolve_acp_command(atype, cmd)
        if resolved and resolved not in out:
            out.append(resolved)
    return out


def _probe_env(agent_type, command):
    """构造探测子进程环境：凭证/env.d + profile 静态变量 + Hermes HOME。"""
    env = os.environ.copy()
    env.update(agent_bindings.acp_env(agent_type, command))
    try:
        import agent_runtime  # 延迟导入，避免模块初始化时循环依赖
        env.update(agent_runtime._build_env({"agent_type": agent_type}))
    except Exception:
        pass
    return env


def probe_acp_command(agent_type, command, timeout=12, env=None, cwd=None,
                      popen_factory=None):
    """用一次标准 initialize 握手验证 ACP 命令是否真能用。

    返回 (ok, detail)。握手成功即 kill 子进程；不发 prompt，不消耗 agent 额度。
    """
    command = (command or "").strip()
    if not command:
        return False, "命令为空"
    try:
        args = shlex.split(command)
    except ValueError as e:
        return False, f"命令解析失败：{e}"
    if not args:
        return False, "命令为空"

    popen = popen_factory or subprocess.Popen
    proc = None
    try:
        proc = popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1,
            cwd=cwd, env=env if env is not None else _probe_env(agent_type, command),
        )
        protocol = agent_bindings.acp_protocol(agent_type)
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": protocol.get("version", 1),
                "clientCapabilities": protocol.get("clientCapabilities", {}),
                "clientInfo": protocol.get("clientInfo", {"name": "agentchat", "version": "1.0"}),
            },
        }
        proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        ready, _, _ = select.select([proc.stdout], [], [], timeout)
        if not ready:
            return False, f"握手超时（{timeout}s）"
        line = proc.stdout.readline()
        if not line:
            return False, "握手无响应（进程可能已退出）"
        try:
            resp = json.loads(line.strip())
        except (TypeError, ValueError):
            return False, "握手响应不是 JSON"
        if not isinstance(resp, dict) or resp.get("id") != 1:
            return False, "握手响应 id 不匹配"
        if isinstance(resp.get("error"), dict):
            msg = resp["error"].get("message") or resp["error"]
            return False, f"agent 拒绝握手：{msg}"
        result = resp.get("result")
        if not isinstance(result, dict) or "protocolVersion" not in result:
            return False, "握手响应缺少 protocolVersion"
        return True, f"握手成功（协议版本 {result['protocolVersion']}）"
    except FileNotFoundError:
        return False, "找不到可执行程序"
    except Exception as e:
        return False, f"探测异常：{e}"
    finally:
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            except Exception:
                pass


def verify_or_fix(agent_type, configured="", persist=True, timeout=12,
                  popen_factory=None, env=None):
    """探测并（可选）固化可用命令，返回结构化结果。"""
    atype = agent_bindings.normalize_agent_type(agent_type)
    if not atype or atype == "mock":
        return {"agent": atype, "ok": False, "command": "", "changed": False,
                "profile": "", "reason": "非法或无需探测的 agent", "attempts": []}

    current = (configured or "").strip() or str(
        agent_bindings.AGENT_CATALOG.get(atype, {}).get("acp_cmd") or "").strip()
    attempts = []
    chosen = ""
    detail = ""
    for cmd in candidate_commands(atype, configured):
        ok, msg = probe_acp_command(atype, cmd, timeout=timeout, env=env,
                                    popen_factory=popen_factory)
        attempts.append({"command": cmd, "ok": ok, "detail": msg})
        if ok:
            chosen, detail = cmd, msg
            break

    result = {
        "agent": atype, "ok": bool(chosen), "command": chosen,
        "changed": False, "profile": "", "reason": detail or "所有候选命令握手失败",
        "attempts": attempts,
    }
    if not chosen:
        return result

    if persist and chosen != current:
        saved, path_or_err = agent_bindings.save_user_profile(atype, {"acp_cmd": chosen})
        result["changed"] = bool(saved)
        result["profile"] = path_or_err if saved else ""
        if not saved:
            result["reason"] += f"；固化命令失败：{path_or_err}"
    return result


def _print_hint(hint):
    print(f"Agent      : {hint['label']} ({hint['agent']})")
    print(f"发行版家族 : {hint['distro_family']}")
    if hint["prerequisite"]:
        print(f"前置工具   : {hint['prerequisite']}")
    print(f"安装       : {hint['install']}")
    if hint["acp_cmd_candidates"]:
        print("ACP 候选   : " + " / ".join(hint["acp_cmd_candidates"]))
    if hint["official_url"]:
        print(f"参考文档   : {hint['official_url']}")
    if hint["notes"]:
        print(f"说明       : {hint['notes']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="ACP agent 发行版兼容检查")
    sub = parser.add_subparsers(dest="action", required=True)

    p_check = sub.add_parser("check", help="握手探测并给出可用 ACP 命令")
    p_check.add_argument("agent", nargs="?", default="")
    p_check.add_argument("--all", action="store_true", help="探测全部已配置的 ACP agent")
    p_check.add_argument("--fix", action="store_true", help="把可用命令写入用户 profile")
    p_check.add_argument("--json", action="store_true")
    p_check.add_argument("--timeout", type=int, default=12)

    p_hint = sub.add_parser("hint", help="查看当前发行版的安装提示")
    p_hint.add_argument("agent")
    p_hint.add_argument("--json", action="store_true")
    p_hint.add_argument("--os-release", default="/etc/os-release")

    args = parser.parse_args(argv)

    if args.action == "hint":
        hint = install_hint(args.agent, os_release_path=args.os_release)
        if args.json:
            print(json.dumps(hint, ensure_ascii=False, indent=2))
        else:
            _print_hint(hint)
        return 0

    targets = []
    if args.all:
        for aid, info in agent_bindings.AGENT_CATALOG.items():
            if str(info.get("mode") or "") != "acp":
                continue
            if not (info.get("acp_cmd") or ACP_COMMAND_CANDIDATES.get(aid)):
                continue
            targets.append(aid)
    elif args.agent:
        targets = [args.agent]
    else:
        parser.error("check 需要 <agent> 或 --all")

    results = [verify_or_fix(aid, persist=args.fix, timeout=args.timeout) for aid in targets]
    if args.json:
        print(json.dumps(results if args.all else results[0], ensure_ascii=False, indent=2))
    else:
        for r in results:
            status = "OK" if r["ok"] else "FAIL"
            print(f"[{status}] {r['agent']}: {r['reason']}")
            if r["ok"]:
                print(f"    可用命令: {r['command']}")
            if r["changed"]:
                print(f"    已固化到用户 profile: {r['profile']}")
            if not r["ok"]:
                hint = install_hint(r["agent"])
                _print_hint(hint)
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
