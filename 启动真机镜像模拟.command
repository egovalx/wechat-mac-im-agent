#!/bin/zsh
cd "${0:A:h}"
[[ -f ~/.zshrc ]] && source ~/.zshrc 2>/dev/null || true
if [[ ! -x .venv/bin/python ]]; then
  echo "请先按 README 安装 Python 3.11 和 requirements-agent.txt"
  read -k 1 "?按任意键关闭…"
  exit 1
fi
echo '真机镜像模拟 · 只读同步真实微信，所有自动回复仅落在模拟微信窗口（零风控）。'
.venv/bin/python run_agent.py mirror --windows --llm --provider minimax
status=$?
if [[ $status -ne 0 ]]; then
  echo ""
  echo "启动未完成（退出码 $status），请检查上方提示。"
  read -k 1 "?按任意键关闭…"
  exit $status
fi
