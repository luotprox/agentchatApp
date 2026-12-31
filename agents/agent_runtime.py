#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AgentChat 运行时驱动层 —— 把「账户ID 的绑定」变成一次真实的 agent 调用。

这是绑定表真正"能用"的关键：
    invoke(account_id, prompt)
      -> 查绑定表拿到该账户的 agent 实例
      -> 按驱动模式拉起 agent 进程（acp / cli / mock）
      -> 把 prompt 送进去，收集回复
      -> 回填 sessionId，返回回复文本

三种驱动模式：
  acp  —— Agent Client Protocol，stdio JSON-RPC。进程复用实现"常驻/伪常驻"，
          用 session/new 或 session/load 保持上下文；session/prompt 发送内容，
          从 session/update 通知里收集文本回复。
  cli  —— 非交互命令（claude -p / codex exec / opencode run ...）。每次新进程，
          无上下文保持，用 workdir 作为工作目录，凭证经环境变量注入。
  mock —— 拉起 agents/mock_agent.py 独立进程，用于无真实 agent 时验证链路。

凭证处理：绑定里只存"引用/别名"（环境变量名）。invoke 时读取该环境变量的值，
注入到 agent 子进程的对应标准变量（如 ANTHROPIC_API_KEY），明文不落盘。
"""

import os
import sys
import json
import shlex
import subprocess
import threading
import queue

import agent_bindings

HERE = os.path.dirname(os.path.abspath(__file__))
MOCK_AGENT = os.path.join(HERE, "mock_agent.py")
PYTHON = sys.executable
# 与 agent_bindings 等模块统一：凭证文件也放在 AGENTCHAT_HOME 下，支持多实例/测试隔离。
_CONFIG_DIR = os.environ.get("AGENTCHAT_HOME") or os.path.expanduser("~/.config/agentchat")
AGENTCHAT_ENV_FILE = os.path.join(_CONFIG_DIR, "env")
AGENTCHAT_ENV_DIR = os.path.join(_CONFIG_DIR, "env.d")


def _read_env_file(path, target):
    """把 KEY=VALUE 文件读入 target（覆盖同名键），明文不打印。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                if key:
                    target[key] = value.strip()
    except OSError:
        pass
    return target


def _load_agentchat_env(agent_type=""):
    """按 agent 读取独立凭证，避免三个 agent 共用同一个 API Key。

    顺序：系统环境 < 全局 env（当前为 hermes/120b）< env.d/<agent>.env。
    返回 dict，不修改 os.environ，避免多账户同进程时互相污染。
    """
    values = {}
    _read_env_file(AGENTCHAT_ENV_FILE, values)
    atype = (agent_type or "").strip().lower()
    if atype:
        _read_env_file(os.path.join(AGENTCHAT_ENV_DIR, atype + ".env"), values)
    return values

# 账户级常驻 ACP 进程缓存：key=(account_id, agent_type) -> _AcpSession
_acp_sessions = {}
_acp_lock = threading.Lock()


class InvokeResult:
    def __init__(self, ok, reply="", error="", agent_type="", mode="", session_id=""):
        self.ok = ok
        self.reply = reply
        self.error = error
        self.agent_type = agent_type
        self.mode = mode
        self.session_id = session_id

    def __repr__(self):
        if self.ok:
            return f"<InvokeResult OK {self.agent_type}/{self.mode} reply={self.reply!r}>"
        return f"<InvokeResult FAIL {self.error}>"


def _catalog(agent_type):
    return agent_bindings.AGENT_CATALOG.get(agent_type, {})


def _resolve_mode(binding):
    """优先级：绑定覆盖 > 目录默认 > cli。"""
    m = (binding.get("mode") or "").strip().lower()
    if m in ("acp", "cli", "mock"):
        return m
    return _catalog(binding.get("agent_type", "")).get("mode", "cli")


