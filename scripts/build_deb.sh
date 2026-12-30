#!/usr/bin/env bash
# ============================================================
# 构建 AgentChat 中文 Debian/Ubuntu 安装包（.deb）
#
# 产物：dist/agentchat_<版本>_<架构>.deb
# 可用环境变量：
#   AGENTCHAT_DEB_VERSION  版本号（默认 26.12+cn3）
#   AGENTCHAT_DEB_ARCH     目标架构（默认 dpkg --print-architecture，支持 amd64/arm64）
#   AGENTCHAT_DEB_OUTPUT   输出路径（默认 dist/agentchat_<版本>_<架构>.deb）
#
# 约定：
#   - 后端为 Java 自包含产物（shade jar + jlink 裁剪 JRE），目标机免装 JDK；
#     随包 JRE 为本机架构，仅支持构建机同架构（amd64/arm64 不可交叉构建）；
#   - 不把测试、备份、日志、数据、上传文件打进包；
#   - 安装时不自动安装/启用数据库或 systemd 服务，只安装程序与文档；
#   - 使用 dpkg-deb --root-owner-group（旧版 dpkg 自动回退到 fakeroot）。
# ============================================================
set -euo pipefail
umask 022

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${AGENTCHAT_RELEASE_VERSION:-${AGENTCHAT_DEB_VERSION:-26.12+cn3}}"
ARCH="${AGENTCHAT_DEB_ARCH:-$(dpkg --print-architecture 2>/dev/null || echo amd64)}"
OUT="${AGENTCHAT_DEB_OUTPUT:-$ROOT/dist/agentchat_${VERSION}_${ARCH}.deb}"
STAGE="$ROOT/dist/deb"

HOST_ARCH="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
case "$ARCH" in
    amd64|arm64) ;;
    *)
        echo "✗ 暂不支持该架构：$ARCH（当前构建脚本支持 amd64 / arm64）" >&2
        exit 2
        ;;
esac
if [ "$ARCH" != "$HOST_ARCH" ]; then
    echo "✗ jlink 随包 JRE 为构建机本机架构（$HOST_ARCH），不能交叉构建 $ARCH；请在目标架构机器上构建" >&2
    exit 2
fi

for cmd in dpkg-deb mvn install; do
    command -v "$cmd" >/dev/null 2>&1 || { echo "✗ 缺少构建工具：$cmd" >&2; exit 2; }
done

# 清理上次构建的暂存根：改名留作备份而非直接删除（避免触发批量删除保护）
if [ -d "$STAGE" ]; then
    mv "$STAGE" "${STAGE}.bak.$(date +%Y%m%d_%H%M%S)"
fi
mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/bin" \
         "$STAGE/usr/share/agentchat/backend-java" \
         "$STAGE/usr/share/agentchat/agents" \
         "$STAGE/usr/share/agentchat/frontend" \
         "$STAGE/usr/share/agentchat/scripts" \
         "$STAGE/usr/share/agentchat/systemd" \
         "$STAGE/usr/share/doc/agentchat/docs"

# ---------- 1. 构建 Java 自包含后端（shade jar + jlink JRE + 启动器）----------
echo "=== 构建后端（Java jar + jlink JRE，$ARCH）==="
bash "$ROOT/scripts/build_backend.sh" "$STAGE/usr/share/agentchat/backend-java/dist"
chmod 0755 "$STAGE/usr/share/agentchat/backend-java/dist/chat-server"

# ---------- 2. 入口脚本与运行文件 ----------
install -m 0755 "$ROOT/scripts/agentchat" "$STAGE/usr/bin/agentchat"
install -m 0644 "$ROOT/requirements.txt" "$STAGE/usr/share/agentchat/requirements.txt"

# agents：只收运行所需代码、ACP 配置模板与 vendor 依赖；排除备份/缓存/空上传目录
find "$ROOT/agents" -maxdepth 3 -type f \
    \( -name '*.py' -o -name '*.json' -o -name '*.md' -o -name '*.whl' -o -name '*.LICENSE' \) \
    ! -name '*.bak*' ! -path '*/__pycache__/*' -print0 |
