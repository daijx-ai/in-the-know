"""心里有数 · 公共库：路径、配置、原子写、稳定 ID、分流、对不上、来源新鲜度。

个人数据只写到 data_dir()（默认 ~/Library/Application Support/心里有数），不写进源码目录。
测试用环境变量 XLYS_DATA_DIR 指向临时目录。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path

TZ = _dt.timezone(_dt.timedelta(hours=8), "Asia/Shanghai")
SRC_DIR = Path(__file__).resolve().parent.parent

SOURCES = ["chaoxi", "minutes", "files", "wechat", "mail", "assistant", "chats", "company", "xxt"]
SOURCE_NAMES = {"chaoxi": "朝夕", "minutes": "录音（飞书妙记）", "files": "学校资料目录", "wechat": "微信",
                "mail": "邮箱", "assistant": "助理目录与待决清单", "company": "公司飞书", "chats": "AI 对话", "xxt": "学习通"}
SOURCE_KIND = {"chaoxi": "日程与清单", "minutes": "语音", "files": "本机文件", "wechat": "群聊", "mail": "邮件", "assistant": "本机文件", "company": "分配给我的任务", "chats": "本机对话", "xxt": "课程平台"}
# dbt freshness 式阈值（小时）：超过 warn 变黄，超过 fail 变红
FRESHNESS = {"chaoxi": (2, 24), "minutes": (24, 72), "files": (26, 72), "wechat": (12, 36), "mail": (26, 72), "assistant": (26, 72), "company": (26, 72), "chats": (26, 72), "xxt": (26, 72)}

TYPES = ["due", "do", "wait", "decide", "ai", "think", "read_learn", "read_opp"]
DOMS = ["学校", "实习", "学习", "个人", "AI"]
WHOSE = ["mine", "others", "past", "unsure"]
MINE_LOW_CONF = 0.7


# ---------------------------------------------------------------- time / paths
def now() -> _dt.datetime:
    fake = os.environ.get("XLYS_NOW")  # 仅测试用
    if fake:
        return _dt.datetime.fromisoformat(fake).astimezone(TZ)
    return _dt.datetime.now(TZ)


def iso(t: _dt.datetime | None = None) -> str:
    return (t or now()).isoformat(timespec="seconds")


def parse_time(s: str | None) -> _dt.datetime | None:
    if not s:
        return None
    try:
        t = _dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=TZ)


def recorded_time(value, now: _dt.datetime) -> _dt.datetime | None:
    """扫描和游标须有时分；日期不能当成零点的读取记录。"""
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", value):
        return None
    t = parse_time(value.replace("Z", "+00:00"))
    return t.astimezone(TZ) if t and t <= now else None


def stamp(t: _dt.datetime | None = None) -> str:
    return (t or now()).strftime("%Y%m%d-%H%M%S")


def data_dir() -> Path:
    d = Path(os.environ.get("XLYS_DATA_DIR") or Path.home() / "Library/Application Support/心里有数")
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    resolved = d.resolve()
    if resolved == SRC_DIR or SRC_DIR in resolved.parents:
        raise RuntimeError("个人数据目录不能放在源码目录里")
    return d


def path(*parts: str) -> Path:
    p = data_dir().joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------- io
def read_json(p: Path, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError:
        return default


def write_json(p: Path, obj) -> None:
    """原子写：同目录临时文件 → fsync → rename。"""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def append_jsonl(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def read_jsonl(p: Path) -> list:
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    except FileNotFoundError:
        pass
    return out


# ---------------------------------------------------------------- config
DEFAULT_CONFIG = {
    "port": 47817,
    # 默认只接朝夕（装了就能用，没装自动跳过）；其余来源要在 $DATA/config.json 里自己打开并写好路径。
    "sources": {"chaoxi": True, "minutes": False, "files": False, "wechat": False, "mail": False, "assistant": False, "company": False, "chats": False, "xxt": False},
    "chat_providers": [],
    "chat_archives": {},
    "work_meetings": [],
    "chaoxi_bin": None,  # null = 自动找 ~/Applications 或 /Applications 下的 朝夕.app
    "chaoxi_args": [],  # 隔离验收时为 ["--qa", "--data-dir", "<绝对路径>"]
    "chaoxi_days": 7,
    "lark_cli": None,  # null = 在 PATH 和 ~/bin 里找 lark-cli
    "lark_account": None,
    "minutes_days": 7,
    "school_dirs": [],
    "file_markers": ["待填学号", "待核对", "待字段确认", "初稿"],
    "file_recent_hours": 48,
    "whereabouts": None,  # 例：{"value": "学校", "since": "2026-11-07", "basis": "依据"}
    "routine_conflicts": {},  # 例：{"学校": ["上班打卡", "下班打卡"]}：人在学校时这些日程会被标成“对不上”
    # “实习”这一格在界面上叫什么（总账里仍记作“实习”）。还在实习的可以改回“实习”。
    "work_name": "工作",
    # 点名到你的称呼：引用里出现 @<称呼> 的事不会被折叠。
    "me_names": [],
    # 按关键词猜事项属于哪个领域：[[领域, 正则], ...]，从上往下第一个命中的算数，都不中算“个人”。
    "dom_hints": [["学校", "实验|考试|考|课|论文|作业|老师|助教|学号|班级|学生证"],
                  ["实习", "实习|上班|报销|发票|周报|客户|合同"],
                  ["AI", "AI|Claude|Codex|agent|模型|GPT"],
                  ["学习", "视频|学习|课程|读书"]],
    # 长期大事清单（Markdown 表格：领域 | [标题](链接) | 状态 | 下一步），生成每日路线时参考。null = 不读。
    "current_matters": None,
    # 助理目录与待决清单。默认关；路径写在本机 config.json 里。
    #   decisions：待决清单的 Markdown，读“## 待定”下面那张表
    #   cards_root：助理目录根，读 <领域>/<事项>/README.md 的“## 下一步”
    #   writeback：合并后把对得上的变化追加到事项卡的 动态.md（见 scripts/writeback.py）
    #   card_keywords：{"<领域>/<事项>": ["关键词", ...]}，别的来源的事靠它认出属于哪张卡
    "assistant": {"decisions": None, "cards_root": None, "decisions_dom": "AI",
                  "dom_by_area": {"学业": "学校", "工作": "实习", "助理系统": "AI"},
                  "writeback": False, "card_keywords": {}},
    # 邮箱（只读本机「邮件」应用的索引 Envelope Index）。默认关。
    #   store：索引路径；null 时取 ~/Library/Mail/V*（版本号最大的）/MailData/Envelope Index
    #   open_app：采集前用 open -gj 在后台拉起「邮件」，最多等 sync_wait 秒；读完不关
    #   stale_days：库里最新一封早于这么多天 → warn，“没查到”不算数
    "mail": {"days": 7, "store": None, "open_app": True, "sync_wait": 25, "stale_days": 3},
    # 每天的 AI 扫描由谁触发：null = 没有；"launchd" = scripts/ai_scan.py enable 装的本机定时任务；
    # 其他字符串 = Orca 自动化 id（页面“刷新”时会顺带触发它）。
    "automation_id": None,
    "automation_minutes": 15,
    "auto_refresh_minutes": 30,
    # 微信由每天的 AI 扫描来读，用的是你这台电脑上已经配好的微信读取工具。
    #   tools：允许无人值守扫描使用的只读工具名，例如 ["mcp__wechat__list_chats", "mcp__wechat__read_messages"]
    #   how：这个工具怎么用（怎么列群、怎么按时间翻页、有什么读不到），接入时由 AI 写好
    #   tiers：每个群怎么看，见 prompts/setup.md
    "wechat": {
        "tools": [],
        "how": "",
        "first_scan_hours": 72,
        "school_first_scan_days": 7,
        "school_groups": [],
        "self_notes": ["文件传输助手"],
        "skip_chats": [],   # 不想让 AI 看的人和群
        "keywords": ["截止", "考试", "改为", "通知", "提交", "报名", "@所有人"],
        "tiers": {},
    },
}


# 朝夕装在哪：先 ~/Applications，再 /Applications。
CHAOXI_CANDIDATES = ["~/Applications/朝夕.app", "/Applications/朝夕.app"]


def find_chaoxi() -> str | None:
    for c in CHAOXI_CANDIDATES:
        b = Path(c).expanduser() / "Contents/MacOS/Chaoxi"
        if b.is_file() and os.access(b, os.X_OK):
            return str(b)
    return None


def find_tool(name: str, extra: tuple = ()) -> str | None:
    """图形界面拉起的服务 PATH 很短，这里把常见安装位置也找一遍。"""
    import shutil
    hit = shutil.which(name)
    if hit:
        return hit
    for d in ("~/.local/bin", "~/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.claude/local", *extra):
        b = Path(d).expanduser() / name
        if b.is_file() and os.access(b, os.X_OK):
            return str(b)
    return None


def prompt_file(name: str) -> Path:
    """$DATA/prompts/<name> 存在就用它（你自己的版本，不进仓库），否则用源码里的通用版。"""
    own = data_dir() / "prompts" / name
    return own if own.is_file() else SRC_DIR / "prompts" / name


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config() -> dict:
    cfg = deep_merge(DEFAULT_CONFIG, read_json(path("config.json")) or {})
    if not cfg.get("chaoxi_bin"):
        cfg["chaoxi_bin"] = find_chaoxi()
        if not cfg["chaoxi_bin"]:   # 朝夕是可选的：没装就当没接入，不算读取失败
            cfg["sources"] = {**cfg["sources"], "chaoxi": False}
    if not cfg.get("lark_cli"):
        cfg["lark_cli"] = find_tool("lark-cli") or "lark-cli"
    return cfg


def dom_name(dom: str | None, cfg: dict) -> str:
    """界面上怎么叫这个领域。"""
    return str(cfg.get("work_name") or "工作") if dom == "实习" else dom or "个人"


# ---------------------------------------------------------------- text
_PUNCT = re.compile(r"[\s，。、：:；;,.!！?？（）()「」『』\"“”‘’'@#《》<>\[\]【】—–\-_/\\|·…~～]+")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return _PUNCT.sub("", s)


def stable_id(source: str, source_ref: str) -> str:
    h = hashlib.sha1(f"{norm(source)}|{norm(source_ref)}".encode("utf-8")).hexdigest()
    return "K" + h[:10]


STOP = set("一下 什么 一个 这个 那个 相关 进行 我们 需要 问题 事情 一些 的事 下的 了一 确认 查一 怎么 时候 后续 发给 新的 结果 一会 还没 没有 要不 不要 一起 今天 明天".split())


def bigrams(s: str) -> set:
    s = re.sub(r"[\sA-Za-z0-9]", "", norm(s))
    return {s[i:i + 2] for i in range(len(s) - 1)} - STOP


def similar(a: str, b: str) -> float:
    ga, gb = bigrams(a), bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / min(len(ga), len(gb))


GENERIC_MENTIONS = ["所有人", "全体成员", "我"]


def mention_re(names: list | None = None) -> re.Pattern:
    if names is None:
        names = load_config().get("me_names") or []
    alts = [re.escape(n) for n in [*GENERIC_MENTIONS, *names] if n]
    return re.compile("@(" + "|".join(alts) + ")")


def is_protected(item: dict) -> bool:
    """截止、变更、点名到他：任何规则都不能折叠。"""
    if item.get("type") == "due" or item.get("due") or item.get("change") or item.get("mention"):
        return True
    return bool(mention_re().search(item.get("quote") or ""))


# ---------------------------------------------------------------- buckets
FOLD_GROUPS = {
    "unsure": "拿不准，请扫一眼",
    "others": "别人的事",
    "past": "已经过去的现场事务",
    "rule": "按你定的规则先折叠",
    "rejected": "你说过不是你的",
}


def rule_matches(rule: dict, item: dict) -> bool:
    for k in ("source", "type", "dom", "ref_prefix"):
        if rule.get(k) is None:
            continue
        if k == "ref_prefix":
            if not str(item.get("source_ref", "")).startswith(rule[k]):
                return False
        elif item.get(k) != rule[k]:
            return False
    kw = rule.get("keyword")
    if kw and kw not in (item.get("title", "") + item.get("quote", "")):
        return False
    return True


def invitation(item: dict) -> bool:
    """群发招募只说明能参加。已认领的任务、个人安排与强制通知保留原归属。"""
    if item.get("source") not in ("wechat", "mail") or item.get("by") == "user":
        return False
    text = " ".join(item.get(k) or "" for k in ("title", "quote", "reason"))
    if re.search(r"已(?:经)?(?:报名|答应|认领|接单|承诺|参加)|我(?:来|负责|会参加)|必须|务必|全员参加|每个人都|要求提交|指派|指定你|你负责", text):
        return False
    return bool(re.search(r"自愿(?:参加|报名|申请|参与)|欢迎(?:大家)?(?:报名|申请|参加)|可(?:以)?报名|开放报名|报名自愿|悬赏.{0,30}(?:截止|评选)|首批评选|[（(]自愿[）)]", text))


def bucket(item: dict, state: dict) -> tuple[str, str]:
    """返回 (bucket, reason)。bucket ∈ ledger / tray / read / fold:<group>。任何候选都有去处。"""
    iid = item["id"]
    if item.get("xxt_progress") and (iid in state.get("reopened", {}) or iid in state.get("kept", {})):
        return "ledger", "你重新打开了这件事"
    if (state.get("sched", {}).get(iid) or {}).get("date") or iid in state.get("accepted", {}):
        return "ledger", "你安排或认领过"
    if iid in state.get("rescued", {}):
        return ("read" if item.get("type", "").startswith("read_") else "ledger"), "你确认过"
    protected = is_protected(item)
    if iid in state.get("rejected", {}):
        if protected:
            return "tray", "你说过不是你的，但它带截止/变更/点名，不能折叠，请再看一眼"
        return "fold:rejected", "你点过“不是我的”"
    whose = item.get("whose") or "unsure"
    reason = item.get("reason") or ""
    if item.get("source") == "wechat" and item.get("type") in ("wait", "think"):
        title = item.get("title") or ""
        if re.search(r"等.{0,14}拉.{0,8}群|拉你进.{0,15}群|已.{0,4}拉.{0,8}群", title) and not re.search(
                r"提交|交作业|签到|培训|付款|报名|反馈|审核|核对|发言|准备|填写", title):
            return "fold:past", "只涉及拉群，保留原消息备查"
    # 核实已结束的旧事项仅供回查。保留仍未到期、已改期或有变更的提醒。
    due = state.get("dues", {}).get(iid) or item.get("due")
    if (whose == "past" and item.get("by") == "ai" and reason and not item.get("change")
            and (not due or due < now().date().isoformat())):
        return "fold:past", reason
    if whose in ("mine", "unsure") and (item.get("type") == "read_opp" or invitation(item)):
        return "read", reason or "可以自行选择是否参加"
    if whose in ("others", "past"):
        if protected:
            return "tray", f"看起来是{'别人的事' if whose == 'others' else '已经过去的事'}（{reason}），但带截止/变更/点名，不折叠"
        return f"fold:{whose}", reason or FOLD_GROUPS[whose]
    if not protected:
        for r in state.get("rules", []):
            # 规则只管定规则之后新进来的候选，不回头折叠你已经看过的
            if r.get("from") != iid and rule_matches(r, item) and (item.get("first_seen") or "") > (r.get("created") or ""):
                c = parse_time(r.get("created"))
                d = f"{c.month}/{c.day}" if c else "之前"
                return "fold:rule", f"按你 {d} 定的规则（{r.get('label') or '跟我没关系'}）"
    if item.get("type", "").startswith("read_"):
        return "read", reason  # 待读不打扰：mine / unsure 都直接进待读
    if whose == "unsure":
        return ("tray" if protected else "fold:unsure"), reason or "看不出是不是你的"
    conf = item.get("confidence")
    if conf is not None and conf < MINE_LOW_CONF:
        return "tray", reason or "把握不大，请确认"
    return "ledger", reason


# ---------------------------------------------------------------- mismatches (可测试的规则函数)
def routine_conflicts(days: list, whereabouts: dict | None, conflicts: dict) -> list:
    """朝夕里重复作息与实际所在地冲突。days = 朝夕 --query 的 days[]。"""
    if not whereabouts or not whereabouts.get("value"):
        return []
    kws = conflicts.get(whereabouts["value"]) or []
    hits = {}
    for d in days or []:
        for s in d.get("schedule", []):
            if s.get("repeat_rule", "none") == "none" or s.get("completed"):
                continue
            if any(k in s.get("title", "") for k in kws):
                h = hits.setdefault(s["id"], {"title": s["title"], "dates": [], "occ": [], "time": s.get("time"), "item_id": s["id"], "revision": s.get("revision")})
                h["dates"].append(d["date"])
                h["occ"].append(s.get("occurrence_id"))
    if not hits:
        return []
    allDates = sorted({x for h in hits.values() for x in h["dates"]})
    titles = "、".join(sorted({h["title"] for h in hits.values()}))
    mid = "mm-routine-" + hashlib.sha1((whereabouts["value"] + titles).encode()).hexdigest()[:8]
    return [{
        "id": mid, "kind": "routine",
        "title": f"朝夕这几天还在按另一种作息排：{titles}",
        "detail": f"{allDates[0][5:].replace('-', '/')}–{allDates[-1][5:].replace('-', '/')} 每天都有“{titles}”，但你现在在{whereabouts['value']}（{whereabouts.get('basis') or '自 ' + str(whereabouts.get('since'))}）。",
        "srcs": [f"朝夕 {allDates[0][5:]}–{allDates[-1][5:]} 日程", whereabouts.get("basis") or "config 里的所在地"],
        "action": "可以在朝夕里暂停这几项（下面按钮会先让你确认）",
        "pause": {"items": [{"item_id": h["item_id"], "title": h["title"], "revision": h["revision"]} for h in hits.values()],
                   "from": allDates[0], "to": allDates[-1]},
        "titles": sorted({h["title"] for h in hits.values()}),
    }]


def due_conflicts(items: list) -> list:
    """同一件事两处日期不一致：item.refs 里各来源给出的 due 不同。"""
    out = []
    for it in items:
        dues = {}
        # 朝夕里同一条改过日期会留下几处引用，只算最近看到的那次
        moved = max((r.get("seen") or "" for r in it.get("refs", []) if r.get("source") == "chaoxi"), default="")
        for r in it.get("refs", []):
            if r.get("due") and (r.get("source") != "chaoxi" or (r.get("seen") or "") == moved):
                dues.setdefault(r["due"], []).append(r)
        if len(dues) > 1:
            ds = sorted(dues)
            out.append({
                "id": "mm-due-" + it["id"], "kind": "due", "item": it["id"],
                "title": f"同一件事两处日期不一样：{it.get('title')}",
                "detail": "；".join(f"{SOURCE_NAMES.get(r[0]['source'], r[0]['source'])}说 {d[5:].replace('-', '/')}" for d, r in ((d, dues[d]) for d in ds)),
                "srcs": [f"{SOURCE_NAMES.get(r['source'], r['source'])} · {r.get('source_ref')}" for d in ds for r in dues[d]],
                "action": f"先按更早的 {ds[0][5:].replace('-', '/')} 算；确认后在条目上补日期",
            })
    return out


# ---------------------------------------------------------------- freshness
def minutes_error(message: str) -> str | None:
    """兼容旧日志把 stderr 包装成“不是 JSON”的情况。"""
    if re.search(r"network|transport|dial tcp|timeout|timed out|connection (?:reset|refused)|no such host|网络|请求超时", message, re.I):
        return "飞书网络连接失败"
    if re.search(r"授权过期|token expired|invalid_grant|未登录", message, re.I):
        return "飞书授权过期或未登录"
    if re.search(r"permission denied|forbidden|权限不足|缺少权限", message, re.I):
        return "飞书读取权限不足"
    if re.search(r"rate.limit|请求过于频繁|限流", message, re.I):
        return "飞书暂时限制了请求频率"
    return None


def source_status(scanlog: list, cfg: dict, at: _dt.datetime | None = None, ledger: dict | None = None) -> list:
    at = at or now()
    out = []
    for sid in SOURCES:
        enabled = cfg["sources"].get(sid, False)
        rows = [r for r in scanlog if isinstance(r, dict) and r.get("source") == sid]
        last = rows[-1] if rows else None
        last_ok = next((r for r in reversed(rows) if r.get("state") in ("ok", "warn")), None)
        s = {"id": sid, "name": SOURCE_NAMES[sid], "kind": SOURCE_KIND[sid]}
        if sid == "wechat" and enabled:
            import coverage_check  # noqa: PLC0415
            if ledger is None:
                ledger = read_json(path("ledger.json")) or {}
            wx = coverage_check.coverage(ledger, cfg, at, rows)
            row = last or {}
            fin = recorded_time(row.get("finished"), at)
            progress = wx["oldest"] if wx["complete"] and not wx["gap"] else None
            state = "fail" if wx["failed"] else "ok" if wx["current"] else "warn"
            visible = coverage_check.visible_read(row, fin)
            counts_ok = (state != "fail" or visible) and row.get("state") in ("ok", "warn") and fin
            s.update(state=state, scanned=fmt_mdhm(iso(fin)) if fin else "未知",
                     visible_at=iso(visible) if visible else None, coverage_at=iso(progress) if progress else None, note=wx["note"], stale=wx["stale"],
                     can_rescan=bool(wx["groups"]) and not wx["gap"], scan_failed=row.get("state") == "fail",
                     age_hours=round((at - progress).total_seconds() / 3600, 1) if progress else None,
                     range=(row.get("range") or "—") if counts_ok else "—",
                     read=(row.get("read") or "—") if counts_ok else "—",
                     found=row.get("found", 0) if counts_ok else 0)
        elif sid == "wechat":
            s.update(state="off", scanned="—", coverage_at=None, range="—", read="—", found=0, note="微信未启用")
        elif not enabled or (last and last.get("state") == "off"):
            s.update(state="off", scanned="从未" if not last_ok else fmt_mdhm(last_ok.get("finished")), range="—", read="—", found=0,
                     note=(last or {}).get("note") or "还没有接入方式")
        elif not last:
            s.update(state="fail", scanned="从未", range="—", read="—", found=0, note="还没有扫描过")
        else:
            fin = recorded_time(last.get("finished"), at)
            age_h = (at - fin).total_seconds() / 3600 if fin else None
            state = last.get("state", "fail")
            note = last.get("note") or ""
            warn, fail = FRESHNESS.get(sid, (None, None))
            if state in ("ok", "warn"):
                if not fin:
                    state, note = "warn", "扫描时间缺失或无效。" + note
                elif fail and age_h > fail:
                    state, note = "fail", f"上次成功扫描已过 {int(age_h)} 小时（超过 {fail} 小时算失效）。" + note
                elif warn and age_h > warn and state == "ok":
                    state, note = "warn", f"上次扫描已过 {int(age_h)} 小时（超过 {warn} 小时变黄）。" + note
                    s["stale"] = True
            s.update(state=state, scanned=fmt_mdhm(iso(fin)) if fin else "未知", range=last.get("range") or "—",
                     read=last.get("read") or "—", found=last.get("found", 0) if state != "fail" else 0, note=note,
                     age_hours=round(age_h, 1) if age_h is not None else None)
            if last.get("halted"):
                s["note"] = note + "（连续 3 天失败，已停用每日扫描，等你处理）"
            if last.get("state") == "fail" and last_ok:
                s["note"] = note + f"（上次成功是 {fmt_mdhm(last_ok.get('finished'))}，那时的数字不再显示）"
        if sid == "minutes" and enabled and last and s["state"] != "off":
            if last.get("state") == "fail":
                # 旧日志的失败时间只代表一次尝试。简报不透传 CLI 错误或个人标识。
                why = minutes_error(last.get("note") or "")
                s["scan_failed"] = True
                s["warning"] = f"录音更新失败（{why}）。" if why else "飞书录音更新失败。"
                previous = recorded_time(last_ok.get("finished"), at) if last_ok else None
                if previous:
                    s["warning"] += f"上次成功查询在 {previous:%m/%d %H:%M}。"
                if last.get("halted"):
                    s["warning"] += "录音连续 3 天失败，请核对每日扫描状态。"
                if why:
                    s["note"] = s["warning"] + ("上次的数字不再显示。" if previous else "")
            elif s["state"] != "ok":
                s["warning"] = f"录音上次查询在 {s['scanned']}，可能有遗漏。" if fin else "录音更新时间无法核实。"
            elif not last.get("window_checked") and re.search(r"(?<!\d)50 段$", last.get("range") or ""):
                s["state"] = "warn"
                s["warning"] = "录音上次查询达到 50 段，可能没查全。"
                s["note"] = s["warning"] + s["note"]
        out.append(s)
    return out


def fmt_mdhm(s: str | None) -> str:
    t = parse_time(s)
    return t.astimezone(TZ).strftime("%m-%d %H:%M") if t else "从未"


def scanlog_row(source, started, state, range_="", read="", found=0, note="", **extra) -> dict:
    row = {"source": source, "started": started, "finished": iso(), "range": range_, "read": read,
           "found": found, "state": state, "note": note}
    row.update(extra)
    return row


def prune_raw(days: int = 14) -> None:
    cutoff = now() - _dt.timedelta(days=days)
    raw = path("raw")
    if not raw.exists():
        return
    for f in raw.glob("*/*.json"):
        try:
            if _dt.datetime.fromtimestamp(f.stat().st_mtime, TZ) < cutoff:
                f.unlink()
        except OSError:
            pass


def failing_streak(scanlog: list, source: str, days: int = 3, at: _dt.datetime | None = None) -> bool:
    """最近 days 个自然日，这个来源每天都有扫描、且每天都没有一次成功。"""
    at = at or now()
    for i in range(days):
        d = (at - _dt.timedelta(days=i)).date().isoformat()
        rows = [r for r in scanlog if r.get("source") == source and (r.get("finished") or "")[:10] == d]
        if not rows or any(r.get("state") in ("ok", "warn") for r in rows):
            return False
    return True
