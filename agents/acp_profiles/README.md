# AgentChat ACP Profiles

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
