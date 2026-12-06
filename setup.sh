#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JS_DIR="$ROOT_DIR/scripts/douyin_js"
XHS_DIR="$ROOT_DIR/scripts/xhs_downloader/XHS-Downloader"
WHISPER_MODELS_DIR="${WHISPER_MODELS_DIR:-$HOME/.local/share/whisper/models}"

WITH_XHS=0
WITH_WHISPER=0
WHISPER_MODEL_CHOICE="large"
CHECK_ONLY=0

usage() {
  cat <<'EOF'
用法: ./setup.sh [选项]

选项:
  --with-xhs                 同时拉取并初始化第三方小红书备用通道 JoeanAmier/XHS-Downloader（GPL-3.0）
  --with-whisper             同时安装 Whisper 本地转写环境（macOS 自动 brew install whisper-cpp + 下载离线模型）
  --whisper-model <档位>     搭配 --with-whisper 指定模型：large（默认，turbo-q5_0 约 574MB）/ medium / small
  --all                      一键安装全部可选组件（等价 --with-xhs --with-whisper）
  --check                    仅检查本机依赖与环境状态，不执行任何安装
  -h, --help                 显示本帮助信息

环境变量（可选）:
  HF_ENDPOINT                自定义 HuggingFace 镜像地址（国内网络可设为 https://hf-mirror.com）
  WHISPER_MODELS_DIR         自定义 Whisper 模型存放目录（默认 ~/.local/share/whisper/models）

默认行为（不带参数）:
  1. 在 scripts/douyin_js/ 安装 Playwright（复用系统 Chrome，不额外下载 Chromium）
  2. 执行完整环境自检，提示可选组件（yt-dlp / whisper-cli / Pillow / TikHub 等）状态
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-xhs)
      WITH_XHS=1
      shift
      ;;
    --with-whisper)
      WITH_WHISPER=1
      shift
      ;;
    --whisper-model)
      if [[ $# -lt 2 ]]; then
        echo "错误: --whisper-model 需要参数（large / medium / small）" >&2
        exit 1
      fi
      WHISPER_MODEL_CHOICE="$2"
      shift 2
      ;;
    --all)
      WITH_XHS=1
      WITH_WHISPER=1
      shift
      ;;
    --check)
      CHECK_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "未知选项: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

ok()   { printf "  ✅ %s\n" "$1"; }
warn() { printf "  ⚠️  %s\n" "$1"; }
miss() { printf "  ❌ %s\n" "$1"; }

install_douyin_js() {
  echo "==> [基础] 安装抖音抓取依赖 (scripts/douyin_js)"
  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    miss "未找到 Node.js / npm，请先安装 Node.js >= 18（macOS: brew install node）"
    exit 1
  fi
  (
    cd "$JS_DIR"
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --no-audit --no-fund
  )
  ok "scripts/douyin_js 依赖就绪（复用系统 Chrome，未额外下载 Chromium）"
}

install_xhs_downloader() {
  echo "==> [可选] 安装第三方小红书备用通道 XHS-Downloader (GPL-3.0)"
  if ! command -v git >/dev/null 2>&1; then
    miss "未找到 git，无法拉取 JoeanAmier/XHS-Downloader"
    exit 1
  fi
  mkdir -p "$(dirname "$XHS_DIR")"
  if [[ ! -f "$XHS_DIR/main.py" ]]; then
    git clone --depth 1 https://github.com/JoeanAmier/XHS-Downloader.git "$XHS_DIR"
  else
    ok "检测到已存在 $XHS_DIR，跳过 clone"
  fi

  if command -v uv >/dev/null 2>&1; then
    (cd "$XHS_DIR" && uv sync --frozen --no-dev)
    ok "XHS-Downloader 虚拟环境已通过 uv 初始化完成"
  elif command -v python3 >/dev/null 2>&1; then
    warn "未检测到 uv，回退使用 python3 -m venv + pip 安装（建议安装 uv 以获得锁版本环境）"
    (
      cd "$XHS_DIR"
      python3 -m venv .venv
      .venv/bin/pip install --upgrade pip
      .venv/bin/pip install -r requirements.txt
    )
    ok "XHS-Downloader 虚拟环境已通过 venv/pip 初始化完成"
  else
    miss "未找到 uv 或 python3，无法初始化 XHS-Downloader 虚拟环境"
    exit 1
  fi
}