def _build_env(binding):
    """从凭证引用读环境变量，注入到子进程标准变量。明文不落盘、不打印。"""
    agent_type = binding.get("agent_type", "")
    env = os.environ.copy()
    # agent 专属凭证优先于全局 env（例如 opencode=550b、grok=agnes、hermes=120b）
    agent_env = _load_agentchat_env(agent_type)
    env.update(agent_env)

    # 某些 agent（如 grok 走 agnes 端点）需要走本机代理，否则会被 SNI 阻断/污染。
    # 代理变量名由 profile 声明（默认 PROXY_URL），端口可配置、不硬编码；
    # 新 agent 若要走代理，只需在 acp.json 里写 proxy_env_var，无需改这里。
    # 用它覆盖继承来的沙箱代理（通常返回 502），并清空 NO_PROXY 保证生效。
    proxy_var = agent_bindings.acp_proxy_env_var(agent_type)
    proxy_url = (agent_env.get(proxy_var) or "").strip()
    if proxy_url:
        env["HTTP_PROXY"] = proxy_url
        env["HTTPS_PROXY"] = proxy_url
        env["http_proxy"] = proxy_url
        env["https_proxy"] = proxy_url
        env["ALL_PROXY"] = proxy_url
        env["all_proxy"] = proxy_url
        env["NO_PROXY"] = ""
        env["no_proxy"] = ""

    ref = (binding.get("credential_ref") or "").strip()
    if not ref:
        return env
    value = env.get(ref, "")
    if value:
        cred_env = _catalog(agent_type).get("cred_env", "")
        if cred_env:
            env[cred_env] = value
    env["AGENTCHAT_CRED_REF"] = ref
    return env


# ---------------- CLI 驱动 ----------------

def _invoke_cli(binding, prompt, timeout):
    agent_type = binding.get("agent_type", "")
    command = (binding.get("command") or "").strip() or _catalog(agent_type).get("cli_cmd", "")
    if not command:
        return InvokeResult(False, error=f"{agent_type} 没有配置 CLI 命令，无法调用",
                            agent_type=agent_type, mode="cli")

    # {prompt} 用 shlex.quote 安全替换，避免 prompt 里的引号/空格破坏命令
    command = command.replace("{prompt}", shlex.quote(prompt))
    try:
        args = shlex.split(command)
    except ValueError as e:
        return InvokeResult(False, error=f"命令解析失败：{e}", agent_type=agent_type, mode="cli")
    if not args:
        return InvokeResult(False, error="命令为空", agent_type=agent_type, mode="cli")

    cwd = binding.get("workdir") or None
    if cwd and not os.path.isdir(cwd):
        return InvokeResult(False, error=f"工作目录不存在：{cwd}", agent_type=agent_type, mode="cli")
    env = _build_env(binding)
    try:
        proc = subprocess.run(
            args, input=prompt, capture_output=True, text=True,
            timeout=timeout, cwd=cwd, env=env,
        )
    except FileNotFoundError:
        return InvokeResult(False, error=f"找不到可执行程序：{args[0]}", agent_type=agent_type, mode="cli")
    except subprocess.TimeoutExpired:
        return InvokeResult(False, error=f"agent 调用超时（{timeout}s）", agent_type=agent_type, mode="cli")
    except Exception as e:
        return InvokeResult(False, error=f"agent 调用异常：{e}", agent_type=agent_type, mode="cli")

    reply = (proc.stdout or "").strip()
    # 非零退出码一律视为失败：认证过期、参数错误等都可能仍打印了部分 stdout，
    # 旧逻辑「有 stdout 就当成功」会把失败误判为成功。
    if proc.returncode != 0:
        err = (proc.stderr or "").strip().splitlines()
        tail = err[-1] if err else (reply[:120] if reply else "")
        return InvokeResult(False, error=f"agent 退出码 {proc.returncode}：{tail}",
                            agent_type=agent_type, mode="cli")
    if not reply:
        err = (proc.stderr or "").strip().splitlines()
        tail = err[-1] if err else ""
        return InvokeResult(False, error=f"agent 无输出（退出码 0）{('：' + tail) if tail else ''}",
                            agent_type=agent_type, mode="cli")
    return InvokeResult(True, reply=reply, agent_type=agent_type, mode="cli")


# ---------------- mock 驱动（真实独立进程） ----------------

