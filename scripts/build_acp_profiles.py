#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 AgentChat 内置 AGENT_CATALOG 生成 acp_profiles 默认配置目录。

输出结构：
    agents/acp_profiles/
      README.md
      _common.json
      _index.json
      claude/acp.json
      codex/acp.json
      hermes/acp.json
      ...

设计要点：
  - 只导出“默认配置”，不读取任何 env 文件，不写入明文 API Key。
  - 凭证只写 credential_ref / cred_env，实际值仍放 ~/.config/agentchat/env*。
  - 默认不覆盖已存在文件，避免破坏用户修改；需要重建时用 --force。
  - 生成后 agent_bindings 会自动加载这些 profile；新增 agent 只需在
    acp_profiles/<新agent>/acp.json 写一份配置，AGENT_CATALOG 会自动吸收。
"""

import argparse
import json
import os
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
AGENTS_DIR = os.path.join(PROJECT_ROOT, "agents")
DEFAULT_OUTPUT = os.path.join(AGENTS_DIR, "acp_profiles")

# 生成脚本必须读取“原始内置目录”，不能被已有 acp_profiles 反向污染。
os.environ["AGENTCHAT_SKIP_ACP_PROFILES"] = "1"
if AGENTS_DIR not in sys.path:
    sys.path.insert(0, AGENTS_DIR)
import agent_bindings  # noqa: E402


COMMON_PROFILE = {
    "version": 1,
    "description": "AgentChat ACP 公共默认参数。各 agent 的 acp.json 可覆盖这里。",
    "protocol": {
        "version": 1,
        "clientCapabilities": {},
        "clientInfo": {"name": "agentchat", "version": "1.0"},
        "mcpServers": [],
    },
    "env": {
        "global_env_file": "~/.config/agentchat/env",
        "env_dir": "~/.config/agentchat/env.d",
        "proxy_env_var": "PROXY_URL",
        "static": {},
    },
    "state": {
        "session_id_store": "~/.config/agentchat/bindings.json",
        "binding_store": "~/.config/agentchat/bindings.json",
        "collab_store": "~/.config/agentchat/collab_settings.json",
    },
    "security": {
        "allow_plaintext_key": False,
        "note": "profile 只写凭证引用/环境变量名，明文 API Key 放 env 或 env.d/*.env。",
    },
}

NOTES = {
    "hermes": "【已真机验证】Hermes 桌面版 runtime 自动探测；HERMES_HOME 由代码动态注入；ACP 依赖 wheel 由 fix_hermes_acp.py 注入 runtime _internal。",
    "opencode": "【已真机验证】默认二进制在 ~/.opencode/bin/opencode；原生模型配置在 ~/.config/opencode/opencode.jsonc。",
    "grok": "【已真机验证，依赖本机 Clash 代理】ACP 命令为 grok agent stdio；agnes 端点需要 PROXY_URL；凭证只写引用，明文放 env.d/grok.env。",
    "goose": "【仅官方命令，待真机验证】Block 出品，ACP 官方目录命令 goose acp；需先安装 goose CLI 并配置 provider。",
    "augment": "【仅官方命令，待真机验证】Augment Code 的 Auggie，ACP 官方目录命令 auggie --acp；token 走 AUGMENT_API_TOKEN。",
    "junie": "【仅官方命令，待真机验证】JetBrains Junie，ACP 官方目录命令 junie --acp true；需先安装 junie CLI 并登录。",
    "qoder": "【仅官方命令，待真机验证】Alibaba Qoder CLI，ACP 官方目录命令 qoder --acp；需先安装并登录。",
    "workbuddy": "当前目录里是 CLI 模式，不是 ACP；保留占位，方便后续统一查看。",
    "mock": "本地验证用，不是真实 ACP agent。",
}

# 命令出处统一记录，便于审阅配置正确性。
COMMAND_SOURCE = "https://agentclientprotocol.com/get-started/agents"


def write_text(path, text, force=False):
    """原子写入文本文件；默认不覆盖已存在文件。"""
    if os.path.exists(path) and not force:
        print(f"[跳过] 已存在：{path}（如要重建请加 --force）")
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".acp-profile-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    print(f"[写入] {path}")
    return True


def write_json(path, data, force=False):
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return write_text(path, text, force=force)


def make_agent_profile(agent_id, info):
    """从 AGENT_CATALOG 的一条记录生成独立 acp.json。"""
    mode = (info.get("mode") or "cli").strip().lower()
    bins = list(info.get("bins") or [])
    resolver = "none"
    if agent_id == "hermes":
        resolver = "hermes_desktop"
    elif bins:
        resolver = "path_lookup"

    return {
        "id": agent_id,
        "label": info.get("label") or agent_id,
        "version": 1,
        "enabled": mode == "acp",
        "mode": mode,
        "acp_cmd": info.get("acp_cmd") or "",
        "cli_cmd": info.get("cli_cmd") or "",
        "bins": bins,
        "cred_env": info.get("cred_env") or "",
        "credential_ref": "",
        "env_file": (
            "~/.config/agentchat/env" if agent_id == "hermes"
            else f"~/.config/agentchat/env.d/{agent_id}.env"
        ),
        "proxy_env_var": "PROXY_URL" if agent_id == "grok" else "",
        "resolver": {"type": resolver},
        "protocol": dict(COMMON_PROFILE["protocol"]),
        "verified": agent_id in ("hermes", "opencode", "grok"),
        "command_source": COMMAND_SOURCE if mode == "acp" else "",
        "notes": NOTES.get(agent_id, "由 AgentChat 内置目录导出。可按需要修改本文件。"),
    }


def make_index(profiles):
    return {
        "version": 1,
        "description": "AgentChat ACP 配置索引；每个 agent 一个目录。",
        "agents": [
            {
                "id": aid,
                "label": prof.get("label", aid),
                "mode": prof.get("mode", ""),
                "enabled": bool(prof.get("enabled")),
                "path": f"{aid}/acp.json",
            }
            for aid, prof in sorted(profiles.items())
        ],
    }


README = """# AgentChat ACP Profiles

