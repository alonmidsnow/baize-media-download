#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 补齐 macOS / Linux 常见 PATH（防止 GUI Agent 或精简 shell 找不到 brew/python3/node）
for p in "$ROOT_DIR/.venv/bin" "$HOME/.local/bin" "/opt/homebrew/bin" "/usr/local/bin"; do
  if [[ -d "$p" ]] && [[ ":$PATH:" != *":$p:"* ]]; then
    export PATH="$p:$PATH"
  fi
done

usage() {
  cat <<'EOF'
用法: ./setup.sh [选项]

一键补齐软件依赖、本地 Whisper 转写模型与本地知识库（小白零基础可直接运行 ./setup.sh --all）:

选项:
  --all                      【小白推荐】一键配齐：基础软件 + 抖音抓取 + 小红书备用通道 + Whisper 本地转写 + 知识库自建
  --with-whisper             同时安装 Whisper 本地转写环境（macOS 用 whisper-cpp + 模型镜像兜底；Linux/无 brew 自动装 faster-whisper）
  --whisper-model <档位>     搭配 --with-whisper 指定模型：large（默认，turbo-q5_0 约 574MB）/ medium / small
  --with-xhs                 同时拉取并初始化第三方小红书备用通道 JoeanAmier/XHS-Downloader（GPL-3.0）
  --init-kb                  仅自建/初始化本地知识库目录与索引（不改动软件）
  --vault-root <路径>        指定或自建自定义知识库根目录（默认自动探测已有 Obsidian Vault 或 ~/Documents/Obsidian Vault）
  --no-kb                    本次跳过知识库自动初始化
  --check                    仅只读体检本机依赖与知识库状态，不执行任何安装
  --json                     以结构化 JSON 输出体检结果（搭配 --check 使用）
  -h, --help                 显示本帮助信息

环境变量（可选）:
  HF_ENDPOINT                自定义 HuggingFace 镜像地址（国内网络可设为 https://hf-mirror.com，默认失败会自动回退）
  WHISPER_MODELS_DIR         自定义 Whisper 模型存放目录（默认 ~/.local/share/whisper/models）
  MEDIA_DOWNLOAD_VAULT_ROOT  自定义知识库根目录
EOF
}

for arg in "$@"; do
  if [[ "$arg" == "-h" || "$arg" == "--help" ]]; then
    usage
    exit 0
  fi
done

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ 未检测到 python3。" >&2
  if [[ "$(uname -s)" == "Darwin" ]]; then
    if command -v brew >/dev/null 2>&1; then
      echo "  -> 正在通过 Homebrew 安装 python3 ..." >&2
      brew install python
    else
      echo "  请先在终端运行 xcode-select --install 或从 https://www.python.org/downloads/ 安装 Python 3.10+" >&2
      exit 1
    fi
  else
    echo "  请先安装 Python 3.10+（例如 Ubuntu/Debian: sudo apt-get install -y python3 python3-venv）" >&2
    exit 1
  fi
fi

exec python3 "$ROOT_DIR/scripts/bootstrap.py" "$@"
