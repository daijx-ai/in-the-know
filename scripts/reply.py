#!/usr/bin/env python3
"""心里有数 · 在飞书／微信里回早间推送：“1 完成”“2 不用做”“3 周末”“2 按默认”。

消息机器人（例如 Hermes）收到本人这类回复时调用：python3 scripts/reply.py "<本人原话>"，把输出原样回给他。
编号对的是最近一次早间推送（$DATA/push-latest.json，36 小时内有效）。
- 完成 / 做完了 / 搞定 → 记为完成；不用做 / 不做了 → 记为不用做。都能在菜单栏撤销。
- 改期：今晚 / 明天 / 周末 / 下周 / 12.2、12-2、12月2日 → 排进朝夕那一天（brief.act reschedule），
  提醒由朝夕发。2026-11-25 起“明天”也写朝夕，不再只改心里有数自己的日期。
- 按默认 / 同意 / 可以（只对“拍板”那几件）→ 在待决清单（config.json 的 assistant.decisions）末尾“本人已答、待执行”里记一行，
  同时在心里有数里记为完成。只记答复，不替他执行默认做法：执行由下一个接手待决清单的 Agent 做。
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import brief  # noqa: E402
import xlys  # noqa: E402

VERBS = [("done", r"完成|做完了?|搞定了?|好了|已[发交办]"), ("skip", r"不用做了?|不做了?|算了|跳过"),
         ("tonight", r"今晚(再说)?|今天晚上"), ("tomorrow", r"明天(再说)?|推到明天"), ("weekend", r"(本|这)?周末(再说)?"),
         ("nextmon", r"下周(一|再说)?"), ("date", r"\d{1,2}\s*(?:[.\-/]|月)\s*\d{1,2}(?!\d)\s*[日号]?"),
         ("ai", r"交给\s*AI|交给\s*ai|让\s*AI\s*做"), ("default", r"按默认|同意|可以|就按你说的")]
RESCHEDULE = ("tonight", "tomorrow", "weekend", "nextmon", "date")
PAT = re.compile(r"((?:\d+\s*[,，、和及 ]\s*)*\d+)(?!\d)\s*(?:号|件)?\s*(" + "|".join(v for _, v in VERBS) + r")")


def parse(text: str) -> list:
    """→ [(编号, 动作, 附带)]；改期的附带是 brief.act 的 body（when / date）。"""
    out = []
    for m in PAT.finditer(text):
        nums = [int(n) for n in re.findall(r"\d+", m.group(1))]
        word = m.group(2)
        verb = next(k for k, v in VERBS if re.fullmatch(v, word))
        extra = None
        if verb in RESCHEDULE:
            extra = {"when": verb}
            if verb == "date":
                mo, d = (int(x) for x in re.findall(r"\d+", word))
                extra["date"] = _date_of(mo, d)
                if not extra["date"]:
                    nums = []   # 不是一个真实日期（比如 13.40）：当没看懂
            verb = "reschedule"
        out += [(n, verb, extra) for n in nums]
    return out


def _date_of(month: int, day: int) -> str | None:
    """“12.2”→ 今年 12/2；已经过了就是明年（11 月底说“1.5”指的是明年 1 月）。"""
    today = xlys.now().date()
    for y in (today.year, today.year + 1):
        try:
            d = dt.date(y, month, day)
        except ValueError:
            return None
        if d >= today:
            return d.isoformat()
    return None


def record_decision(title: str, iid: str, text: str) -> str:
    ref = (app.all_items(app.load_ledger(), app.load_state()).get(iid) or {}).get("source_ref") or ""
    m = re.search(r"第\s*(\d+)\s*项", ref)
    no = f"第 {m.group(1)} 项" if m else f"“{title[:20]}”"
    line = f"- {xlys.now():%Y-%m-%d %H:%M} {no}：本人在消息里答“{text.strip()[:40]}”（按清单里写的默认做法）。待接单的 Agent 执行、回读后挪进“已定”。\n"
    cfg_path = os.environ.get("XLYS_DECISIONS") or (xlys.load_config().get("assistant") or {}).get("decisions")
    if not cfg_path or not Path(cfg_path).is_file():
        return no  # 没配待决清单：只在心里有数里记完成
    path = Path(cfg_path)
    t = path.read_text(encoding="utf-8").rstrip("\n") + "\n"
    if "## 本人已答、待执行" not in t:
        t += "\n## 本人已答、待执行\n\n"
    path.write_text(t + line, encoding="utf-8")
    return no


INBOUND_SOURCES = ("feishu", "weixin")
INBOUND_WINDOW = 15 * 60  # 秒


def from_real_inbound(text: str) -> bool:
    """这句话必须是本人刚在飞书或微信里发来的：消息机器人的会话库里，15 分钟内要有一条来自这两个通道的本人消息含这句话。

    起因：2026-12-02 22:36，一个定时任务里的模型自己写出一句“2 按默认”并调用了本脚本，
    一件要本人决定的事被记成“本人已答”并从清单里消失。定时任务、测试和其他 Agent 的会话都不在这两个通道里。
    """
    want = re.sub(r"\s+", "", text or "")
    db = Path(os.environ.get("XLYS_HERMES_DB") or Path.home() / ".hermes" / "state.db")
    if not want or not db.is_file():
        return False
    until = xlys.now().timestamp() + 60
    since = until - 60 - INBOUND_WINDOW
    try:
        con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return False
    try:
        rows = con.execute(
            "select m.content from messages m join sessions s on s.id = m.session_id "
            "where m.role = 'user' and s.source in (?, ?) and m.timestamp between ? and ? order by m.timestamp desc limit 50",
            (*INBOUND_SOURCES, since, until)).fetchall()
    except sqlite3.Error:
        return False
    finally:
        con.close()
    return any(want in re.sub(r"\s+", "", c or "") for (c,) in rows)


def main(argv=None) -> int:
    text = " ".join(sys.argv[1:] if argv is None else argv)
    pairs = parse(text)
    if not pairs:
        print("没看懂要结哪件。回“1 完成”“2 不用做”“3 周末”“3 12.2”这样的格式。")
        return 2
    if not from_real_inbound(text):
        print("没有记录：最近 15 分钟里，飞书和微信都没有收到本人发来的这句话。只有本人直接回复才会记。")
        return 3
    last = xlys.read_json(xlys.path("push-latest.json")) or {}
    at = xlys.parse_time(last.get("at"))
    if not at or xlys.now() - at > dt.timedelta(hours=36):
        print("找不到最近一次早间推送，编号对不上。请在电脑菜单栏里点。")
        return 2
    rows = {r["n"]: r for r in last.get("items", [])}
    out = []
    for n, verb, extra in pairs:
        r = rows.get(n)
        if not r:
            out.append(f"{n}：今早推送里没有这一号")
            continue
        try:
            if verb == "ai":
                import dispatch  # noqa: PLC0415
                dispatch.start(r["id"], "本人在飞书里回复让你做")
                out.append(f"{n}. {r['title'][:24]}：已交给 AI，做好了草稿会出现在菜单栏")
                continue
            if verb == "default":
                if not r.get("say"):
                    out.append(f"{n}. {r['title'][:20]}：这件不是拍板的事，“按默认”不适用，回“{n} 完成”试试")
                    continue
                no = record_decision(r["title"], r["id"], text)
                brief.act(r["id"], "done")
                out.append(f"{n}. 已记下你对{no}的答复（按默认），交给下一个处理待决清单的 Agent 执行")
            elif verb == "reschedule":
                res = brief.act(r["id"], "reschedule", extra)
                out.append(f"{n}. {r['title'][:24]}：{res['label']}")
            else:
                brief.act(r["id"], verb)
                word = {"done": "已记为完成", "skip": "已记为不用做"}[verb]
                out.append(f"{n}. {r['title'][:24]}：{word}")
        except (app.ActionError, app.ChaoxiError) as e:
            out.append(f"{n}. {r['title'][:20]}：没记上（{e}）")
    left = brief.build()["counts"]
    out.append(f"还剩 {left['you'] + left['say']} 件要你。点错了在电脑菜单栏撤销。")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