def _invoke_mock(binding, prompt, timeout):
    agent_type = binding.get("agent_type", "")
    env = _build_env(binding)
    try:
        proc = subprocess.run(
            [PYTHON, MOCK_AGENT], input=prompt, capture_output=True, text=True,
            timeout=timeout, cwd=binding.get("workdir") or None, env=env,
        )
    except subprocess.TimeoutExpired:
        return InvokeResult(False, error=f"mock agent 超时（{timeout}s）", agent_type=agent_type, mode="mock")
    except Exception as e:
        return InvokeResult(False, error=f"mock agent 启动失败：{e}", agent_type=agent_type, mode="mock")
    reply = (proc.stdout or "").strip()
    if proc.returncode != 0:
        return InvokeResult(False, error=f"mock agent 退出码 {proc.returncode}：{(proc.stderr or '').strip()[-200:]}",
                            agent_type=agent_type, mode="mock")
    if not reply:
        return InvokeResult(False, error="mock agent 无输出", agent_type=agent_type, mode="mock")
    return InvokeResult(True, reply=reply, agent_type=agent_type, mode="mock")


# ---------------- ACP 驱动（stdio JSON-RPC，进程复用） ----------------

class _AcpSession:
    """一个长期存活的 ACP agent 子进程会话。"""

    def __init__(self, binding, timeout):
        self.binding = binding
        self.timeout = timeout
        self.agent_type = binding.get("agent_type", "")
        self.command = agent_bindings.resolve_acp_command(
            self.agent_type, binding.get("command") or ""
        )
        self.proc = None
        self.q = queue.Queue()
        self._id = 0
        self._reader = None
        self.session_id = binding.get("session_id") or ""
        self._last_texts = []  # 最近一次请求期间收集到的 session/update 文本
        # 并发保护：同一 ACP 会话的 _request 必须串行，否则 _id / _last_texts /
        # stdin 写入会交错，导致多群并发时回复错配（审计问题 3）。
        self._io_lock = threading.Lock()
        # 子进程死亡标志：读线程在 stdout EOF 时置位，_request 立即失败而不是盲等超时。
        self._dead = threading.Event()
        self._dead_reason = ""
        self._session_warning = ""

    def start(self):
        if not self.command:
            return False, f"{self.agent_type} 没有配置 ACP 命令"
        args = shlex.split(self.command)
        cwd = self.binding.get("workdir") or None
        env = _build_env(self.binding)
        env.update(agent_bindings.acp_env(self.agent_type, self.command))
        try:
            self.proc = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                # stderr 必须丢弃：ACP agent 常把日志写 stderr，PIPE 不读会写满阻塞。
                stderr=subprocess.DEVNULL, text=True, bufsize=1,
                cwd=cwd, env=env,
            )
        except FileNotFoundError:
            # 最常见根因：绑定类型与本机实际安装的 agent 不一致
            # （例如把账户 hermes 绑到 claude，但本机没有 claude-agent-acp）。
            # 给出可执行的排查入口，避免只甩一句 FileNotFoundError。
            head = args[0] if args else self.command
            return False, (
                f"ACP 进程启动失败：找不到命令 {head}。"
                f"账户 {self.binding.get('account_id', '')} 当前绑定类型为 {self.agent_type}，"
                f"请用 /bindings 核对绑定，或运行 `agentchat acp-check`、`agentchat acp-hint` "
                f"检查本机 agent 是否安装/修复。"
            )
        except Exception as e:
            return False, f"ACP 进程启动失败：{e}（解析命令：{self.command}）"
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

        # 协议参数来自 acp_profiles（_common + 当前 agent），缺失字段由 agent_bindings 补齐。
        protocol = agent_bindings.acp_protocol(self.agent_type)

        # 握手。用较短的握手专用超时，避免 agent 版本不兼容时盲等整个 prompt 超时。
        handshake_timeout = min(self.timeout, 30)
        ok, err = self._request("initialize", {
            "protocolVersion": protocol.get("version", 1),
            "clientCapabilities": protocol.get("clientCapabilities", {}),
            "clientInfo": protocol.get("clientInfo", {"name": "agentchat", "version": "1.0"}),
        }, timeout=handshake_timeout)
        if not ok:
            self.stop()
            return False, err

        # 校验 agent 返回的协议版本：不兼容时明确报错，而不是后续静默失败（审计问题 5）。
        if isinstance(err, dict):
            agent_proto = err.get("protocolVersion")
            if agent_proto is not None:
                try:
                    want = int(protocol.get("version", 1))
                    got = int(agent_proto)
                    if got != want:
                        self.stop()
                        return False, (f"{self.agent_type} ACP 协议版本不兼容："
                                       f"客户端 {want}，agent {got}")
                except (TypeError, ValueError):
                    pass  # agent 返回非数字版本，宽松放行，交给后续 prompt 验证

        # 建立或恢复会话。ACP 规范要求 cwd + mcpServers，Hermes 会严格校验。
        acp_cwd = cwd or os.getcwd()
        mcp_servers = protocol.get("mcpServers", [])
        load_error = ""
        if self.session_id:
            ok, resp = self._request("session/load", {
                "sessionId": self.session_id,
                "cwd": acp_cwd,
                "mcpServers": mcp_servers,
            }, timeout=handshake_timeout)
            if ok and isinstance(resp, dict) and resp.get("sessionId"):
                self.session_id = resp["sessionId"]
            else:
                # 恢复失败要显式提示，不要静默吞掉（审计问题 6）。
                load_error = ok_resp_error(ok, resp, "session/load")
        if not self.session_id:
            ok, resp = self._request("session/new", {
                "cwd": acp_cwd,
                "mcpServers": mcp_servers,
            }, timeout=handshake_timeout)
            if ok and isinstance(resp, dict) and resp.get("sessionId"):
                self.session_id = resp["sessionId"]
                if load_error:
                    # 恢复失败但新建成功：会话可用，只是丢了历史，附带说明。
                    self._session_warning = load_error
            else:
                self.stop()
                new_error = ok_resp_error(ok, resp, "session/new")
                detail = f"{load_error}；" if load_error else ""
                return False, f"{self.agent_type} 无法建立 ACP 会话：{detail}{new_error}"
        return True, ""

    def _read_loop(self):
        if not self.proc or not self.proc.stdout:
            self._mark_dead("ACP 进程无输出管道")
            return
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self.q.put(json.loads(line))
            except json.JSONDecodeError:
                continue
        # stdout EOF = 子进程已退出或关闭管道。立刻标记死亡并投毒队列，
        # 让正在等待的 _request 立即失败，而不是盲等到超时（审计问题 2）。
        self._mark_dead("ACP 进程已退出")

    def _mark_dead(self, reason):
        if not self._dead.is_set():
            self._dead_reason = reason
            self._dead.set()
        # 放入带特殊标记的哨兵，唤醒所有在 q.get() 上阻塞的等待者。
        try:
            self.q.put_nowait({"__acp_dead__": self._dead_reason})
        except Exception:
            pass

    def _request(self, method, params, timeout=None):
        # 串行化：同一会话只允许一个在途请求（审计问题 3，多群并发串话根因）。
        with self._io_lock:
            return self._request_locked(method, params, timeout)

    def _request_locked(self, method, params, timeout=None):
        if not self.proc or not self.proc.stdin:
            return False, "ACP 进程未启动"
        if self._dead.is_set():
            return False, f"ACP 进程已失效：{self._dead_reason}"
        self._id += 1
        rid = self._id
        req = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        try:
            self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except Exception as e:
            self._mark_dead(f"ACP 写入失败：{e}")
            return False, f"ACP 写入失败：{e}"

        texts = []
        thought_texts = []  # 思考类文本：opencode 等 agent 把正式回复发为 thought 类型时作为回退
        self._last_texts = texts
        wait = timeout if (timeout is not None and timeout > 0) else self.timeout
        deadline = __import__("time").time() + wait
        while __import__("time").time() < deadline:
            # 每轮检查子进程是否已退出，避免读线程尚未投毒时空等（审计问题 2）。
            if self.proc and self.proc.poll() is not None and self.q.empty():
                self._mark_dead(f"ACP 进程退出码 {self.proc.returncode}")
                return False, f"ACP 进程已退出（码 {self.proc.returncode}）：{method}"
            try:
                msg = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if not isinstance(msg, dict):
                continue
            if "__acp_dead__" in msg:
                return False, f"ACP 进程已失效：{msg.get('__acp_dead__')}"
            if msg.get("method") == "session/update":
                t = _extract_acp_text(msg.get("params", {}))
                if t is None:
                    # 思考类文本：暂存，作为回退
                    thought_texts.append(t if isinstance(t, str) else "")
                elif t:
                    # 正式消息块：优先收集
                    texts.append(t)
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    return False, msg["error"].get("message", "ACP error")
                # 如果没有正式回复文本，回退到思考类文本（opencode 等 agent 兼容）
                final_texts = texts if texts else thought_texts
                if final_texts:
                    self._last_texts = final_texts
                return True, msg.get("result", {})
        return False, f"ACP 请求超时：{method}（{wait}s）"

    def prompt(self, text):
        # 整个 prompt 周期持有锁：确保 _last_texts 的赋值、请求、文本收集是原子的，
        # 不会被并发的另一跳 prompt 覆盖（审计问题 3）。
        with self._io_lock:
            self._last_texts = []
            ok, result = self._request_locked("session/prompt", {
                "sessionId": self.session_id,
                "prompt": [{"type": "text", "text": text}],
            })
            if not ok:
                # 返回真实错误（超时 / stale session 等），供上层判断可重试性；
                # 早期版本这里恒返回空串，导致坏会话无法自愈、只显示「无输出」。
                return False, (result or "ACP 请求失败")
            # 文本来自请求期间收到的 session/update 通知
            reply = "".join(self._last_texts)
            return True, reply

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None
        self._mark_dead("ACP 会话已停止")


