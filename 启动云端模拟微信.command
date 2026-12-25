#!/bin/zsh
cd "${0:A:h}"
[[ -f ~/.zshrc ]] && source ~/.zshrc 2>/dev/null || true
if [[ ! -x .venv/bin/python ]]; then
  echo "请先按 README 安装 Python 3.11 和 requirements-agent.txt"
  read -k 1 "?按任意键关闭…"
  exit 1
fi
echo '云端模拟模式 · 按 .env 中的 AGENT_PROVIDER（默认通义千问 Qwen）运行，仅请使用合成消息，会产生模型用量。'
.venv/bin/python run_agent.py sim --windows --llm "$@"
status=$?
if [[ $status -ne 0 ]]; then
  echo ""
  echo "启动未完成（退出码 $status），请检查上方提示。"
  read -k 1 "?按任意键关闭…"
  exit $status
fi
