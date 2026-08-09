#!/bin/zsh
set -e

if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" == *":${HOME}/.local/bin:"* ]]; then
  BIN="${HOME}/.local/bin"
else
  BIN="${HOME}/bin"
  mkdir -p "${BIN}"
fi

cp "$(dirname "$0")/agent.py" "${BIN}/qwen-agent"
chmod +x "${BIN}/qwen-agent"
cp "$(dirname "$0")/agent.py" "${BIN}/agent"
chmod +x "${BIN}/agent"
if [ -d "$(dirname "$0")/vendor" ]; then
  rm -rf "${BIN}/vendor"
  cp -R "$(dirname "$0")/vendor" "${BIN}/vendor"
fi
cp "$(dirname "$0")/run-agent" "${BIN}/run"
chmod +x "${BIN}/run"

echo "✅ Installed:"
echo "   ${BIN}/qwen-agent"
echo "   ${BIN}/agent  (launch command)"
echo "   ${BIN}/run"
echo "Usage: agent  (interactive mode)"
echo "       agent \"把 docs 里的 .md 移到 归档/\""
echo "'run agent' still works (remove: rm ${BIN}/run)"