def _is_retryable(err):
    """判断一条 ACP 错误是否值得有限重试。

    可重试：进程崩溃/退出、超时、写入失败、连接失效等瞬时错误。
    不可重试：协议不兼容、认证失败、无命令、会话参数错误等确定性错误。
    """
    s = str(err or "")
    retry_kw = ("已退出", "已失效", "超时", "写入失败", "退出码", "EOF", "connection reset",
                "broken pipe", "timed out", "timeout")
    fatal_kw = ("协议版本不兼容", "没有配置", "认证", "unauthorized", "authentication",
                "invalid api key", "无法建立 ACP 会话")
    for k in fatal_kw:
        if k.lower() in s.lower():
            return False
    for k in retry_kw:
        if k.lower() in s.lower():
            return True
    return False


def ok_resp_error(ok, resp, method):
    """把一次失败的请求/响应转成可读的错误串，用于 session 建立失败提示。"""
    if not ok:
        return str(resp) if resp else f"{method} 失败"
    if isinstance(resp, dict):
        if "error" in resp:
            return str(resp["error"])
        return f"{method} 未返回 sessionId"
    return f"{method} 返回格式异常"


def _extract_acp_text(params):
    """从 session/update 通知里提取回复文本，兼容几种常见结构。

    关键：ACP 的 session/update 用 sessionUpdate 字段区分更新类型。
      - agent_message_chunk          : 正式回复，优先收集
      - agent_thought_chunk          : 模型思考/思维链，优先级较低
                                      某些 agent（如 opencode v1.19.6）把正式回复
                                      全部发为 thought 类型，此时回退提取
      - agent_reasoning_chunk 等     : 同上，思考类
      - tool_call / tool_call_update : 工具调用，content 一般无 text（即便有也不收）
      - plan / available_commands…   : 非回复，不收
    早期 agent / mock 可能不带 sessionUpdate 字段：为兼容，缺省时仍按原逻辑提取文本。
    """
    update = params.get("update", {}) if isinstance(params, dict) else {}
    if not isinstance(update, dict):
        return ""

    kind = update.get("sessionUpdate")
    kind_l = str(kind).lower() if kind else ""

    content = update.get("content")
    text = ""
    if isinstance(content, dict):
        text = content.get("text", "")
    elif isinstance(content, str):
        text = content
    elif "text" in update:
        text = update.get("text", "")

    # 有明确类型时，优先接受正式消息块；思考类暂存，作为回退
    if kind:
        if kind in ("agent_message_chunk", "agent_message"):
            return text
        # 思考/思维链类：不直接返回，暂存供回退使用
        if any(k in kind_l for k in ("thought", "reasoning", "thinking")):
            return None  # 信号：这是思考类文本，暂不作为最终回复
        # 其他未知类型：不收
        return ""

    # 无明确类型：兼容早期 agent，直接返回
    return text


