#!/usr/bin/env bash
# ============================================================
# AgentChat Java 后端统一构建入口（自包含：shade jar + jlink 裁剪 JRE + 启动器）
#
# 替代原 Go CGO_ENABLED=0 静态单二进制：Java 无法静态链接，
# 因此用 jlink 生成随包裁剪 JRE（约 60MB），目标机免装 JDK，
# 也不受目标机 glibc / Java 版本差异影响——兼容性对标 Go 静态版。
#
# 用法：
#   scripts/build_backend.sh [输出目录]
#     - 省略时输出到 backend-java/dist
#     - 兼容旧调用形式 .../chat-server（自动取其父目录）
# 输出目录结构（自包含，可整体拷贝到任意位置）：
#   <输出目录>/
#     chat-server                 启动器（exec <runtime>/bin/java -jar ... "$@"）
#     agentchat-server-java.jar   shade 可执行 jar
#     runtime/                    jlink 裁剪 JRE
#
# 环境变量：
#   JAVA_HOME                     JDK 21+ 路径（默认自动探测本机 JDK 25/21）
#   AGENTCHAT_JLINK_MODULES       覆盖 jlink 模块列表（逗号分隔）
#   AGENTCHAT_VERBOSE=1           打印完整构建命令
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
JAVA_PROJECT="$ROOT/backend-java"

OUT="${1:-$JAVA_PROJECT/dist}"
# 兼容旧调用传入 .../chat-server 文件路径
if [[ "$OUT" == */chat-server ]]; then
    OUT="${OUT%/chat-server}"
fi
if [[ "$OUT" != /* ]]; then
    OUT="$ROOT/$OUT"
fi

# ---------- 1. 定位 JDK 21+（虚拟线程 + jlink）----------
if [ -z "${JAVA_HOME:-}" ]; then
    for cand in /usr/lib/jvm/java-25-openjdk-amd64 /usr/lib/jvm/java-25-openjdk \
                /usr/lib/jvm/java-21-openjdk-amd64 /usr/lib/jvm/java-21-openjdk \
                /usr/lib/jvm/java-25-openjdk-aarch64 /usr/lib/jvm/java-21-openjdk-aarch64; do
        if [ -x "$cand/bin/jlink" ]; then
            JAVA_HOME="$cand"
            break
        fi
    done
fi
if [ -z "${JAVA_HOME:-}" ] || [ ! -x "$JAVA_HOME/bin/jlink" ]; then
    echo "✗ 未找到 JDK 21+（需含 jlink 与虚拟线程），请设置 JAVA_HOME 指向 JDK 21+ 或安装 openjdk-21-jdk-headless" >&2
    exit 2
fi
export JAVA_HOME
JLINK="$JAVA_HOME/bin/jlink"
JDEPS="$JAVA_HOME/bin/jdeps"

command -v mvn >/dev/null 2>&1 || { echo "✗ 未找到 Maven（mvn）" >&2; exit 2; }

# ---------- 2. Maven 编译 shade 可执行 jar ----------
echo "=== 构建 Java 后端 jar（JAVA_HOME=$JAVA_HOME）==="
if [ "${AGENTCHAT_VERBOSE:-0}" = "1" ]; then
    (cd "$JAVA_PROJECT" && "$JAVA_HOME/bin/java" -version && mvn package -DskipTests)
else
    (cd "$JAVA_PROJECT" && mvn -q package -DskipTests)
fi
SRC_JAR="$JAVA_PROJECT/target/agentchat-server-java.jar"
[ -f "$SRC_JAR" ] || { echo "✗ 未生成 shade jar：$SRC_JAR" >&2; exit 1; }

# ---------- 3. jlink 生成随包裁剪 JRE ----------
# 用 jdeps 分析实际依赖模块，再补齐运行期反射/服务可能用到的模块
BASE_MODULES="$($JDEPS --print-module-deps --ignore-missing-deps "$SRC_JAR" 2>/dev/null || true)"
if [ -z "$BASE_MODULES" ]; then
    BASE_MODULES="java.base,java.compiler,java.desktop,java.management,java.naming,java.security.jgss,java.sql,jdk.net,jdk.unsupported"
fi
EXTRA_MODULES="jdk.crypto.ec,jdk.charsets"
MODULES="${AGENTCHAT_JLINK_MODULES:-$BASE_MODULES,$EXTRA_MODULES}"

echo "=== jlink 裁剪 JRE（模块：$MODULES）==="
mkdir -p "$OUT"
# 先构建到临时目录再原子替换，避免残留旧文件；同名目录改名备份而非直接删除
RUNTIME_TMP="$OUT/runtime.build.$$"
RUNTIME="$OUT/runtime"
"$JLINK" \
    --add-modules "$MODULES" \
    --strip-debug --no-header-files --no-man-pages --compress zip-6 \
    --output "$RUNTIME_TMP"
if [ -d "$RUNTIME" ]; then
    mv "$RUNTIME" "$OUT/runtime.bak.$(date +%Y%m%d_%H%M%S)"
fi
mv "$RUNTIME_TMP" "$RUNTIME"

# ---------- 4. 安装 jar 与启动器 ----------
cp "$SRC_JAR" "$OUT/agentchat-server-java.jar"
cat > "$OUT/chat-server" <<'WRAPPER'
#!/usr/bin/env bash
# AgentChat Java 后端自包含启动器：使用随包 jlink JRE，免目标机安装 JDK
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JRE="$HERE/runtime/bin/java"
JAR="$HERE/agentchat-server-java.jar"
if [ ! -x "$JRE" ]; then
    echo "✗ 未找到随包 JRE：$JRE，请先运行 scripts/build_backend.sh" >&2
    exit 2
fi
if [ ! -f "$JAR" ]; then
    echo "✗ 未找到后端 jar：$JAR" >&2
    exit 2
fi
# --enable-native-access=ALL-UNNAMED：MariaDB 驱动 unix socket 使用 JNA，消除 JDK 25 限制告警
exec "$JRE" --enable-native-access=ALL-UNNAMED -jar "$JAR" "$@"
WRAPPER
chmod 0755 "$OUT/chat-server"

echo "✓ Java 后端已构建到: $OUT"
echo "  启动器: $OUT/chat-server [<listen-addr>]"
echo "  随包 JRE: $RUNTIME ($(du -sh "$RUNTIME" | awk '{print $1}'))"
echo "  可执行 jar: $OUT/agentchat-server-java.jar ($(du -h "$OUT/agentchat-server-java.jar" | awk '{print $1}'))"
