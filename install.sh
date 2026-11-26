#!/bin/zsh
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" == *":${HOME}/.local/bin:"* ]]; then
  BIN="${HOME}/.local/bin"
else
  BIN="${HOME}/bin"
  mkdir -p "${BIN}"
fi

INSTALL_DIR="${HOME}/.local/share/agent"
mkdir -p "${INSTALL_DIR}"

# Sync entry point, modular `agent/` package, and vendored dependencies
cp "${SRC_DIR}/agent.py" "${INSTALL_DIR}/agent.py"
chmod +x "${INSTALL_DIR}/agent.py"

rm -rf "${INSTALL_DIR}/agent" "${INSTALL_DIR}/qwen_agent"
cp -R "${SRC_DIR}/agent" "${INSTALL_DIR}/agent"

if [ -d "${SRC_DIR}/vendor" ]; then
  rm -rf "${INSTALL_DIR}/vendor"
  cp -R "${SRC_DIR}/vendor" "${INSTALL_DIR}/vendor"
fi

# Clean up legacy qwen-agent install paths if present
rm -rf "${HOME}/.local/share/qwen-agent" "${BIN}/vendor" "${BIN}/qwen_agent" "${BIN}/qwen-agent"

# Install executable commands into BIN
ln -sf "${INSTALL_DIR}/agent.py" "${BIN}/agent"
cp "${SRC_DIR}/run-agent" "${BIN}/run"
chmod +x "${BIN}/run"

echo "✅ Installed modular Mac Agent:"
echo "   Package : ${INSTALL_DIR}"
echo "   Commands: ${BIN}/agent, ${BIN}/run"
echo "Usage: agent  (interactive mode)"
echo "       agent \"search Python official docs and summarize\""