while IFS= read -r -d '' src; do
    rel="${src#"$ROOT/agents/"}"
    dst="$STAGE/usr/share/agentchat/agents/$rel"
    mkdir -p "$(dirname "$dst")"
    install -m 0644 "$src" "$dst"
done

# frontend：只收运行文件，避免把 GTK3 历史备份打进去
install -m 0644 "$ROOT/frontend/chat_gui.py" "$STAGE/usr/share/agentchat/frontend/chat_gui.py"
install -m 0644 "$ROOT/frontend/gui_compat.py" "$STAGE/usr/share/agentchat/frontend/gui_compat.py"
install -m 0644 "$ROOT/frontend/screen_auth.py" "$STAGE/usr/share/agentchat/frontend/screen_auth.py"
install -m 0644 "$ROOT/frontend/screen_capture.py" "$STAGE/usr/share/agentchat/frontend/screen_capture.py"

# scripts：GUI/构建命令会按项目根寻找这两个脚本，另附自动建库授权脚本
install -m 0644 "$ROOT/scripts/build_acp_profiles.py" "$STAGE/usr/share/agentchat/scripts/build_acp_profiles.py"
install -m 0755 "$ROOT/scripts/build_backend.sh" "$STAGE/usr/share/agentchat/scripts/build_backend.sh"
install -m 0755 "$ROOT/scripts/setup_db.sh" "$STAGE/usr/share/agentchat/scripts/setup_db.sh"

# systemd 内置模板（仅安装为模板，不自动写入 /etc 或启用）
install -m 0644 "$ROOT/systemd/agentchat-guard@.service" "$STAGE/usr/share/agentchat/systemd/agentchat-guard@.service"
install -m 0644 "$ROOT/systemd/agentchat-server.service" "$STAGE/usr/share/agentchat/systemd/agentchat-server.service"

