#!/usr/bin/env python3
"""合成的 lark-cli：只回答 minutes +search / +detail，数据来自 FAKE_LARK_DATA（JSON）。
FAKE_LARK_FAIL=1 时返回失败；每次调用记录到 FAKE_LARK_DATA 同目录的 calls.jsonl。
要求调用带 --as user --account personal，否则报错（核对身份边界）。"""
import json, os, sys
data = json.load(open(os.environ["FAKE_LARK_DATA"]))
calls = os.path.join(os.path.dirname(os.environ["FAKE_LARK_DATA"]), "calls.jsonl")
open(calls, "a").write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\n")
a = sys.argv[1:]
def arg(k):
    return a[a.index(k) + 1] if k in a else None
if arg("--as") != "user" or arg("--account") != "personal":
    print(json.dumps({"ok": False, "error": {"message": "必须 --as user --account personal"}})); sys.exit(1)
if os.environ.get("FAKE_LARK_FAIL"):
    print(json.dumps({"ok": False, "error": {"message": "fake 授权过期"}})); sys.exit(1)
if a[:2] == ["minutes", "+search"]:
    import datetime as dt
    start = dt.datetime.fromisoformat(arg("--start")).replace(tzinfo=None)
    end = dt.datetime.fromisoformat(arg("--end")).replace(tzinfo=None)
    # 两端都包含，跨窗边界会重复。最多返回 50 段，末页仍带 token。
    matches = [m for m in data["minutes"] if start <= dt.datetime.fromisoformat(m["start"].replace(".", "-")) <= end][:50]
    offset, size = int(arg("--page-token") or 0), int(arg("--page-size"))
    page = matches[offset:offset+size]
    print(json.dumps({"ok": True, "data": {"has_more": offset+size < len(matches), "page_token": str(offset+size), "items": [
        {"token": m["token"], "display_info": m["title"] + "\n关键词", "meta_data": {"description": f"所有者: 小明 开始时间: {m['start']} 时长: 1 分"}} for m in page]}}, ensure_ascii=False))
elif a[:2] == ["minutes", "+detail"]:
    toks = arg("--minute-tokens").split(",")
    print(json.dumps({"ok": True, "data": {"minutes": [
        {"minute_token": m["token"], "title": m["title"], "artifacts": {"todos": [{"content": t} for t in m["todos"]]}} for m in data["minutes"] if m["token"] in toks]}}, ensure_ascii=False))
else:
    print(json.dumps({"ok": False, "error": {"message": "unsupported"}})); sys.exit(1)
