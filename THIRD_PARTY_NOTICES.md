# 第三方声明 / Third-Party Notices

AgentChat 项目本身采用 MIT License，完整文本见仓库根目录 `LICENSE`。

本项目在源码、构建产物或 Debian 包中使用了以下第三方组件。各组件的版权归其各自权利人所有；相应许可证文本随源码与安装包一同分发，或在系统包安装时由发行版提供。

## 1. 打包进 Java 后端 shade jar 并随包分发的依赖

| 组件 | 版本 | 许可证 | 许可证文本位置 |
|---|---:|---|---|
| `com.fasterxml.jackson.core:jackson-databind`（含 core/annotations） | 2.18.2 | Apache-2.0 | `THIRD_PARTY_LICENSES/jackson-2.18.2-LICENSE`、`THIRD_PARTY_LICENSES/jackson-2.18.2-NOTICE` |
| `org.eclipse.jetty`（含 `jetty-websocket-jetty-server`） | 12.0.15 | EPL-2.0 / Apache-2.0（双许可，本项目按 Apache-2.0 分发） | `THIRD_PARTY_LICENSES/jetty-12.0.15-Apache-2.0-LICENSE` |
| `org.mariadb.jdbc:mariadb-java-client` | 3.4.1 | LGPL-2.1 | `THIRD_PARTY_LICENSES/mariadb-java-client-3.4.1-LGPL-2.1-LICENSE` |

说明：

- Java 后端以未修改的 jar 形式打包上述依赖，随包提供对应许可证文本；MariaDB 官方 JDBC 驱动采用 LGPL-2.1，以独立 jar 形式链接，未修改其源码。
- 历史 Go 依赖（`gorilla/websocket`、`go-sql-driver/mysql`）的许可证文本仍保留在 `THIRD_PARTY_LICENSES/` 中，供旧源码包核对；当前 deb/AppImage 与 Java 后端不再包含 Go 二进制。

## 2. 随源码 zip 和 deb 包分发的 Python 组件

| 组件 | 版本 | 许可证 | 许可证文本位置 |
|---|---:|---|---|
| `agent-client-protocol` | 0.9.0 | Apache-2.0 | `agents/vendor/agent_client_protocol-0.9.0.LICENSE`；wheel 内 `dist-info/licenses/LICENSE` |

该 wheel 仅供 Hermes ACP 兼容注入使用，许可证文本已随项目分发。

## 3. 由发行版系统包提供、未随本项目打包的依赖

| 组件 | 本项目中的用途 | 许可证 | 备注 |
|---|---|---|---|
| `websocket-client` | Python 客户端 WebSocket 首选实现 | Apache-2.0（当前环境 1.9.2） | 由系统 Python 包或用户 venv 提供；项目也带纯标准库兜底 `agents/ws_client.py` |
| `requests` | GUI HTTP 请求 | Apache-2.0（当前环境 2.34.2） | 由系统包提供 |
| `websockets` | 部分端到端测试 | BSD-3-Clause（当前环境 17.4） | 由系统包提供 |
| PyGObject / GTK4 | GTK4 图形前端 | LGPL-2.1+（按发行版确认） | 用户通过 apt/dnf/pacman 安装 |
| Noto CJK 字体 | 中文显示 | SIL OFL 常见 | 用户通过发行版安装，仅作为 Recommends |

由于这些组件不随本项目 zip 或 deb 复制分发，其完整许可证文本由对应发行版软件包或用户安装的 Python 环境提供。

## 4. 项目自身许可证

```text
MIT License

Copyright (c) 2026 ltx

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
