#!/bin/zsh
# 双击：服务没起就起（后台常驻，关掉这个终端窗口也不影响），然后用默认浏览器打开。
cd "$(dirname "$0")"
DATA="$HOME/Library/Application Support/心里有数"
mkdir -p "$DATA" && chmod 700 "$DATA"
PORT=$(python3 -c "import sys;sys.path.insert(0,'scripts');import xlys;print(xlys.load_config().get('port',47817))")
URL="http://127.0.0.1:$PORT/"
if ! curl -fs -m 2 "${URL}api/health" >/dev/null; then
  nohup python3 scripts/serve.py >>"$DATA/serve.log" 2>&1 &
  for i in {1..30}; do curl -fs -m 1 "${URL}api/health" >/dev/null && break; sleep 0.3; done
fi
if curl -fs -m 2 "${URL}api/health" >/dev/null; then
  open "$URL"
  echo "心里有数已打开：$URL（这个窗口可以关掉）"
else
  echo "服务没能启动，看日志：$DATA/serve.log"; tail -20 "$DATA/serve.log"
fi
