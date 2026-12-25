#!/bin/zsh
set -e
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  echo "请先按 README 安装 Python 3.11 和 requirements-agent.txt"
  exit 1
fi
echo 'MiniMax 云端模拟 · 仅请使用合成消息，运行会产生模型用量。'
exec .venv/bin/python run_agent.py sim --windows --llm --provider minimax