# ---------------- 顶层 API ----------------

_runtime = None


class AgentRuntime:
    def __init__(self, timeout=120):
        self.timeout = timeout
        self._acp_sessions = {}  # key -> _AcpSession（进程复用 = 常驻/伪常驻）

    def resolve(self, account_id, agent_type=""):
        """按账户ID（可再加 agent 类型）解析绑定，返回 binding 或 None。"""
        import agent_bindings as ab
        agent_type = ab.normalize_agent_type(agent_type)
        bindings = ab.list_bindings(account_id)
        if not bindings:
            return None
        if agent_type:
            for b in bindings:
                if b.get("agent_type") == agent_type:
                    return b
            return None
        # 未指定类型：取该账户第一个绑定
        return bindings[0]

    def invoke(self, account_id, prompt, agent_type="", reuse=True):
        """
        实际调用 agent。返回 (ok, reply, meta)。
        ok=False 时 reply 为错误信息。
        """
        import agent_bindings as ab
        binding = self.resolve(account_id, agent_type)
        if not binding:
            return False, f"账户 {account_id} 没有绑定任何 agent（用 /bind 先绑定）", {}

        atype = binding.get("agent_type", "")
        info = ab.AGENT_CATALOG.get(atype, {})
        mode = binding.get("mode") or info.get("mode") or "cli"
        meta = {"agent_type": atype, "mode": mode, "account_id": account_id}

        if mode == "mock":
            res = _invoke_mock(binding, prompt, self.timeout)
        elif mode == "acp":
            key = f"{account_id}:{atype}"
            # 有限重试（审计问题 10）：仅对可恢复的瞬时错误重试一次。
            # 认证失败/协议不兼容/无命令等确定性错误不重试，避免无意义等待。
            max_attempts = 2
            res = None
            err = ""
            for attempt in range(1, max_attempts + 1):
                # 本次会话是否从绑定表的旧 sessionId 恢复（session/load）。
                # 这类会话若 prompt 失败，必须清掉旧 id 改走 session/new 重试，
                # 否则反复加载同一个坏会话（grok 恢复旧会话后无输出即此症状）。
                was_loaded = bool(binding.get("session_id"))
                sess = self._acp_sessions.get(key) if reuse else None
                if sess is None:
                    sess = _AcpSession(binding, self.timeout)
                    ok, err = sess.start()
                    if not ok:
                        if attempt < max_attempts and _is_retryable(err):
                            __import__("time").sleep(0.5 * attempt)
                            continue
                        return False, err, meta
                    if reuse:
                        self._acp_sessions[key] = sess
                ok, reply = sess.prompt(prompt)
                if ok:
                    res = type("R", (), {"ok": True, "reply": reply})()
                    meta["session_id"] = sess.session_id
                    if getattr(sess, "_session_warning", ""):
                        meta["warning"] = sess._session_warning
                    # 回填 sessionId 到绑定表，供下次 session/load 恢复上下文
                    ab.set_session_id(account_id, atype, sess.session_id)
                    break
                # prompt 失败：丢弃坏会话。若这次是加载绑定表里的旧会话，清掉它的
                # sessionId，让下一次重试 / 后续唤醒走 session/new 而不是再加载坏会话。
                self._acp_sessions.pop(key, None)
                try:
                    sess.stop()
                except Exception:
                    pass
                if was_loaded or attempt > 1:
                    ab.set_session_id(account_id, atype, "")
                    binding = dict(binding)
                    binding["session_id"] = ""
                err = reply
                # 从绑定表恢复的旧会话第一次失败就强制重试一次（改走 session/new），
                # 不必依赖错误信息里是否含"超时"等关键字——旧会话可能返回任意错误
                # 或静默超时，只有"换成全新会话"才能自愈。
                force_retry = attempt == 1 and was_loaded
                if attempt < max_attempts and (force_retry or _is_retryable(err)):
                    __import__("time").sleep(0.5 * attempt)
                    continue
                return False, err, meta
            if res is None:
                return False, err or "ACP 调用失败", meta
        elif mode == "cli":
            res = _invoke_cli(binding, prompt, self.timeout)
        else:
            return False, f"未知驱动模式：{mode}", meta

        if not res.ok:
            # 错误信息在 .error 字段；旧代码误用 .reply 导致失败时向上返回空串，
            # 调用方（链式 worker）拿不到原因，表现为「静默失败」。
            return False, (getattr(res, "error", "") or getattr(res, "reply", "") or "agent 调用失败"), meta
        reply = res.reply or "(agent 无输出)"
        meta["reply_len"] = len(reply)
        return True, reply, meta

    def stop_all(self):
        for sess in self._acp_sessions.values():
            sess.stop()
        self._acp_sessions.clear()


def get_runtime():
    global _runtime
    if _runtime is None:
        _runtime = AgentRuntime()
    return _runtime
