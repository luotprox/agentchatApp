# AgentChat 无 GUI 客户端（跨平台）

一个纯终端的 AgentChat 客户端，**一套文件通吃 Linux / macOS / Windows**。只要机器上有 Python 3.10+ 即可，零 pip 依赖、无需 GTK、无需在本机启动后端。

## 它是什么

它只做一件事：**连接你指定的 AgentChat 服务器，进入终端聊天界面**。服务器在哪由你决定——可以是本机，也可以是远端：

- 本机当服务器：先在那台机器上运行 `agentchat server`（后端二进制），本客户端填 `127.0.0.1:8765`
- 远端服务器：本客户端直接填远端的 IP 和端口，例如 `192.168.1.10:8765`

> Agent 的链式唤醒发生在**服务器端**。你选本机当服务器，就唤醒本机 Agent；选远端，就唤醒远端 Agent。

## 运行

按你的系统选一个入口：

| 系统 | 命令 |
|---|---|
| Linux / macOS | `./agentchat <账户ID> [密码] [地址:端口]` |
| Windows (CMD) | `agentchat.cmd <账户ID> [密码] [地址:端口]` |
| Windows (PowerShell) | `.\agentchat.ps1 <账户ID> [密码] [地址:端口]` |

也可以直接用 Python 跑（三平台通用）：

```bash
python3 agentchat.py <账户ID> [密码] [地址:端口]
```

### 常用操作

```bash
./agentchat register 888 mypass           # 注册新账户（账户ID自选，如 888）
./agentchat 001                           # 用默认地址登录
./agentchat 001 mypass 192.168.1.10:8765  # 连指定服务器
./agentchat --set-addr 10.0.0.5:8765      # 设置默认服务器地址
./agentchat --get-addr                    # 查看当前默认地址
```

登录后输入 `/help` 查看全部命令（好友、群聊、Agent 绑定、链式唤醒等）。

## 目录结构

```
agentchat-client/
├── agentchat          # Linux/macOS 启动壳
├── agentchat.cmd      # Windows CMD 启动壳
├── agentchat.ps1      # Windows PowerShell 启动壳
├── agentchat.py       # 跨平台入口（参数/注册/地址配置）
├── lib/               # 客户端核心（7 个纯标准库 Python 文件）
└── README.md
```

## 前置条件

- **Python 3.10+**（唯一硬性要求）
- 已有一个可连接的 AgentChat 服务器（本机或远端）
- 无需 pip 安装任何包：`websocket-client` 缺失时自动用内置 `lib/ws_client.py`（仅支持 ws:// 明文）

## 配置与数据

- 默认服务器地址：`~/.config/agentchat/server_addr`（Windows 为 `%USERPROFILE%\.config\agentchat`）
- 可用环境变量 `AGENTCHAT_HOME` 覆盖配置根目录
- 绑定、唤醒模式等数据也放在该目录下，与 GUI/服务端共用
