"""只读学习通本学期作业和考试列表。只开自己的 Yab 标签，不进题目或操作登录。"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import select
import subprocess
import time
from contextlib import contextmanager

import xlys

HOME = "https://i.chaoxing.com/base"
LINK = re.compile(r'^\s*(\w+) link href=/courselist/opencoursenewfy(?:\?|\s|$).*$', re.M)
TERM = re.compile(r'当前展示的是\s*(\d{4}-\d{4}第[一二三]学期)')
TABS = ("作业", "考试")


class Gap(Exception):
    pass


@contextmanager
def browser():
    exe = xlys.find_tool("yab") or "yab"
    with subprocess.Popen([exe, "mcp"], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        seq = 0

        def rpc(method, params, notify=False):
            nonlocal seq
            seq += 1
            data = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                data["id"] = seq
            print(json.dumps(data), file=proc.stdin, flush=True)
            if notify:
                return
            until = time.monotonic() + 45
            while time.monotonic() < until and select.select([proc.stdout], [], [], max(0, until - time.monotonic()))[0]:
                line = proc.stdout.readline()
                if not line:
                    break
                reply = json.loads(line)
                if reply.get("id") == seq:
                    if "error" in reply:
                        break
                    return reply["result"]
            raise Gap("Yab 未返回列表，请检查浏览器是否在线")

        def call(name, **kwargs):
            r = rpc("tools/call", dict(name=name, arguments=kwargs))
            if r.get("isError"):
                raise Gap("Yab 未能读取页面")
            if name == "screenshot":
                return next((c["data"] for c in r["content"] if c["type"] == "image"), "")
            return r["content"][0]["text"]

        try:
            rpc("initialize", dict(protocolVersion="2024-11-05", capabilities={},
                                   clientInfo={"name": "xlys-read", "version": "1.0"}))
            rpc("notifications/initialized", {}, True)
            yield call
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.terminate()  # 只回收本次创建的标准输入输出客户端


@contextmanager
def own_tab(call, response, prefix):
    m = re.search(prefix + r"([a-f0-9-]{8,36})\b", response)
    if not m:
        raise Gap("打开课程失败")
    try:
        yield m[1]
    finally:
        call("close", tab=m[1])


def wait_page(call, tab, pattern):
    for attempt in range(14):
        if attempt:
            time.sleep(.65)
        page = call("snapshot", tab=tab, interactive=False)
        if "用户登录" in page[:100] or "扫码登录" in page:
            raise Gap("请在 Yab 登录学习通后重读")
        if re.search(pattern, page):
            return page
    raise Gap("列表未加载或页面布局有变化")


def courses(page, names):
    header = page.split("iframe")[0]
    if not any(f'listitem "{n}"' in header for n in names if n and not n.startswith("说话人")):
        raise Gap("学习通登录人未核实")
    term = TERM.search(page)
    links = list(LINK.finditer(page))
    if not term or not links or "我学的课" not in page:
        raise Gap("未识别学期或课程")
    result = []
    for idx, match in enumerate(links):
        block = page[match.end():links[idx + 1].start() if idx + 1 < len(links) else len(page)]
        texts = re.findall(r'^\s*text "([^"]+)"', block, re.M)
        title = next((t for t in texts if not re.search(r'学习进度|%|教师姓名|课程编号', t)), None)
        if not title or not any("教师姓名" in t for t in texts):
            raise Gap("课程卡片不完整")
        result.append((match[1], title))
    if len(set(title for _, title in result)) != len(result):
        raise Gap("同名课程需要核对班级")
    return term[1], result


def entries(page, kind):
    frame = page.partition("iframe")[2]
    if "(mooc1.chaoxing.com)" not in frame or re.search(r"下一页|加载更多|truncated|省略了", page):
        raise Gap("列表不完整")
    if re.search("暂无(?:相关)?" + kind, frame):
        return []
    if kind + "列表" not in frame:
        raise Gap("未看到列表标题")
    rows = []
    for label in re.findall(r'^\s*\w+ link "([^"]+)"', frame, re.M):
        if label in ("智能分析", "查看"):
            continue
        parts = re.split(r"\s*[;；]\s*", label)
        if len(parts) < 2 or not parts[0] or not parts[-1]:
            raise Gap("状态待核实")
        rows.append({"title": parts[0][:120], "status": parts[-1][:50], "detail": " ".join(parts[1:-1])[:100]})
    if not rows or len(set(i["title"] for i in rows)) != len(rows):
        raise Gap("缺少可核对的明细")
    return rows


# 空作业页的「暂无作业」未出现在跨站框架的无障碍树里。只用本机 Vision 验这一句话。
EMPTY_CHECK = """
import Foundation
import Vision
let image = FileHandle.standardInput.readDataToEndOfFile()
let request = VNRecognizeTextRequest()
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false
try VNImageRequestHandler(data: image).perform([request])
let labels = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
print(labels.contains { $0.replacingOccurrences(of: " ", with: "") == "暂无作业" } ? "empty" : "unknown")
"""


def verify_empty(call, tab, page):
    frame = page.partition("iframe")[2]
    if ("mooc1.chaoxing.com)" not in frame or "提交的作业将经过" not in frame
            or "作业列表" in frame or ' link "' in frame):
        return False
    try:
        image = base64.b64decode(call("screenshot", tab=tab), validate=True)
        if not image:
            return False
        check = subprocess.run(["/usr/bin/swift", "-e", EMPTY_CHECK], input=image,
                               capture_output=True, timeout=20)
        return check.returncode == 0 and check.stdout.strip() == b"empty"
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def scan(call, cfg, out):
    opts = cfg.get("xxt") or {}
    opening = call("open", url=HOME, **({"space": opts["space"]} if opts.get("space") else {}))
    with own_tab(call, opening, r"^tab: ") as root:
        home = wait_page(call, root, r"教师姓名")
        term, cards = courses(home, cfg.get("me_names") or [])
        out["term"] = term
        expected = opts.get("course_counts", {}).get(term)
        if (expected and len(cards) < expected) or re.search(r"下一页|加载更多|truncated|省略了", home):
            out["gaps"].append("课程列表可能未读全")
        for ref, title in cards:
            found = {}
            out["courses"][title] = found
            try:
                with own_tab(call, call("click", tab=root, ref=ref), r"new tab: ") as tab:
                    page = wait_page(call, tab, r'link "作业"')
                    if title not in page.split("iframe")[0]:
                        raise Gap("课程名称不符")
                    for kind in TABS:
                        nav = re.search(r'^\s*(e\d+) link "' + kind + r'"\s*$', page.split("iframe")[0], re.M)
                        if not nav:
                            out["gaps"].append(f"{title}的{kind}入口未找到")
                            continue
                        call("click", tab=tab, ref=nav[1])
                        try:
                            if kind == "作业":
                                page = wait_page(call, tab, "暂无作业|作业列表|提交的作业将经过")
                                if "作业列表" not in page and "暂无作业" not in page:
                                    time.sleep(1)
                                    page = call("snapshot", tab=tab, interactive=False)
                            else:
                                page = wait_page(call, tab, "暂无考试|考试列表")
                            if kind == "作业" and verify_empty(call, tab, page):
                                rows = []
                            else:
                                rows = entries(page, kind)
                            for item in rows:
                                item["ref"] = "·".join((term, title, kind, item["title"]))
                            found[kind] = rows
                        except Gap as e:
                            out["gaps"].append(f"{title}的{kind}未核实，{e}")
            except Gap as e:
                out["gaps"].append(f"{title}未读完，{e}")


def collect(cfg):
    out = dict(scanned=xlys.iso(), term="", courses={}, gaps=[])
    try:
        with browser() as call:
            scan(call, cfg, out)
    except Gap as e:
        out["gaps"].append(str(e))
    except (OSError, KeyError, IndexError, TypeError, ValueError, subprocess.SubprocessError):
        out["gaps"].append("Yab 读取学习通失败，请核对浏览器和登录状态")
    lists = sum(len(c) for c in out["courses"].values())
    count = sum(len(v) for c in out["courses"].values() for v in c.values())
    out["state"] = "fail" if not lists else "warn" if out["gaps"] else "ok"
    out["scan_id"] = hashlib.sha256(json.dumps([out["term"], out["courses"], out["gaps"]],
                                                sort_keys=True).encode()).hexdigest()[:16]
    xlys.write_json(xlys.path("raw", "xxt", "latest.json"), out)
    return xlys.scanlog_row("xxt", out["scanned"], out["state"], range_=out["term"],
                            read=f"{len(out['courses'])} 门课，核实 {lists} 个列表", found=count,
                            note="。".join(out["gaps"][:3]) or "已读本学期可见课程的作业与考试列表")