install_whisper() {
  echo "==> [可选] 安装 Whisper 本地语音转写环境"

  if command -v whisper-cli >/dev/null 2>&1; then
    ok "whisper-cli 已安装，跳过二进制安装"
  elif [[ "$(uname -s)" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
    echo "  -> 正在通过 Homebrew 安装 whisper-cpp ..."
    brew install whisper-cpp
    ok "whisper-cpp 安装完成"
  else
    warn "未找到 whisper-cli，且当前环境不可用 Homebrew 自动安装"
    echo "     请按系统方式安装 whisper.cpp（https://github.com/ggml-org/whisper.cpp），确保 whisper-cli 在 PATH 中。"
    echo "     下面继续为你下载离线模型文件 ..."
  fi

  local model_file=""
  case "$WHISPER_MODEL_CHOICE" in
    large|turbo) model_file="ggml-large-v3-turbo-q5_0.bin" ;;
    medium)      model_file="ggml-medium.bin" ;;
    small)       model_file="ggml-small.bin" ;;
    *)
      miss "不支持的 --whisper-model 档位: $WHISPER_MODEL_CHOICE（可选: large / medium / small）"
      exit 1
      ;;
  esac

  mkdir -p "$WHISPER_MODELS_DIR"
  local target="$WHISPER_MODELS_DIR/$model_file"
  local part="${target}.part"

  if [[ -f "$target" ]] && [[ "$(wc -c < "$target")" -gt 10485760 ]]; then
    ok "模型已存在，跳过下载: $target"
    return 0
  fi

  if ! command -v curl >/dev/null 2>&1; then
    miss "未找到 curl，无法下载 Whisper 模型"
    exit 1
  fi

  local primary_base="${HF_ENDPOINT:-https://huggingface.co}"
  primary_base="${primary_base%/}"
  local rel_path="ggerganov/whisper.cpp/resolve/main/${model_file}"

  echo "  -> 正在下载 Whisper 模型 ${model_file} 到 ${target} ..."
  if curl -fL --progress-bar --connect-timeout 15 --retry 3 -C - -o "$part" "${primary_base}/${rel_path}"; then
    mv -f "$part" "$target"
    ok "Whisper 模型下载完成: $target"
    return 0
  fi

  # 若未显式指定自定义镜像且官方源下载失败，自动回退国内 hf-mirror 镜像
  if [[ -z "${HF_ENDPOINT:-}" ]]; then
    warn "官方源下载失败，自动切换镜像源 https://hf-mirror.com 重试 ..."
    if curl -fL --progress-bar --connect-timeout 15 --retry 3 -C - -o "$part" "https://hf-mirror.com/${rel_path}"; then
      mv -f "$part" "$target"
      ok "Whisper 模型已通过镜像源下载完成: $target"
      return 0
    fi
  fi

  miss "模型下载失败（未完成的临时文件保留在 $part，重新运行可断点续传；国内网络可指定 HF_ENDPOINT=https://hf-mirror.com）"
  exit 1
}

