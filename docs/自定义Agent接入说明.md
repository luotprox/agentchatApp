# 自定义 Agent 接入说明

AgentChat 内置了十几个常见 agent（claude/codex/opencode/hermes/grok 等），但你用的 agent 可能很小众、自编译、绿色版，或放在非标准目录。自定义 agent 功能让你**不改动任何 Python 代码**就能把它接入，之后它和内置 agent 一样参与探测、绑定、被 @ 唤醒、链式协作。

## 原理

自定义 agent 以「用户 profile」形式保存到：

```
~/.config/agentchat/acp.d/<id>/acp.json
```

保存后程序会重新载入配置，该 id 立即进入 agent 目录（`AGENT_CATALOG`），探测（`detect_agents`）、绑定（`bind_agent`）、命令解析（`resolve_acp_command`）、调用（`agent_runtime`）全链路自动生效。GUI 与无GUI 版本共用这份配置。

> profile 只描述「怎么启动 agent、怎么找到它、凭证引用名」，绝不写明文 API Key；sessionId 属于运行状态，存在 `bindings.json`。

## 一、图形界面（推荐）

`系统命令 → ACP配置目录 → 管理自定义 agent`

- **添加**：填写表单并保存。关键字段：
  - `ID`：小写字母/数字开头，1–40 字符，如 `mybot`
  - `模式`：`acp`（常驻 stdio 会话，推荐）或 `cli`（一次性命令）
  - `ACP启动命令`：如 `mybot acp`（mode=acp 必填）
  - `CLI命令模板`：如 `mybot -p "{prompt}"`（mode=cli 必填，`{prompt}` 会替换成实际内容）
  - `可执行路径`：agent 二进制的**绝对路径**，绿色版/非标准目录必备，用于直接探测
  - `候选名(bins)`：在 PATH 和补充目录里搜索的可执行名，多个用英文逗号分隔
  - `搜索目录` / `别名` / `凭证变量名` / `代理变量名`：按需填写，多个值用英文逗号分隔
- **列出 / 删除**：上方列表显示已添加的自定义 agent，可删除。

保存后回到绑定对话框，点「探测本机 agent」即可看到新 agent（前面标 ✓）。

## 二、命令行（无GUI）

```
/custom-agent list
/custom-agent add <id> [key=value ...]
/custom-agent remove <id>
```

`add` 支持的 key：

| key | 说明 |
|---|---|
| `label` | 显示名 |
| `mode` | `acp` 或 `cli`，默认 `acp` |
| `acp_cmd` | ACP 启动命令（mode=acp 必填） |
| `cli_cmd` | CLI 模板（mode=cli 必填，含 `{prompt}`） |
| `binary_path` | 可执行文件绝对路径（非标准目录必备） |
| `bins` | 候选可执行名，逗号分隔 |
| `extra_dirs` | 额外搜索目录，逗号分隔 |
| `aliases` | 别名，逗号分隔 |
| `cred_env` | 凭证环境变量名（非明文 Key） |
| `proxy_env_var` | 代理环境变量名，留空用默认 |

示例：

```
/custom-agent add mybot acp_cmd="mybot acp" binary_path=/opt/mybot/bin/mybot label="My Bot" aliases=my-bot
/custom-agent list
/bind mybot                      # 本机探测到后即可绑定
```

## 三、直接写文件（进阶）

也可以手动创建 `~/.config/agentchat/acp.d/<id>/acp.json`，格式参照内置配置 `agents/acp_profiles/grok/acp.json`，关键字段：

```json
{
  "id": "mybot",
  "label": "My Bot",
  "custom": true,
  "mode": "acp",
  "acp_cmd": "mybot acp",
  "bins": ["mybot"],
  "binary_path": "/opt/mybot/bin/mybot",
  "aliases": ["my-bot"],
  "cred_env": "MYBOT_API_KEY",
  "protocol": {"version": 1, "clientCapabilities": {}, "clientInfo": {"name": "agentchat", "version": "1.0"}, "mcpServers": []}
}
```

`custom: true` 是自定义 agent 的标记（用于 list 区分）。保存后重启客户端，或在 GUI「ACP配置目录」点「重新载入配置」。

## 探测与绑定规则

- 给了 `binary_path`：直接检查该绝对路径是否存在且可执行，命中即认定已安装（不依赖 PATH）。
- 没给 `binary_path`：用 `bins` 在 PATH、`_extra_search_dirs()` 的补充目录、以及 profile 的 `extra_dirs` 中搜索。
- 绑定时默认要求「探测到该 agent」，避免以前「根本没装却绑定成功」的问题。确需强制可：
  - GUI：勾选「强制绑定」
  - 命令行：`/bind <id> --force`
- 自定义 agent 未做真机协议验证，profile 里 `verified=false`。若握手/调用异常，先看命令是否能本机手动跑通 ACP stdio，再检查 `binary_path` 与 `acp_cmd`。

## 校验与安全

- ID 非法（含空格/大写/符号）、覆盖内置 agent：拒绝。
- `mode=acp` 缺 `acp_cmd`、`mode=cli` 缺 `cli_cmd`：拒绝。
- 任一字段含 `sk-` 前缀或超长（疑似明文 Key）：拒绝。
- `binary_path` 不存在或不可执行：拒绝（避免保存后永远探测不到）。

## 代码索引

- 核心 CRUD：`agents/agent_bindings.py` 的 `add_custom_agent` / `list_custom_agents` / `get_custom_agent` / `remove_custom_agent` / `validate_custom_agent_id`
- 探测绝对路径支持：同文件 `detect_agents()` 里的 `binary_path` 分支
- 命令解析：`resolve_acp_command()`（探测到的绝对路径会替换命令头）
- 无GUI 命令：`agents/agent_client.py` 的 `/custom-agent` 分支
- GUI：`frontend/chat_gui.py` 的 `show_custom_agent_dialog()`
- 回归测试：`tests/test_custom_agent.py`（已纳入 `tests/run_all.sh`）