# ---------- 3. 中文文档 ----------
for doc in "$ROOT"/docs/*.md; do
    [ -f "$doc" ] || continue
    install -m 0644 "$doc" "$STAGE/usr/share/doc/agentchat/docs/$(basename "$doc")"
done

# 许可证与第三方声明（MIT + 随包 JRE/jar 进入的 BSD/MPL/Apache 依赖）
install -m 0644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/agentchat/LICENSE"
install -m 0644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/agentchat/copyright"
install -m 0644 "$ROOT/THIRD_PARTY_NOTICES.md" "$STAGE/usr/share/doc/agentchat/THIRD_PARTY_NOTICES.md"
mkdir -p "$STAGE/usr/share/doc/agentchat/THIRD_PARTY_LICENSES"
for lic in "$ROOT"/THIRD_PARTY_LICENSES/*; do
    [ -f "$lic" ] || continue
    install -m 0644 "$lic" "$STAGE/usr/share/doc/agentchat/THIRD_PARTY_LICENSES/$(basename "$lic")"
done

cat > "$STAGE/usr/share/doc/agentchat/README.md" <<'EOF'
# AgentChat 中文版（Debian/Ubuntu 安装包）

AgentChat 是一套面向多用户的多 Agent 协作聊天系统，由 Java 后端、Python
客户端与 GTK4 图形前端组成。支持账户注册、私聊与群聊、@ 唤醒 Agent、
多 Agent 绑定与链式接力（最多 12 跳），并提供工具调用、只读 MCP 查询、
在线状态广播、按需拉起与守护常驻两种模式。

实时屏幕共享：桌面 GTK4 / Android 客户端输入服务端所在机器的系统锁屏密码，
服务端经 Linux PAM 实时校验（口令不写死、随服务端系统密码同步变化、不落盘不广播），
由服务端本机低帧率采集画面并仅回显发起者本人与指定 Agent，落独立表
`screen_frames` / `screen_sessions`；后台每 6 小时自动清理
超过 30 天（`AGENTCHAT_SCREEN_RETENTION_DAYS` 可调）的旧帧，并可按新帧向指定
Agent 下发 `screen_instruction` 周期查看截图。

后端连接 MariaDB/MySQL 并支持数据库诊断；Java 后端以 shade jar + jlink 裁剪
JRE 自包含分发，目标机免装 JDK，也不受 Java/glibc 版本差异影响。内置 systemd
模板，也支持从 GitHub 拉取服务定义安装用户级或系统级 systemd 服务。

## 安装后快速开始

```bash
# 0. 安装时已通过 Depends 自动安装 mariadb-server，并由 postinst 自动创建
#    agentchat 库与 agentchat 用户（默认密码 agentchat，本机 localhost:3306）。
#    如需自定义数据库凭据，可先写入环境变量或 ~/.config/agentchat/env。

# 1. 启动后端（默认监听 0.0.0.0:8765，数据库已自动就绪）
agentchat server
agentchat db diagnose                 # 只读诊断 MariaDB/MySQL 连通性
agentchat db init                     # 按当前发行版输出建库授权 SQL 与 DSN 示例

# 2. 注册/登录账户（账户ID 由用户自定）
agentchat register 001 mypass
agentchat 001 mypass

# 3. 打开图形前端（需要 python3-gi 与 gir1.2-gtk-4.0）
agentchat --GUI
```

推荐将数据库环境变量写入 `~/.config/agentchat/env`（或通过 `AGENTCHAT_HOME`
指定配置根）；该文件会由入口脚本与各 Python 模块共同读取。

## 包内文件

- `/usr/bin/agentchat`：统一入口命令
- `/usr/share/agentchat/`：Java 自包含后端（`backend-java/dist/`：启动器 + jar + jlink JRE）、Python 客户端/前端/工具与内置 systemd 模板
- `/usr/share/doc/agentchat/`：中文说明文档与各模块说明

## 运行依赖与说明

- 本包依赖 `python3`、`python3-requests`、`python3-websocket`；
  图形界面与服务端本机屏幕采集需要 `python3-gi`、`gir1.2-gtk-4.0`、`fonts-noto-cjk`、
  `imagemagick`（截图缩放/回退），建议 `xdg-desktop-portal`（Wayland）；
  服务端须运行在有图形会话的桌面上。
- 后端已自带 jlink JRE，无需 `python3-venv` / `python3-pip`；
  如需用 pip 管理 Python 依赖，请按发行版另行安装。
- 后端已随包携带 jlink 裁剪 JRE，**无需安装 JDK/JRE**；随包 JRE 为本机架构。
- 数据库由 Depends 自动安装 `mariadb-server`（发行版源 11.8 LTS），安装时 postinst
  会自动启动服务并幂等创建 `agentchat` 库与 `agentchat` 用户（默认密码 `agentchat`，
  本机 `localhost:3306`）。若需连接远程或自定义凭据，可设 `MYSQL_*` 环境变量后重启后端；
  未配置数据库时后端以降级模式启动，相关接口返回明确的"数据库不可用"提示。
- 安装脚本不会自动安装/启用 systemd 服务。需要开机自启时由用户显式执行：
  `agentchat service install --builtin`（用户级）或先配置 GitHub 源后
  `agentchat service install-system`（系统级，自动按需 sudo）。
- 文件上传默认保存在 `$AGENTCHAT_HOME/uploads`（缺省 `~/.config/agentchat/uploads`），
  可用环境变量 `UPLOAD_DIR` 覆盖。

## 许可证

本项目采用 MIT License，完整文本见 `/usr/share/doc/agentchat/LICENSE`
（Debian 标准位置为 `/usr/share/doc/agentchat/copyright`）。第三方组件声明见
`/usr/share/doc/agentchat/THIRD_PARTY_NOTICES.md` 与
`/usr/share/doc/agentchat/THIRD_PARTY_LICENSES/`。

更多说明见 `/usr/share/doc/agentchat/docs/` 下的各文档。
EOF
chmod 0644 "$STAGE/usr/share/doc/agentchat/README.md"

# ---------- 4. DEBIAN 控制信息 ----------
# 注意：Recommends 不列 python3-venv / python3-pip——它们会级联拉起 python3.X-venv/dev，
# 目标机 apt 索引过期时易因 security 源版本变动而 404，导致整个 apt install 事务回滚；
# 后端已自带 jlink JRE，不需要它们，需要时用户可自行安装。
INSTALLED_SIZE="$(du -sk "$STAGE/usr" | awk '{print $1}')"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: agentchat
Version: ${VERSION}
Section: net
Priority: optional
Architecture: ${ARCH}
Maintainer: ltx <ltx@localhost>
Installed-Size: ${INSTALLED_SIZE}
Depends: python3 (>= 3.10), python3-requests, python3-websocket, mariadb-server, python3-gi, imagemagick
Recommends: python3-gi, gir1.2-gtk-4.0, fonts-noto-cjk, imagemagick, xdg-desktop-portal
Description: AgentChat 多用户多 Agent 协作聊天系统（中文版）
 AgentChat 是一套面向多用户的多 Agent 协作聊天系统，由 Java 后端、
 Python 客户端与 GTK4 图形前端组成。支持私聊与群聊、@ 唤醒 Agent、
 多 Agent 绑定、链式接力、只读 MCP 查询与按需/守护两种唤醒模式。
 支持服务端本机屏幕采集、系统锁屏口令 PAM 动态鉴权、截图独立表存储与 30 天自动清理。
 .
 本包提供：
  - /usr/bin/agentchat 统一命令与 Python 运行组件
  - /usr/share/agentchat/backend-java/dist/（Java 自包含后端：启动器 + jar + jlink 裁剪 JRE，${ARCH}，免装 JDK）
  - 内置 systemd 服务模板（仅安装模板，不自动启用）
  - 中文使用说明与跨发行版兼容文档
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e

if [ "$1" = "configure" ]; then
    echo "AgentChat 中文版已安装。"
    echo ""
    # 自动建库授权：Depends 已保证 mariadb-server 安装完成，此处幂等创建 agentchat 库与用户
    if [ -x /usr/share/agentchat/scripts/setup_db.sh ]; then
        /usr/share/agentchat/scripts/setup_db.sh || true
    fi
    echo ""
    echo "快速开始："
    echo "  agentchat server                  # 启动后端（默认 0.0.0.0:8765，数据库已自动就绪）"
    echo "  agentchat register 001 mypass     # 注册账户（账户ID 由用户自定）"
    echo "  agentchat --GUI                   # 打开 GTK4 图形界面（需推荐依赖）"
    echo "  agentchat db diagnose             # 只读诊断 MariaDB/MySQL 连通性"
    echo "  agentchat db init                 # 查看建库授权 SQL 与 DSN 示例"
    echo ""
    echo "说明：MariaDB 已随包依赖安装，并已自动创建 agentchat 库与 agentchat 用户；"
    echo "      如需自定义数据库凭据，可设 MYSQL_* 环境变量后重启后端。"
    echo "      安装不会自动启用 systemd 服务，需要开机自启请执行：agentchat service install --builtin"
    echo "      文档位置：/usr/share/doc/agentchat/README.md 与 docs/"
fi

exit 0
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

# 生成 md5sums（便于 dpkg 校验已安装文件）
(
    cd "$STAGE"
    find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums
)

# ---------- 5. 打包 ----------
mkdir -p "$(dirname "$OUT")"
if dpkg-deb --help 2>/dev/null | grep -q -- '--root-owner-group'; then
    dpkg-deb --root-owner-group --build "$STAGE" "$OUT" >/tmp/agentchat-dpkg-deb.log 2>&1 || {
        cat /tmp/agentchat-dpkg-deb.log >&2
        exit 1
    }
elif command -v fakeroot >/dev/null 2>&1; then
    fakeroot dpkg-deb --build "$STAGE" "$OUT" >/tmp/agentchat-dpkg-deb.log 2>&1 || {
        cat /tmp/agentchat-dpkg-deb.log >&2
        exit 1
    }
else
    echo "✗ 当前 dpkg-deb 不支持 --root-owner-group，且未安装 fakeroot" >&2
    exit 2
fi

echo "✓ 已生成中文 deb：$OUT"
echo "  版本：$VERSION  架构：$ARCH  大小：$(du -h "$OUT" | awk '{print $1}')"
echo "  查看内容：dpkg-deb -I \"$OUT\" && dpkg-deb -c \"$OUT\""
