#!/usr/bin/env bash
# ============================================================
# AgentChat 发行包统一构建入口（26.12+cn3 及以后版本）
#
# 用法：
#   AGENTCHAT_RELEASE_VERSION=26.12+cn3 bash scripts/build_release.sh
#
# 依次产出（全部在 dist/）：
#   1. backend-java/dist/（shade jar + jlink 裁剪 JRE + chat-server）
#   2. agentchat_<VER>_amd64.deb / _x86_64.AppImage   一体化（服务端 + GUI）
#   3. agentchat-client_<VER>_amd64.deb / _x86_64.AppImage  纯客户端
#   4. agentchat-server_<VER>_amd64.deb / _x86_64.AppImage  纯服务端
#   5. agentchat-server_<VER>_x86_64.tar.gz           绿色服务端
#   6. agentchat-separated_<VER>.zip                  分离版整包
#   7. agentchat-source-<VER>.zip                     项目源码（含 Android 客户端源码）
#   8. SHA256SUMS                                     全部发行物校验和
#
# 说明：所有子脚本统一读取 AGENTCHAT_RELEASE_VERSION；
#      双通道实时截图（独立 screen_frames 表 + 30 天清理 + Agent 周期查看分析）：
#      source=server 由服务端 scripts/screen_auth.py 采集服务端所在机器画面（PAM 口令校验）；
#      source=client 由客户端自己抓屏上传（桌面 screen_capture.py / Android MediaProjection）。
# ============================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD="$ROOT/dist/appimage-build"
DIST="$ROOT/dist"
VERSION="${AGENTCHAT_RELEASE_VERSION:-26.12+cn3}"
export AGENTCHAT_RELEASE_VERSION="$VERSION"
export AGENTCHAT_DEB_VERSION="$VERSION"
export AGENTCHAT_ZIP_VERSION="$VERSION"

echo "============================================================"
echo " AgentChat 发行包统一构建：$VERSION"
echo "============================================================"

echo "=== [1/8] Java 21 自包含后端 ==="
bash "$ROOT/scripts/build_backend.sh"

echo "=== [2/8] 一体化 deb ==="
bash "$ROOT/scripts/build_deb.sh"

echo "=== [3/8] 刷新 AppDir 项目区与一体化 AppImage ==="
bash "$BUILD/refresh_appdir.sh"

echo "=== [4/8] 纯客户端 AppImage / deb ==="
bash "$BUILD/build_client_appimage.sh"
bash "$BUILD/build_client_deb.sh"

echo "=== [5/8] 纯服务端 AppImage / deb / tar.gz ==="
bash "$BUILD/build_server_appimage.sh"
bash "$BUILD/build_server_deb.sh"
bash "$BUILD/build_server_bundle.sh"

echo "=== [6/8] 分离版整包 zip ==="
bash "$BUILD/build_distribution_zip.sh"

echo "=== [7/8] 源码 zip（含 Android 客户端源码）==="
SRC_STAGE="$DIST/source-stage"
if [ -d "$SRC_STAGE" ]; then
    mv "$SRC_STAGE" "${SRC_STAGE}.bak.$(date +%Y%m%d_%H%M%S)"
fi
mkdir -p "$SRC_STAGE/agentchat"
for item in agents backend backend-java client-dist config docs frontend scripts systemd \
            tests android-client LICENSE README.md README.en.md requirements.txt \
            THIRD_PARTY_NOTICES.md THIRD_PARTY_LICENSES .gitignore start_backend.sh; do
    [ -e "$ROOT/$item" ] && cp -r --no-preserve=all "$ROOT/$item" "$SRC_STAGE/agentchat/"
done
find "$SRC_STAGE/agentchat" -type f \
    \( -name '*.bak*' -o -name '*_bak*' -o -name '*.pyc' -o -name '*.apk' -o -name '*.jar' \) \
    -delete 2>/dev/null || true
find "$SRC_STAGE/agentchat" -type d \
    \( -name __pycache__ -o -name .pytest_cache -o -name target -o -name build \
       -o -name .gradle -o -name dist -o -name uploads -o -name logs -o -name data \
       -o -name config -o -name __pycache__ \) -prune -exec rm -rf {} + 2>/dev/null || true
SRC_OUT="$DIST/agentchat-source-${VERSION}.zip"
rm -f "$SRC_OUT"
(cd "$SRC_STAGE" && zip -q -r "$SRC_OUT" agentchat)
echo "✓ 源码 zip：$SRC_OUT ($(du -h "$SRC_OUT" | awk '{print $1}'))"

echo "=== [8/8] 生成 SHA256SUMS ==="
(
    cd "$DIST"
    for f in \
        "agentchat_${VERSION}_amd64.deb" \
        "agentchat_${VERSION}_x86_64.AppImage" \
        "agentchat-client_${VERSION}_amd64.deb" \
        "agentchat-client_${VERSION}_x86_64.AppImage" \
        "agentchat-server_${VERSION}_amd64.deb" \
        "agentchat-server_${VERSION}_x86_64.AppImage" \
        "agentchat-server_${VERSION}_x86_64.tar.gz" \
        "agentchat-separated_${VERSION}.zip" \
        "agentchat-source-${VERSION}.zip"; do
        [ -f "$f" ] && sha256sum "$f"
    done > "SHA256SUMS-${VERSION}"
)
cat "$DIST/SHA256SUMS-${VERSION}"

echo "============================================================"
echo "✓ 全部发行物构建完成：$VERSION"
echo "============================================================"
