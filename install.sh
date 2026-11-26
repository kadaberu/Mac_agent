#!/bin/zsh
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" == *":${HOME}/.local/bin:"* ]]; then
  BIN="${HOME}/.local/bin"
else
  BIN="${HOME}/bin"
  mkdir -p "${BIN}"
fi

INSTALL_DIR="${HOME}/.local/share/qwen-agent"
mkdir -p "${INSTALL_DIR}"

# 同步安装核心入口、模块化包和离线依赖到 ~/.local/share/qwen-agent
cp "${SRC_DIR}/agent.py" "${INSTALL_DIR}/agent.py"
chmod +x "${INSTALL_DIR}/agent.py"

rm -rf "${INSTALL_DIR}/qwen_agent"
cp -R "${SRC_DIR}/qwen_agent" "${INSTALL_DIR}/qwen_agent"

if [ -d "${SRC_DIR}/vendor" ]; then
  rm -rf "${INSTALL_DIR}/vendor"
  cp -R "${SRC_DIR}/vendor" "${INSTALL_DIR}/vendor"
fi

# 清理旧版本散落在 BIN 里的 vendor 目录（如有）
rm -rf "${BIN}/vendor" "${BIN}/qwen_agent"

# 安装可执行命令软链接到 BIN
ln -sf "${INSTALL_DIR}/agent.py" "${BIN}/qwen-agent"
ln -sf "${INSTALL_DIR}/agent.py" "${BIN}/agent"
cp "${SRC_DIR}/run-agent" "${BIN}/run"
chmod +x "${BIN}/run"

echo "✅ Installed modular qwen-agent:"
echo "   Package : ${INSTALL_DIR}"
echo "   Commands: ${BIN}/agent, ${BIN}/qwen-agent, ${BIN}/run"
echo "Usage: agent  (interactive mode)"
echo "       agent \"帮我检索一下 Python 官网并总结要点\""