这个目录保存每个 agent 的 ACP 默认配置。

## 结构

```text
acp_profiles/
  README.md
  _common.json          # 公共默认值：协议版本、clientCapabilities、mcpServers 等
  _index.json           # 索引，便于查看有哪些 agent
  hermes/acp.json       # Hermes 的启动命令、探测方式、凭证映射等
  opencode/acp.json
  grok/acp.json
  ...
```

## 加载顺序

```text
内置 AGENT_CATALOG
  < 本目录 _common.json
  < 本目录 <agent>/acp.json
  < ~/.config/agentchat/acp.d/_common.json
  < ~/.config/agentchat/acp.d/<agent>/acp.json
  < bindings.json 里该账户该 agent 的 command/mode/workdir 覆盖
```

## 新增一个 agent

复制任一目录，例如：

```bash
cp -r hermes myagent
```

然后编辑 `myagent/acp.json`：

- `id` 改成 `myagent`
- `label` 改成展示名
- `acp_cmd` 填 ACP 启动命令
- `bins` 填可执行文件名候选
- `cred_env` 填该 agent 需要的 API Key 环境变量名
- `credential_ref` 只填引用名，不要填明文 Key

保存后重启 agentchat；如果是 GUI 里改的，点『重新载入配置』即可立即生效。

GUI 里也可以用『系统命令 → ACP配置目录 → 生成/补齐默认配置』重新生成。

## 安全约定

- 本目录不放明文 API Key。
- 明文凭证放 `~/.config/agentchat/env` 或 `~/.config/agentchat/env.d/<agent>.env`。
- ACP sessionId 属于运行状态，放 `~/.config/agentchat/bindings.json`，不放这里。

## 重建

```bash
python3 scripts/build_acp_profiles.py          # 只补齐缺失文件
python3 scripts/build_acp_profiles.py --force  # 强制覆盖所有默认文件
```
"""


def main():
    parser = argparse.ArgumentParser(description="生成 AgentChat acp_profiles 默认配置目录")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help=f"输出目录（默认：{DEFAULT_OUTPUT}）")
    parser.add_argument("--force", action="store_true",
                        help="覆盖已存在的默认配置（会丢弃这些文件里的用户修改）")
    args = parser.parse_args()

    out = os.path.abspath(os.path.expanduser(args.output))

    profiles = {}
    for aid, info in agent_bindings.BUILTIN_AGENT_CATALOG.items():
        profiles[aid] = make_agent_profile(aid, info)

    write_json(os.path.join(out, "_common.json"), COMMON_PROFILE, force=args.force)
    for aid, prof in profiles.items():
        write_json(os.path.join(out, aid, "acp.json"), prof, force=args.force)
    write_json(os.path.join(out, "_index.json"), make_index(profiles), force=args.force)
    write_text(os.path.join(out, "README.md"), README, force=args.force)

    print(f"\n完成：{out}")
    print(f"共 {len(profiles)} 个 agent profile。默认不覆盖已有文件；需要重建请加 --force。")


if __name__ == "__main__":
    main()
