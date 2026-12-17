#!/usr/bin/env bash
# ============================================================
# AgentChat Go 后端统一构建入口（兼容问题⑥：glibc 版本）
#
# 默认 CGO_ENABLED=0 静态编译：二进制不依赖目标机器的 glibc，
# 因此在同一架构的任意 Linux 发行版（含 glibc 2.31 的 Debian 11 /
# Ubuntu 20.04、musl 的 Alpine）上都能直接运行，不会出现
# "GLIBC_2.34 not found" 之类错误。
#
# 用法：
#   scripts/build_backend.sh [输出路径]
# 环境变量：
#   GOOS / GOARCH        交叉编译目标（默认取当前平台）
#   CGO_ENABLED=1        显式强制动态编译（一般不需要，仅调试用）
#   AGENTCHAT_VERBOSE=1  打印完整 go build 命令
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$ROOT/backend"

OUT="${1:-$BACKEND_DIR/chat-server}"
# 相对路径相对项目根解析
if [[ "$OUT" != /* ]]; then
    OUT="$ROOT/$OUT"
fi

command -v go >/dev/null 2>&1 || { echo "未找到 go，请先安装 Go 工具链"; exit 2; }

# 默认静态；只有显式设置 CGO_ENABLED=1 才动态编译
CGO_VAL="${CGO_ENABLED:-0}"
export CGO_ENABLED="$CGO_VAL"
export GOOS="${GOOS:-$(go env GOOS)}"
export GOARCH="${GOARCH:-$(go env GOARCH)}"

LDFLAGS="-s -w"
BUILD_ARGS=(build -trimpath -ldflags "$LDFLAGS" -o "$OUT" .)

if [ "${AGENTCHAT_VERBOSE:-0}" = "1" ]; then
    echo "构建命令: CGO_ENABLED=$CGO_VAL GOOS=$GOOS GOARCH=$GOARCH go ${BUILD_ARGS[*]}"
fi

cd "$BACKEND_DIR"
go "${BUILD_ARGS[@]}"

echo "✓ 后端已构建: $OUT"
echo "  CGO_ENABLED=$CGO_VAL  GOOS=$GOOS  GOARCH=$GOARCH"

# 构建后自检：仅在构建本机架构时判定链接方式
HOST_OS="$(go env GOOS)"
HOST_ARCH="$(go env GOARCH)"
if [ "$CGO_VAL" = "0" ] && [ "$GOOS" = "$HOST_OS" ] && [ "$GOARCH" = "$HOST_ARCH" ]; then
    if command -v file >/dev/null 2>&1; then
        ftype="$(file -b "$OUT")"
        if echo "$ftype" | grep -qi "statically linked"; then
            echo "  自检: 静态链接 ✓（不依赖任何发行版 glibc）"
        else
            echo "  ⚠ 自检: 该产物不是静态链接（$ftype）；跨老发行版可能报 GLIBC_* not found" >&2
        fi
    fi
fi
