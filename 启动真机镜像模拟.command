#!/bin/zsh
set -e
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  echo "请先按 README 安装 Python 3.11 和 requirements-agent.txt"
  exit 1
fi
echo '真机镜像模拟 · 只读同步真实微信，所有自动回复仅落在模拟微信窗口（零风控）。'
exec .venv/bin/python run_agent.py mirror --windows --llm --provider minimax
