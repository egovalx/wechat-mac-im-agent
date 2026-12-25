#!/bin/zsh
cd "${0:A:h}"
[[ -f ~/.zshrc ]] && source ~/.zshrc 2>/dev/null || true
if [[ ! -x .venv/bin/python ]]; then
  echo "请先按 README 安装 Python 3.11 和 requirements-agent.txt"
  read -k 1 "?按任意键关闭…"
  exit 1
fi
echo '真机镜像模拟 · 按 .env 中的 AGENT_PROVIDER（默认通义千问 Qwen）运行；默认只读零风控，可在控制台切换真机发送。'
.venv/bin/python run_agent.py mirror --windows --llm "$@"
status=$?
if [[ $status -ne 0 ]]; then
  echo ""
  echo "启动未完成（退出码 $status），请检查上方提示。"
  read -k 1 "?按任意键关闭…"
  exit $status
fi
