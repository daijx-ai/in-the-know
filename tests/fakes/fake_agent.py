#!/usr/bin/env python3
"""fake 派单运行器：只记下“本来会怎么启动”，不启动任何 Agent。

argv[1] 是 JSON：{"runner": "orca"|"claude", "argv": [...真实命令...], "cwd": "..."}
FAKE_AGENT_LOG：追加一行调用记录；FAKE_AGENT_FAIL=1：模拟启动失败。
"""
import json, os, sys

spec = json.loads(sys.argv[1])
log = os.environ.get("FAKE_AGENT_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(spec, ensure_ascii=False) + "\n")
if os.environ.get("FAKE_AGENT_FAIL"):
    print("fake: launch refused", file=sys.stderr)
    sys.exit(3)
print(json.dumps({"ok": True, "result": {"terminal": {"handle": "fake-term-1"}, "outcome": {"kind": "chat"}}}))
