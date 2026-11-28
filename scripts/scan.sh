#!/bin/zsh
# 一次完整扫描入口：collect → 等待 AI 抽取产物（可选）→ merge
# 用法：scripts/scan.sh            只跑确定性来源并合并
#       scripts/scan.sh --wait 20  合并前最多等 20 分钟，直到出现比本次 collect 更新的 AI 候选文件
set -e
cd "$(dirname "$0")/.."
DATA="${XLYS_DATA_DIR:-$HOME/Library/Application Support/心里有数}"
python3 scripts/collect.py
if [[ "$1" == "--wait" ]]; then
  mins=${2:-20}; start=$(date +%s)
  marker=$(ls -t "$DATA"/candidates/*-collect.json | head -1)
  while (( $(date +%s) - start < mins * 60 )); do
    newer=$(find "$DATA/candidates" -name '*.json' ! -name '*-collect.json' -newer "$marker" | head -1)
    [[ -n "$newer" ]] && break
    sleep 20
  done
  [[ -z "$newer" ]] && echo "等了 $mins 分钟，没有新的 AI 候选；先合并确定性来源"
fi
python3 scripts/merge.py