check_env() {
  echo ""
  echo "==> 环境自检（baize-media-download）"

  echo ""
  echo "[基础必选]"
  if command -v python3 >/dev/null 2>&1; then
    ok "python3: $(python3 --version 2>&1)"
  else
    miss "缺少 python3（建议 Python >= 3.10）"
  fi

  if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
    ok "ffmpeg & ffprobe: $(ffmpeg -version 2>&1 | head -n 1)"
  else
    miss "缺少 ffmpeg / ffprobe（macOS: brew install ffmpeg）"
  fi

  if command -v curl >/dev/null 2>&1; then
    ok "curl: 已安装"
  else
    miss "缺少 curl"
  fi

  if command -v git >/dev/null 2>&1; then
    ok "git: $(git --version 2>&1)"
  else
    warn "缺少 git（运行 ./setup.sh --with-xhs 拉取 XHS-Downloader 时需要）"
  fi

  echo ""
  echo "[抖音下载通道]"
  if command -v node >/dev/null 2>&1; then
    ok "node: $(node -v)"
  else
    warn "缺少 node（抖音免费通道 1 需要 Node.js >= 18）"
  fi

  if [[ -d "$JS_DIR/node_modules/playwright" ]]; then
    ok "douyin_js playwright: 已安装"
  else
    warn "douyin_js playwright 未安装（运行 ./setup.sh 安装）"
  fi

  if [[ -d "/Applications/Google Chrome.app" ]] || command -v google-chrome >/dev/null 2>&1 || command -v chromium >/dev/null 2>&1; then
    ok "系统 Chrome / Chromium: 已检测到"
  else
    warn "未检测到系统 Google Chrome（douyin_js 通道 1 依赖系统 Chrome）"
  fi

  if command -v agent-browser >/dev/null 2>&1; then
    ok "agent-browser: 已安装（抖音通道 2 & 博主主页批量可用）"
  else
    warn "未安装 agent-browser（可选：抖音单条降级抓流与博主主页批量需要它）"
  fi

  echo ""
  echo "[小红书下载通道]"
  if command -v yt-dlp >/dev/null 2>&1; then
    ok "yt-dlp: $(yt-dlp --version 2>&1)（小红书通道 1 可用）"
  else
    warn "未安装 yt-dlp（小红书通道 1 需要它，macOS: brew install yt-dlp）"
  fi

  if [[ -f "$XHS_DIR/main.py" ]] && [[ -x "$XHS_DIR/.venv/bin/python" ]]; then
    ok "XHS-Downloader: 已安装（小红书免 Cookie 备用通道 2 可用）"
  else
    warn "未安装 XHS-Downloader（可选：运行 ./setup.sh --with-xhs 启用小红书免 Cookie 备用通道）"
  fi

  echo ""
  echo "[后处理：Whisper 转写 / 故事板 / TikHub 兜底]"
  if command -v whisper-cli >/dev/null 2>&1; then
    ok "whisper-cli: 已安装"
  else
    warn "未安装 whisper-cli（如需 --transcribe / --ingest，运行 ./setup.sh --with-whisper 一键配置）"
  fi

  MODEL_FOUND=""
  for m in \
    "${WHISPER_MODEL_PATH:-}" \
    "$WHISPER_MODELS_DIR/ggml-large-v3-turbo-q5_0.bin" \
    "$WHISPER_MODELS_DIR/ggml-medium.bin" \
    "$WHISPER_MODELS_DIR/ggml-small.bin"; do
    if [[ -n "$m" && -f "$m" ]]; then
      MODEL_FOUND="$m"
      break
    fi
  done
  if [[ -n "$MODEL_FOUND" ]]; then
    ok "Whisper 模型: $MODEL_FOUND"
  else
    warn "未找到 Whisper 模型（运行 ./setup.sh --with-whisper 自动下载到 $WHISPER_MODELS_DIR）"
  fi

  if python3 -c "import PIL" >/dev/null 2>&1 || /usr/bin/python3 -c "import PIL" >/dev/null 2>&1; then
    ok "Pillow (PIL): 已检测到（故事板支持中文标题与时间戳标签）"
  else
    warn "未检测到 Pillow（仍会自动降级为纯 ffmpeg 拼图；装 pip install Pillow 可获得带时间戳故事板）"
  fi

  HAS_TIKHUB=0
  if [[ -n "${TIKHUB_API_KEY:-}" || -n "${TIKHUB_API_TOKEN:-}" ]]; then
    HAS_TIKHUB=1
  else
    for kf in \
      "$HOME/.config/baize-media-download/keys.env" \
      "$HOME/.config/media-download/keys.env" \
      "$HOME/.config/creator/keys.env"; do
      if [[ -f "$kf" ]] && grep -Eq '^\s*(export\s+)?TIKHUB_API_KEY\s*=\s*.+' "$kf"; then
        HAS_TIKHUB=1
        break
      fi
    done
  fi
  if [[ "$HAS_TIKHUB" -eq 1 ]]; then
    ok "TIKHUB_API_KEY: 已配置（可选末级兜底可用；命令行加 --no-paid-fallback 可随时禁用）"
  else
    warn "未配置 TIKHUB_API_KEY（纯免费通道完全不受影响；仅小红书无 xsec_token 纯裸链或风控兜底时需要）"
  fi
}

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  check_env
  exit 0
fi

install_douyin_js
if [[ "$WITH_XHS" -eq 1 ]]; then
  install_xhs_downloader
else
  echo "==> [跳过] 可选 XHS-Downloader（需要小红书免 Cookie 备用通道时可运行 ./setup.sh --with-xhs）"
fi
if [[ "$WITH_WHISPER" -eq 1 ]]; then
  install_whisper
else
  echo "==> [跳过] 可选 Whisper 本地转写模型（需要 --transcribe / --ingest 时可运行 ./setup.sh --with-whisper）"
fi
check_env
