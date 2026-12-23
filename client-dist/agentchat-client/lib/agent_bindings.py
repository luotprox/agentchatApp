#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 账户 <-> Agent 实例绑定存储层（无GUI 与 GUI 共用）。

设计要点：
  - 绑定表存本地 ~/.config/agentchat/bindings.json，与服务端无关；
    agent 进程、凭证引用、sessionId 都在用户本机。
  - 复合键 (account_id, agent_type) 唯一确定一个 agent 实例。
  - 只存凭证「引用/别名」，绝不存明文 API Key。
  - 原子写入 + 文件权限 600，避免写入中途损坏与敏感信息泄露。

数据结构：
  {
    "version": 1,
    "bindings": [
      {
        "account_id": "001",
        "agent_type": "claude",
        "credential_ref": "KEY_CLAUDE_MAIN",   # 环境变量名或别名，非明文
        "session_id": "",                       # 唤醒时由驱动的 adapter 填入
        "workdir": "",                          # agent 工作目录（可选）
        "created_at": "2026-12-12 20:40:00"
      }
    ]
  }
"""

import os
import sys
import json
import re
import shlex
import shutil
import tempfile
import copy
from datetime import datetime

CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
BINDINGS_FILE = os.path.join(CONFIG_DIR, "bindings.json")

# AgentChat MCP：默认开启。
# 开关文件缺省即视为开启（新机器 / 新配置目录也默认带 MCP），
# 只有显式写入 {"enabled": false} 才关闭。mcp_setup 的 on/off 负责写这个文件。
MCP_NAME = "agentchat"
MCP_SETTINGS_FILE = os.path.join(CONFIG_DIR, "mcp_settings.json")
_MCP_SERVER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")

# ACP 默认配置目录（随软件安装，只读）与用户覆盖目录（可写）
ACP_PROFILES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "acp_profiles")
USER_ACP_PROFILES_DIR = os.path.join(CONFIG_DIR, "acp.d")
_ACP_COMMON = {}
ACP_PROFILES = {}

# 常见 agent 目录：
#   label   展示名
#   bins    候选可执行名（用于探测）
#   mode    驱动模式：acp(常驻会话) / cli(非交互命令) / mock(本地模拟，验证用)
#   acp_cmd ACP 启动命令（stdio JSON-RPC）
#   cli_cmd CLI 非交互命令模板，{prompt} 会被替换为实际内容
#   cred_env 凭证应注入的环境变量名（从 credential_ref 指向的环境变量读取）
# 覆盖用户明确要求的 hermes/workbuddy/opencode/codex/claude/grok，并补充主流 ACP agent。
AGENT_CATALOG = {
    "claude":    {"label": "Claude Code", "bins": ["claude-agent-acp", "claude"], "mode": "acp", "acp_cmd": "claude-agent-acp", "cli_cmd": "claude -p \"{prompt}\" --output-format text", "cred_env": "ANTHROPIC_API_KEY"},
    "codex":     {"label": "OpenAI Codex", "bins": ["codex-acp", "codex"], "mode": "acp", "acp_cmd": "codex-acp", "cli_cmd": "codex exec \"{prompt}\"", "cred_env": "OPENAI_API_KEY"},
    "opencode":  {"label": "OpenCode", "bins": ["opencode"], "mode": "acp", "acp_cmd": "opencode acp", "cli_cmd": "opencode run \"{prompt}\"", "cred_env": ""},
    "hermes":    {"label": "Hermes Agent (含中文桌面版)", "bins": ["hermes"], "mode": "acp", "acp_cmd": "hermes acp", "cli_cmd": "", "cred_env": ""},
    "kimi":      {"label": "Kimi CLI", "bins": ["kimi"], "mode": "acp", "acp_cmd": "kimi acp", "cli_cmd": "", "cred_env": ""},
    "kiro":      {"label": "Kiro CLI", "bins": ["kiro-cli"], "mode": "acp", "acp_cmd": "kiro-cli acp", "cli_cmd": "", "cred_env": ""},
    "qwen":      {"label": "Qwen Code", "bins": ["qwen"], "mode": "acp", "acp_cmd": "qwen --acp", "cli_cmd": "", "cred_env": ""},
    # 命令出处：ACP 官方 agent 目录 https://agentclientprotocol.com/get-started/agents
    "gemini":    {"label": "Gemini CLI", "bins": ["gemini"], "mode": "acp", "acp_cmd": "gemini --acp", "cli_cmd": "gemini -p \"{prompt}\"", "cred_env": "GEMINI_API_KEY"},
    "copilot":   {"label": "GitHub Copilot CLI", "bins": ["copilot"], "mode": "acp", "acp_cmd": "copilot --acp --stdio", "cli_cmd": "", "cred_env": ""},
    "cursor":    {"label": "Cursor Agent", "bins": ["agent"], "mode": "acp", "acp_cmd": "agent acp", "cli_cmd": "", "cred_env": ""},
    "grok":      {"label": "Grok Build (xAI) - 实测支持ACP", "bins": ["grok", "grok-build"], "mode": "acp", "acp_cmd": "grok agent stdio", "cli_cmd": "grok -p \"{prompt}\"", "cred_env": "XAI_API_KEY"},
    # 以下四种为补充的热门 ACP agent（命令均来自官方目录，非实测，标注为"待真机验证"）
    "goose":     {"label": "Goose (Block) - ACP官方", "bins": ["goose"], "mode": "acp", "acp_cmd": "goose acp", "cli_cmd": "goose run -t \"{prompt}\"", "cred_env": ""},
    "augment":   {"label": "Augment Code (Auggie) - ACP官方", "bins": ["auggie"], "mode": "acp", "acp_cmd": "auggie --acp", "cli_cmd": "", "cred_env": "AUGMENT_API_TOKEN"},
    "junie":     {"label": "Junie (JetBrains) - ACP官方", "bins": ["junie"], "mode": "acp", "acp_cmd": "junie --acp true", "cli_cmd": "", "cred_env": ""},
    "qoder":     {"label": "Qoder CLI (Alibaba) - ACP官方", "bins": ["qoder"], "mode": "acp", "acp_cmd": "qoder --acp", "cli_cmd": "", "cred_env": ""},
    "workbuddy": {"label": "WorkBuddy", "bins": ["workbuddy"], "mode": "cli", "acp_cmd": "", "cli_cmd": "workbuddy -p \"{prompt}\"", "cred_env": ""},
    "mock":      {"label": "Mock Agent (验证用)", "bins": [], "mode": "mock", "acp_cmd": "", "cli_cmd": "", "cred_env": ""},
}

# 原始内置目录快照：加载 profile 时从它重建，避免 reload 累积用户修改。
BUILTIN_AGENT_CATALOG = copy.deepcopy(AGENT_CATALOG)

# 常见别名归一化：用户可能输入 Claude Code / claude-code 等
_ALIASES = {
    "claude-code": "claude", "claudecode": "claude", "anthropic": "claude",
    "openai": "codex", "codex-cli": "codex",
    "opencode-ai": "opencode", "open-code": "opencode",
    "hermes-agent": "hermes",
    "github-copilot": "copilot", "copilot-cli": "copilot",
    "gemini-cli": "gemini", "qwen-code": "qwen",
    "auggie": "augment", "augment-code": "augment",
}
BUILTIN_ALIASES = dict(_ALIASES)


# ---------- ACP profiles 加载 ----------

def _deep_merge(dst, src):
    """递归合并 dict；list 和标量直接覆盖。"""
    if not isinstance(src, dict):
        return dst
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def _merge_mcp_servers(*groups):
    """按 name 合并多组 mcpServers；后者同名覆盖前者，保持插入顺序。"""
    result = {}
    order = []
    for group in groups:
        if not isinstance(group, list):
            continue
        for s in group:
            if not isinstance(s, dict):
                continue
            name = str(s.get("name") or "")
            if not name:
                continue
            if name not in result:
                order.append(name)
            result[name] = copy.deepcopy(s)
    return [result[n] for n in order]


def _read_json_file(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def acp_profiles_dir():
    return ACP_PROFILES_DIR


def user_acp_profiles_dir():
    return USER_ACP_PROFILES_DIR


def _load_profile_file(path, source):
    data = _read_json_file(path)
    if not data:
        return None
    aid = str(data.get("id") or data.get("agent_type") or "").strip().lower()
    if not aid:
        aid = os.path.basename(os.path.dirname(path)).strip().lower()
    if not aid:
        return None
    data["id"] = aid
    data["_source"] = source
    data["_path"] = path
    return data


def _apply_profiles_to_catalog():
    """把 profile 合并进 AGENT_CATALOG；新 id 会直接加入，便于新增 agent。"""
    global AGENT_CATALOG, _ALIASES
    AGENT_CATALOG = copy.deepcopy(BUILTIN_AGENT_CATALOG)
    _ALIASES = dict(BUILTIN_ALIASES)

    for aid, prof in ACP_PROFILES.items():
        entry = AGENT_CATALOG.setdefault(aid, {
            "label": aid, "bins": [], "mode": "cli",
            "acp_cmd": "", "cli_cmd": "", "cred_env": "",
        })
        for key in ("label", "bins", "mode", "acp_cmd", "acp_cmd_candidates",
                    "cli_cmd", "cred_env"):
            if key in prof:
                entry[key] = copy.deepcopy(prof[key])
        aliases = prof.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        for alias in aliases:
            s = str(alias).strip().lower()
            if s:
                _ALIASES[s] = aid


def mcp_default_enabled():
    """MCP 是否默认开启。开关文件不存在/损坏时一律视为开启（缺省开启）。"""
    try:
        with open(MCP_SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "enabled" in data:
            return bool(data["enabled"])
        return True
    except (FileNotFoundError, ValueError, OSError):
        return True


def _default_mcp_entry():
    """构造默认 MCP server 条目：用当前解释器拉起随软件安装的 mcp_server.py。"""
    addr = "127.0.0.1:8765"
    try:
        with open(os.path.join(CONFIG_DIR, "server_addr"), "r", encoding="utf-8") as f:
            raw = f.read().strip()
        if raw and ":" in raw and not raw.startswith("-"):
            host, _, port = raw.rpartition(":")
            if host in ("0.0.0.0", "::", ""):
                host = "127.0.0.1"
            addr = f"{host}:{port}"
    except (FileNotFoundError, OSError):
        pass
    py = os.environ.get("AGENTCHAT_PYTHON") or sys.executable or "python3"
    return {
        "name": MCP_NAME,
        "command": py,
        "args": [_MCP_SERVER_PY, "--addr", addr],
        "env": [],
    }


def _apply_default_mcp():
    """把默认 MCP 条目并入 _ACP_COMMON；关闭开关时确保移除。

    用户级 _common.json 里若已显式配置了 name=agentchat 的条目，则以用户条目
    为准（保留用户在 mcp_setup install 时写入的命令/地址），只在缺失时补默认项。
    """
    proto = _ACP_COMMON.setdefault("protocol", {})
    servers = proto.get("mcpServers") or []
    if not isinstance(servers, list):
        servers = []
    servers = [s for s in servers if isinstance(s, dict)]
    has = any(s.get("name") == MCP_NAME for s in servers)
    if mcp_default_enabled():
        if not has:
            servers.append(_default_mcp_entry())
    else:
        servers = [s for s in servers if s.get("name") != MCP_NAME]
    proto["mcpServers"] = servers


def reload_acp_profiles():
    """重新加载默认 / 用户 ACP profile。坏文件会被忽略，不影响主流程。"""
    global _ACP_COMMON, ACP_PROFILES
    _ACP_COMMON = {}
    ACP_PROFILES = {}

    # 生成脚本会设置该变量，确保从内置目录导出，不被已有 profile 污染。
    if os.environ.get("AGENTCHAT_SKIP_ACP_PROFILES") == "1":
        _apply_profiles_to_catalog()
        return

    for root in (ACP_PROFILES_DIR, USER_ACP_PROFILES_DIR):
        common = _read_json_file(os.path.join(root, "_common.json"))
        if common:
            _deep_merge(_ACP_COMMON, common)

    for root, source in ((ACP_PROFILES_DIR, "default"), (USER_ACP_PROFILES_DIR, "user")):
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            d = os.path.join(root, name)
            if not os.path.isdir(d):
                continue
            prof = _load_profile_file(os.path.join(d, "acp.json"), source)
            if not prof:
                continue
            aid = prof["id"]
            if aid in ACP_PROFILES:
                _deep_merge(ACP_PROFILES[aid], prof)
            else:
                ACP_PROFILES[aid] = prof

    # MCP 默认开启：并入公共 protocol（所有 agent 会话自动带上聊天查询工具）。
    _apply_default_mcp()

    _apply_profiles_to_catalog()


def user_profile_path(agent_id):
    """用户覆盖 profile 的落盘路径；非法 id 返回空串。"""
    aid = (agent_id or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", aid):
        return ""
    return os.path.join(USER_ACP_PROFILES_DIR, aid, "acp.json")


def save_user_profile(agent_id, patch):
    """原子写入用户覆盖 profile 并立即重载，让新命令当次生效。

    用途：ACP 命令探测找到当前版本真正可用的启动命令后固化下来，
    避免每次调用都重新猜命令，也避免升级 agent 后旧命令静默失效。
    """
    path = user_profile_path(agent_id)
    if not path:
        return False, "非法 agent id"
    if not isinstance(patch, dict) or not patch:
        return False, "无写入内容"
    aid = agent_id.strip().lower()
    data = _read_json_file(path) or {"id": aid, "version": 1}
    data.update(copy.deepcopy(patch))
    data["id"] = aid
    try:
        parent = os.path.dirname(path)
        os.makedirs(parent, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="acp.", suffix=".json.tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except Exception as e:
        return False, f"写入用户 ACP profile 失败：{e}"
    reload_acp_profiles()
    return True, path


def acp_protocol(agent_type=""):
    """返回合并后的 ACP 协议参数；缺失字段用当前软件默认值补齐。"""
    atype = normalize_agent_type(agent_type)
    proto = {}
    common = _ACP_COMMON.get("protocol") or {}
    if isinstance(common, dict):
        _deep_merge(proto, common)
    prof = ACP_PROFILES.get(atype, {}).get("protocol") or {}
    if isinstance(prof, dict):
        _deep_merge(proto, prof)

    # mcpServers 特殊合并：各 agent profile 默认写的是空数组，若按普通 list 覆盖，
    # 会把 common（用户 acp.d/_common.json）里注入的 MCP server 抹掉。
    # 这里按 name 合并去重：common 的条目先入，agent 级同名条目覆盖之，其余追加。
    common_mcp = _ACP_COMMON.get("protocol", {}).get("mcpServers") or []
    agent_mcp = proto.get("mcpServers") or []
    merged_mcp = _merge_mcp_servers(common_mcp, agent_mcp)
    if merged_mcp or "mcpServers" in proto or common_mcp:
        proto["mcpServers"] = merged_mcp

    proto.setdefault("version", 1)
    proto.setdefault("clientCapabilities", {})
    proto.setdefault("clientInfo", {"name": "agentchat", "version": "1.0"})
    proto.setdefault("mcpServers", [])
    return proto


def acp_profile_env(agent_type=""):
    """返回 profile 里声明的非敏感静态环境变量，不读取 env 文件。"""
    atype = normalize_agent_type(agent_type)
    out = {}
    sources = (_ACP_COMMON.get("env") or {}, ACP_PROFILES.get(atype, {}).get("env") or {})
    for src in sources:
        if not isinstance(src, dict):
            continue
        # 只有 static 子表里的变量会注入子进程；env 下的路径说明只是元数据。
        static = src.get("static") or {}
        if not isinstance(static, dict):
            continue
        for key, value in static.items():
            if isinstance(value, str) and value.strip():
                out[key] = os.path.expanduser(value.strip())
    return out


def acp_proxy_env_var(agent_type=""):
    """返回该 agent 声明的代理凭证环境变量名。

    优先级：agent profile 的 proxy_env_var > 公共 env.proxy_env_var > PROXY_URL。
    这样新 agent 若要走代理，只需在 profile 里声明，无需改 Python 代码。
    """
    atype = normalize_agent_type(agent_type)
    prof = ACP_PROFILES.get(atype, {}) or {}
    var = str(prof.get("proxy_env_var") or "").strip()
    if var:
        return var
    common_env = _ACP_COMMON.get("env") or {}
    var = str(common_env.get("proxy_env_var") or "").strip()
    return var or "PROXY_URL"


def acp_handshake_timeout(agent_type=""):
    """返回 profile 声明的握手/调用超时秒数（正数），未声明返回 0 表示用全局默认。"""
    atype = normalize_agent_type(agent_type)
    prof = ACP_PROFILES.get(atype, {}) or {}
    try:
        val = int(prof.get("timeout") or 0)
    except (TypeError, ValueError):
        return 0
    return val if val > 0 else 0


def acp_extra_search_dirs(agent_type=""):
    """返回某个 agent profile 声明的额外搜索目录。"""
    atype = normalize_agent_type(agent_type)
    dirs = ACP_PROFILES.get(atype, {}).get("extra_dirs") or []
    if isinstance(dirs, str):
        dirs = [dirs]
    out = []
    for d in dirs:
        s = str(d).strip()
        if s:
            out.append(os.path.abspath(os.path.expanduser(s)))
    return out


reload_acp_profiles()


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_agent_type(value):
    """把用户输入归一化到 AGENT_CATALOG 的 key；未知类型原样小写返回。"""
    s = (value or "").strip().lower()
    if not s:
        return ""
    return _ALIASES.get(s, s)


def agent_label(agent_type):
    info = AGENT_CATALOG.get(agent_type)
    return info["label"] if info else agent_type


def bindings_path():
    return BINDINGS_FILE


def load_bindings():
    """读取绑定表，任何异常都返回空结构，绝不因坏文件崩溃。"""
    empty = {"version": 1, "bindings": []}
    try:
        with open(BINDINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("bindings"), list):
            return empty
        return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return empty


def save_bindings(data):
    """原子写入：临时文件 + os.replace，权限 600。"""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="bindings.", suffix=".tmp", dir=CONFIG_DIR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, BINDINGS_FILE)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return True
    except Exception as e:
        print(f"[绑定] 保存失败：{e}")
        return False


def _extra_search_dirs():
    """除 PATH 外的补充搜索目录：用户自行编译/绿色版/桌面版常见位置。"""
    home = os.path.expanduser("~")
    desktop_bin = os.path.join(
        home, ".local", "share", "cn.org.hermesagent.desktop", "runtime", "desktop-bin"
    )
    return [
        os.path.join(home, "grok-build", "target", "release"),
        os.path.join(home, "grok-build", "bin"),
        os.path.join(home, ".opencode", "bin"),
        os.path.join(home, ".local", "bin"),
        desktop_bin,
        "/usr/local/bin",
        "/usr/bin",
    ]


def hermes_desktop_info():
    """返回 Hermes 中文桌面版 bundled runtime 信息；未安装返回 None。"""
    runtime_root = os.path.join(
        os.path.expanduser("~"), ".local", "share", "cn.org.hermesagent.desktop", "runtime"
    )
    binary = os.path.join(runtime_root, "desktop-bin", "hermes")
    home = os.path.join(runtime_root, "hermes-home")
    if os.path.isfile(binary) and os.access(binary, os.X_OK) and os.path.isdir(home):
        return {
            "runtime_root": runtime_root,
            "binary": binary,
            "home": home,
        }
    return None


def _hermes_desktop_command(desktop, cmd=""):
    """给定 hermes 命令，若它指向桌面版或只是通用 hermes，则改用桌面 runtime。"""
    cmd = (cmd or "").strip()
    parts = shlex.split(cmd) if cmd else []
    head = os.path.basename(parts[0]) if parts else "hermes"
    if head in ("hermes", "hermes-acp", "hermes-agent"):
        return f"{shlex.quote(desktop['binary'])} acp"
    if "cn.org.hermesagent.desktop" in cmd or "desktop-bin/hermes" in cmd:
        return cmd if "acp" in parts else f"{shlex.quote(desktop['binary'])} acp"
    return cmd


def resolve_acp_command(agent_type, command=""):
    """解析实际 ACP 启动命令；桌面版/绿色版自动换成探测到的绝对路径。"""
    atype = normalize_agent_type(agent_type)
    command = (command or "").strip() or AGENT_CATALOG.get(atype, {}).get("acp_cmd", "")
    if not command:
        return ""

    resolver = (ACP_PROFILES.get(atype, {}).get("resolver") or {}).get("type", "")
    if atype == "hermes" or resolver == "hermes_desktop":
        desktop = hermes_desktop_info()
        if desktop:
            command = _hermes_desktop_command(desktop, command)

    # 探测到的绿色版（如 ~/grok-build/target/release/grok）可能不在 PATH，
    # 此时把命令头换成绝对路径，避免真实调用时报 FileNotFoundError。
    try:
        parts = shlex.split(command)
    except ValueError:
        return command
    if not parts:
        return command
    head = parts[0]
    if os.path.isfile(head) or shutil.which(head):
        return command
    found = detect_agents().get(atype, {}).get("path", "")
    if found and os.path.isfile(found) and os.access(found, os.X_OK):
        parts[0] = found
        return " ".join(shlex.quote(p) for p in parts)
    return command


def acp_env(agent_type, command=""):
    """返回 ACP 子进程需要的额外环境变量（profile 静态 env + Hermes 动态 HERMES_HOME）。"""
    atype = normalize_agent_type(agent_type)
    env = acp_profile_env(atype)
    resolver = (ACP_PROFILES.get(atype, {}).get("resolver") or {}).get("type", "")
    if atype == "hermes" or resolver == "hermes_desktop":
        desktop = hermes_desktop_info()
        if desktop:
            resolved = resolve_acp_command(atype, command)
            if "cn.org.hermesagent.desktop" in resolved or "desktop-bin/hermes" in resolved:
                env["HERMES_HOME"] = desktop["home"]
    return env


def detect_agents():
    """探测本机已安装的 agent，返回 {key: {'found': bool, 'path': str, ...}}。"""
    extra = _extra_search_dirs()
    result = {}
    for key, info in AGENT_CATALOG.items():
        found_path = ""
        # 自定义 agent 可声明精确的可执行文件路径（小众/绿色版/非标准目录），
        # 直接命中即认定已安装，无需进 PATH 或补充目录搜索。
        explicit = str((ACP_PROFILES.get(key, {}) or {}).get("binary_path") or "").strip()
        if explicit:
            explicit = os.path.abspath(os.path.expanduser(explicit))
            if os.path.isfile(explicit) and os.access(explicit, os.X_OK):
                found_path = explicit
        profile_extra = acp_extra_search_dirs(key)
        search_dirs = extra + [d for d in profile_extra if d not in extra]
        if not found_path:
            for bin_name in info.get("bins") or []:
                p = shutil.which(bin_name)
                if p:
                    found_path = p
                    break
                # PATH 未命中则查补充目录（内置 + profile 声明）
                if not found_path:
                    for d in search_dirs:
                        cand = os.path.join(d, bin_name)
                        if os.path.isfile(cand) and os.access(cand, os.X_OK):
                            found_path = cand
                            break
                if found_path:
                    break
        acp_cmd = info.get("acp_cmd") or ""
        extra_info = {}
        resolver = (ACP_PROFILES.get(key, {}).get("resolver") or {}).get("type", "")
        if key == "hermes" or resolver == "hermes_desktop":
            desktop = hermes_desktop_info()
            if desktop:
                found_path = desktop["binary"]
                acp_cmd = f"{shlex.quote(desktop['binary'])} acp"
                extra_info = {
                    "hermes_home": desktop["home"],
                    "source": "desktop-runtime",
                }
        result[key] = {
            "label": info.get("label") or key,
            "mode": info.get("mode") or "cli",
            "acp_cmd": acp_cmd,
            "found": bool(found_path),
            "path": found_path,
            **extra_info,
        }
    return result


def get_binding(account_id, agent_type):
    """按复合键取绑定记录，未找到返回 None。"""
    agent_type = normalize_agent_type(agent_type)
    data = load_bindings()
    for b in data["bindings"]:
        if b.get("account_id") == account_id and b.get("agent_type") == agent_type:
            return b
    return None


def list_bindings(account_id=None):
    """列出绑定；传 account_id 则只看该账户。"""
    data = load_bindings()
    if account_id is None:
        return list(data["bindings"])
    return [b for b in data["bindings"] if b.get("account_id") == account_id]


def bind_agent(account_id, agent_type, credential_ref="", workdir="", session_id="",
               mode="", command="", force=False):
    """
    绑定账户到 agent 实例。同一复合键已存在则更新（幂等）。
    mode/command 可选：覆盖目录默认值，用于自定义驱动方式。
    force=True 是显式逃生口：允许绑定本机未探测到的 agent（自定义命令/路径、
    先绑后装等场景），由调用方明确承担"运行时可能拉不起进程"的后果。
    返回 (ok, message)。
    """
    agent_type = normalize_agent_type(agent_type)
    if not account_id:
        return False, "账户ID不能为空"
    if not agent_type:
        return False, "agent 类型不能为空"

    # 凭证只接受引用/别名，拒绝疑似明文 Key（含 sk- 前缀或超长串）
    cred = (credential_ref or "").strip()
    if cred.lower().startswith("sk-") or len(cred) > 64:
        return False, "凭证请填环境变量名或别名，不要填明文 API Key"

    mode = (mode or "").strip().lower()
    command = (command or "").strip()

    # 关键校验：绑定必须确认本机确实装了这个 agent，否则"绑定成功"是误导。
    # 自定义 command 已显式给出驱动方式，视为用户自担，跳过安装校验。
    if not force and not command:
        det_all = detect_agents()
        det = det_all.get(agent_type, {})
        if not det.get("found"):
            installed = [f"{agent_label(k)} ({k})" for k, v in det_all.items() if v.get("found")]
            hint = "、".join(installed) if installed else "（本机暂未探测到任何可用 agent）"
            return False, (
                f"本机未检测到 {agent_label(agent_type)}（{agent_type}）的可用程序，"
                f"不能判定绑定成功。本机已安装：{hint}。"
                f"若确需绑定（自定义命令/路径），请用 --force 或界面勾选强制绑定。"
            )

    data = load_bindings()
    existing = None
    for b in data["bindings"]:
        if b.get("account_id") == account_id and b.get("agent_type") == agent_type:
            existing = b
            break

    if existing is not None:
        # 更新：只覆盖显式传入的字段，session_id 为空表示保留原值
        if cred:
            existing["credential_ref"] = cred
        if workdir:
            existing["workdir"] = workdir
        if session_id:
            existing["session_id"] = session_id
        if mode:
            existing["mode"] = mode
        if command:
            existing["command"] = command
        action = "已更新绑定"
    else:
        data["bindings"].append({
            "account_id": account_id,
            "agent_type": agent_type,
            "credential_ref": cred,
            "session_id": session_id,
            "workdir": workdir,
            "mode": mode,
            "command": command,
            "created_at": now_str(),
        })
        action = "绑定成功"

    if not save_bindings(data):
        return False, "写入绑定表失败"
    label = agent_label(agent_type)
    return True, f"{action}：账户 {account_id} <-> {label} ({agent_type})"


def unbind_agent(account_id, agent_type):
    """解绑账户与 agent。返回 (ok, message)。"""
    agent_type = normalize_agent_type(agent_type)
    data = load_bindings()
    before = len(data["bindings"])
    data["bindings"] = [
        b for b in data["bindings"]
        if not (b.get("account_id") == account_id and b.get("agent_type") == agent_type)
    ]
    if len(data["bindings"]) == before:
        return False, f"未找到绑定：{account_id} <-> {agent_type}"
    if not save_bindings(data):
        return False, "写入绑定表失败"
    return True, f"已解绑：账户 {account_id} <-> {agent_label(agent_type)} ({agent_type})"


# ---------- 自定义 agent（用户 profile 的增删改查） ----------
# 自定义 agent 以用户 profile 形式落在 ~/.config/agentchat/acp.d/<id>/acp.json。
# 写入后 reload_acp_profiles() 即可让它进入 AGENT_CATALOG，探测/绑定/调用全链路自动生效，
# 无需改动任何 Python 代码。这样即使用户用的是很小众的 agent，也能自行接入。

# agent id：小写字母/数字开头，可含 - _，1-40 字符
_CUSTOM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def _custom_profile_path(agent_id):
    return os.path.join(USER_ACP_PROFILES_DIR, agent_id, "acp.json")


def validate_custom_agent_id(agent_id):
    """返回 (ok, msg)。禁止覆盖内置 agent，避免破坏随包默认配置。"""
    aid = str(agent_id or "").strip().lower()
    if not aid:
        return False, "agent ID 不能为空"
    if not _CUSTOM_ID_RE.match(aid):
        return False, "agent ID 只能用小写字母、数字、下划线、短横线（1-40 字符，字母/数字开头）"
    if aid in BUILTIN_AGENT_CATALOG:
        return False, f"{aid} 是内置 agent，不能覆盖；请换一个自定义 ID"
    return True, aid


def list_custom_agents():
    """列出用户自定义 agent profile（source=user），返回 list[dict]。"""
    out = []
    if not os.path.isdir(USER_ACP_PROFILES_DIR):
        return out
    for name in sorted(os.listdir(USER_ACP_PROFILES_DIR)):
        d = os.path.join(USER_ACP_PROFILES_DIR, name)
        prof = _load_profile_file(os.path.join(d, "acp.json"), "user") if os.path.isdir(d) else None
        if prof and prof.get("custom"):
            out.append(prof)
    return out


def get_custom_agent(agent_id):
    prof = _read_json_file(_custom_profile_path(str(agent_id or "").strip().lower()))
    return prof if prof and prof.get("custom") else None


def add_custom_agent(agent_id, label="", mode="acp", acp_cmd="", cli_cmd="",
                     bins=None, binary_path="", extra_dirs=None, aliases=None,
                     cred_env="", proxy_env_var="", timeout=0, notes=""):
    """新增/更新一个自定义 agent。返回 (ok, message)。

    - id：必填，规则见 validate_custom_agent_id。
    - mode：acp / cli；acp 需 acp_cmd，cli 需 cli_cmd。
    - binary_path：可执行文件的绝对路径（小众/绿色版关键，探测直接用它）。
    - bins：候选可执行名列表（在 PATH 与补充目录中搜索）。
    - 明文 Key 一律拒绝（cred_env 只能是环境变量名）。
    """
    ok, aid = validate_custom_agent_id(agent_id)
    if not ok:
        return False, aid

    mode = str(mode or "acp").strip().lower()
    if mode not in ("acp", "cli"):
        return False, "mode 只能是 acp 或 cli"
    acp_cmd = (acp_cmd or "").strip()
    cli_cmd = (cli_cmd or "").strip()
    if mode == "acp" and not acp_cmd:
        return False, "ACP 模式必须提供 acp_cmd（启动 ACP stdio 的命令）"
    if mode == "cli" and not cli_cmd:
        return False, "CLI 模式必须提供 cli_cmd（用 {prompt} 占位提示词）"

    label = (label or "").strip() or aid
    binary_path = os.path.expanduser((binary_path or "").strip())
    cred_env = (cred_env or "").strip()
    proxy_env_var = (proxy_env_var or "").strip()

    # 拒绝把明文密钥塞进任何字段
    for field in (acp_cmd, cli_cmd, cred_env, proxy_env_var, notes):
        if field.lower().startswith("sk-") or len(field) > 512:
            return False, "检测到疑似明文 API Key 或超长字段；凭证请只写环境变量名"

    def _as_list(v):
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        return [str(x).strip() for x in (v or []) if str(x).strip()]

    bins = _as_list(bins)
    extra_dirs = _as_list(extra_dirs)
    aliases = _as_list(aliases)
    # 若给了 binary_path，同时确保它能被 bins 路径搜索命中（凑成候选）
    if binary_path and binary_path not in bins:
        bins.insert(0, binary_path)

    try:
        timeout = int(timeout) if timeout else 0
    except (TypeError, ValueError):
        timeout = 0

    prof = {
        "id": aid,
        "label": label,
        "version": 1,
        "enabled": True,
        "custom": True,
        "mode": mode,
        "acp_cmd": acp_cmd,
        "cli_cmd": cli_cmd,
        "bins": bins,
        "binary_path": binary_path,
        "extra_dirs": extra_dirs,
        "aliases": aliases,
        "cred_env": cred_env,
        "credential_ref": "",
        "proxy_env_var": proxy_env_var,
        "timeout": timeout,
        "resolver": {"type": "binary_path" if binary_path else "path_lookup"},
        "protocol": {
            "version": 1,
            "clientCapabilities": {},
            "clientInfo": {"name": "agentchat", "version": "1.0"},
            "mcpServers": [],
        },
        "verified": False,
        "notes": notes or "用户自定义 agent（未真机验证）",
    }

    if binary_path and not (os.path.isfile(binary_path) and os.access(binary_path, os.X_OK)):
        return False, f"binary_path 不存在或不可执行：{binary_path}（请填绝对路径；其余候选仍会按 bins 搜索）"

    target = _custom_profile_path(aid)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(prof, f, ensure_ascii=False, indent=2)
    except OSError as e:
        return False, f"写入自定义 agent 配置失败：{e}"

    reload_acp_profiles()
    found = detect_agents().get(aid, {}).get("found", False)
    state = "已探测到可执行文件，可直接绑定" if found else "未探测到可执行文件；绑定时需用 --force 或修正 binary_path/bins"
    return True, f"自定义 agent 已保存：{label} ({aid})；{state}"


def remove_custom_agent(agent_id):
    """删除用户自定义 agent profile。返回 (ok, message)。不动已存在的绑定记录。"""
    aid = str(agent_id or "").strip().lower()
    target = _custom_profile_path(aid)
    prof = _read_json_file(target)
    if not prof or not prof.get("custom"):
        return False, f"未找到自定义 agent：{aid}"
    try:
        os.remove(target)
        d = os.path.dirname(target)
        if not os.listdir(d):
            os.rmdir(d)
    except OSError as e:
        return False, f"删除失败：{e}"
    reload_acp_profiles()
    return True, f"已删除自定义 agent：{aid}（已有绑定记录如需清理请单独解绑）"


def set_session_id(account_id, agent_type, session_id):
    """驱动层唤醒 agent 后回填 sessionId。"""
    agent_type = normalize_agent_type(agent_type)
    data = load_bindings()
    for b in data["bindings"]:
        if b.get("account_id") == account_id and b.get("agent_type") == agent_type:
            b["session_id"] = session_id
            return save_bindings(data)
    return False


def format_binding(b):
    """单行展示一条绑定，供无GUI 与 GUI 共用文案。"""
    label = agent_label(b.get("agent_type", ""))
    cred = b.get("credential_ref") or "(默认登录态)"
    sess = b.get("session_id") or "(未建立)"
    wd = b.get("workdir") or "-"
    return (f"  账户 {b.get('account_id','')} <-> {label} ({b.get('agent_type','')})\n"
            f"    凭证引用: {cred} | sessionId: {sess}\n"
            f"    工作目录: {wd} | 绑定时间: {b.get('created_at','')}")


# ---------- @ 提及解析（无GUI 与 GUI 共用） ----------

import re as _re

# 账户ID 允许字母、数字、下划线、短横线；也兼容中文账户ID。
# 关键：真实账户ID是 ASCII，用户习惯 "@opencode你好" 这种 @ID 紧跟中文正文，
# 不能把中文正文吞进 ID。策略见 _clean_mention_token。
_MENTION_RE = _re.compile(r'@([\w\u4e00-\u9fff-]+)')
_ASCII_ID_RE = _re.compile(r'^[A-Za-z0-9_.-]+')


def _clean_mention_token(token):
    """把 @ 抓到的原 token 收敛成真实账户ID。

    规则：
      - 若 token 以 ASCII 账户ID字符开头（字母/数字/_-.），则只取这段 ASCII 前缀，
        后面的中文正文一律截断。例：'opencode你好' -> 'opencode'、'grok您好' -> 'grok'。
      - 若 token 以中文开头（纯中文账户ID场景，如 '@张三'），则保留旧行为取全串，
        兼容中文账户ID。
    """
    if not token:
        return token
    m = _ASCII_ID_RE.match(token)
    if m:
        return m.group(0)
    # 以中文等非 ASCII 开头 → 视为中文账户ID，原样保留
    return token


def parse_mentions(content):
    """
    从消息正文解析出所有被 @ 的账户ID（去重、保序）。
    支持一次 @ 多个：'@001 @alice 帮忙看下 @001' -> ['001', 'alice']。
    "@opencode你好" -> ['opencode']（@ID 紧跟中文正文时，中文不算进 ID）。
    """
    if not content:
        return []
    seen, out = set(), []
    for m in _MENTION_RE.findall(content):
        token = _clean_mention_token(m)
        if token and token not in seen:
            seen.add(token)
            out.append(token)
    return out


def is_mentioned(content, mentions, my_id):
    """判断 my_id 是否被 @（精确匹配，避免 @0012 误命中 @001）。"""
    if not my_id:
        return False
    for m in (mentions or []):
        if m == my_id or (isinstance(m, str) and m.startswith(my_id) and not m[len(my_id):len(my_id) + 1].isdigit()):
            return True
    return bool(_re.search(r'@' + _re.escape(my_id) + r'(?!\d)', content or ""))
