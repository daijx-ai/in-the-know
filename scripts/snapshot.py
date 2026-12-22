#!/usr/bin/env python3
"""心里有数 · 手机页：把菜单栏的六组和朝夕这 7 天做成一张手机页，在本机加密后传到你自己的 Cloudflare Worker。

手机浏览器打开网址（电脑上打开 http://127.0.0.1:47817/phone 可以扫码），输一次口令，以后直接看。
电脑合盖睡着时，手机上看到的是最后一次上传的那版，页头写着截至几点。
云上只有密文：口令和上传令牌只在这台 Mac 的钥匙串里（「心里有数 手机页」）。云端程序见 cloud/。

  python3 scripts/snapshot.py setup --url https://phone.example.com   生成口令和上传令牌（已有就不动），记下网址
  python3 scripts/snapshot.py run       生成、加密、上传一次
  python3 scripts/snapshot.py enable    每 20 分钟跑一次（launchd；登录后先跑一次，睡着时不跑，醒来后 20 分钟内补上）
  python3 scripts/snapshot.py disable
  python3 scripts/snapshot.py status
  python3 scripts/snapshot.py rotate    换一个随机的新口令（手机丢了或口令外泄时用；手机上要重新输入新口令）
  python3 scripts/snapshot.py password  改用自己定的口令（从标准输入读，不放进命令行参数）

只读：不改总账、不写 brief-latest.json；朝夕只用 --query。
"""
from __future__ import annotations

import argparse
import base64
import getpass
import ctypes
import datetime as dt
import hashlib
import hmac
import json
import os
import plistlib
import re
import secrets
import struct
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brief  # noqa: E402
import collect  # noqa: E402
import xlys  # noqa: E402

SELF = Path(__file__).resolve()
PAGE = SELF.parent.parent / "web" / "phone.html"
LABEL = "com.xinliyoushu.phone-snapshot"
EVERY_MIN = 20
SERVICE = "心里有数 手机页"
ITER = 600_000
STATIC_V = "1"   # 改了图标或 manifest 就加一，下次运行会重传
ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"   # 去掉 0/o、1/l/i，手机上好认好输
# 路径中间可以有空格（Application Support），到换行、中文标点或引号才停：宁可多删半句，也不漏文件名
_PATH = re.compile(r"(?:file://)?(?:~|\$DATA|\$HOME|/(?:Users|Volumes|private|var|tmp|opt|Library|Applications))/"
                   r"[^\n，。；：、！？“”‘’「」（）()<>\"'`]*")


# ---------------------------------------------------------------- 钥匙串
def secret_get(account: str) -> str | None:
    try:   # 钥匙串锁着时 security 可能弹框等人：限时，免得后台任务一直挂着、后面几轮全被跳过
        p = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
                           capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return None
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def secret_set(account: str, value: str) -> None:
    """值走 security -i 的标准输入，不放进命令行参数（同机其他账户看得到别人进程的参数）。"""
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", value):
        raise ValueError("口令和令牌只该含字母、数字、- 和 _")
    p = subprocess.run(["/usr/bin/security", "-i"], input=f'add-generic-password -U -s "{SERVICE}" -a "{account}" -w "{value}"\n',
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"写钥匙串失败（退出码 {p.returncode}）：{p.stderr.strip()[:200]}")


# ---------------------------------------------------------------- 状态与配置
def state() -> dict:
    return xlys.read_json(xlys.path("phone.json")) or {}


def save_state(st: dict) -> None:
    xlys.write_json(xlys.path("phone.json"), st)


def page_url() -> str | None:
    return (xlys.load_config().get("phone") or {}).get("url")


def new_passphrase() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(20))   # 31^20 ≈ 2^99
    return "-".join(raw[i:i + 4] for i in range(0, 20, 4))


def norm_pass(s: str) -> str:
    """和手机页的 norm() 一致：全角转半角、转小写，只留字母数字（横线、空格、全角横线都不算）。"""
    return re.sub(r"[^0-9a-z]", "", unicodedata.normalize("NFKC", s or "").lower())


# ---------------------------------------------------------------- 内容
def _clip(s, n: int = 300):
    """去掉电脑上的文件路径（手机上打不开，也不该上云），太长的截短。"""
    if not s:
        return None
    s = _PATH.sub("（电脑上的文件）", str(s)).strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


AI_LABEL = {"running": "AI 在做", "done": "AI 做好了，回电脑看", "failed": "AI 没做成"}


def _item(x: dict) -> dict:
    return {"title": _clip(x.get("title"), 200) or "（无标题）", "dom": x.get("dom") or "个人", "when": x.get("when"),
            "due": x.get("due"), "sched": bool(x.get("scheduled")), "overdue": bool(x.get("overdue")), "you": _clip(x.get("you")), "did": _clip(x.get("did")),
            "blocked": _clip(x.get("blocked")), "evidence": _clip(x.get("evidence"), 160),
            "ai": AI_LABEL.get((x.get("dispatch") or {}).get("status"))}


def chaoxi_week(cfg: dict) -> dict | None:
    """朝夕今天起 7 天的日程和没勾的清单。只留时间、标题、状态：备注、id、revision 都不带。"""
    if not (cfg.get("sources") or {}).get("chaoxi"):
        return None
    today = xlys.now().date()
    span = {"from": today.isoformat(), "to": (today + dt.timedelta(days=6)).isoformat()}
    try:
        q = collect.run_json([cfg["chaoxi_bin"], "--query", *cfg.get("chaoxi_args", [])], json.dumps(span), timeout=30)
        if not q.get("ok"):
            raise RuntimeError(q.get("error") or "ok=false")
    except Exception:  # noqa: BLE001
        return {"ok": False}
    days = [{"date": d["date"],
             "items": [{"time": s.get("time"), "mins": s.get("duration_minutes"), "title": _clip(s.get("title"), 200),
                        "done": bool(s.get("completed")), "tentative": bool(s.get("tentative")),
                        "feishu": bool(s.get("feishu_readonly")), "rep": s.get("repeat_rule") not in (None, "none")}
                       for s in d.get("schedule") or [] if s.get("title")]}
            for d in q.get("days") or []]
    todo = [_clip(c.get("title"), 200) for c in q.get("checklist") or [] if not c.get("completed") and c.get("title")]
    return {"ok": True, "days": days, "todo": todo}


def build_view() -> dict:
    b = brief.build(write_latest=False)
    stale = b.get("stale_note") or ("简报可能不完整，请在电脑上核对来源。" if b.get("stale_scan") else None)
    return {"v": 1, "at": b["generated"], "headline": b["headline"], "stale_note": stale,
            "groups": [{"key": g["key"], "title": g["title"], "items": [_item(x) for x in g["items"]]} for g in b["groups"]],
            "chaoxi": chaoxi_week(xlys.load_config())}


# ---------------------------------------------------------------- 加密（PBKDF2 → AES-256-CBC + HMAC-SHA256，手机上用 WebCrypto 解）
def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def keys(passphrase: str, salt: bytes, iters: int = ITER) -> tuple[bytes, bytes]:
    k = hashlib.pbkdf2_hmac("sha256", norm_pass(passphrase).encode(), salt, iters, 64)
    return k[:32], k[32:]


def _aes_cbc(op: int, key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-256-CBC + PKCS7，macOS 自带的 CommonCrypto（op 0 加密、1 解密）。在进程内做，密钥不出现在任何命令行里。"""
    cc = ctypes.CDLL("/usr/lib/system/libcommonCrypto.dylib")
    sz, ptr = ctypes.c_size_t, ctypes.c_void_p   # 参数类型写明：不写时 ctypes 按 32 位 int 传，size_t 的高位可能是乱的
    cc.CCCrypt.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ptr, sz, ptr, ptr, sz, ptr, sz, ctypes.POINTER(sz)]
    cc.CCCrypt.restype = ctypes.c_int32
    out, moved = ctypes.create_string_buffer(len(data) + 16), ctypes.c_size_t(0)
    st = cc.CCCrypt(op, 0, 1, key, len(key), iv, data, len(data), out, len(out), ctypes.byref(moved))
    if st != 0:
        raise ValueError(f"CommonCrypto 返回 {st}")
    return out.raw[:moved.value]


def seal(plain: bytes, passphrase: str, salt: bytes, iters: int = ITER) -> dict:
    ek, mk = keys(passphrase, salt, iters)
    iv = os.urandom(16)
    ct = _aes_cbc(0, ek, iv, plain)
    mac = hmac.new(mk, iv + ct, hashlib.sha256).digest()
    return {"v": 1, "iter": iters, "salt": _b64(salt), "iv": _b64(iv), "ct": _b64(ct), "mac": _b64(mac)}


def unseal(box: dict, passphrase: str) -> bytes:
    """seal 的反过程（自检和测试用）；口令不对或内容被改过就抛错。"""
    ek, mk = keys(passphrase, base64.b64decode(box["salt"]), box["iter"])
    iv, ct = base64.b64decode(box["iv"]), base64.b64decode(box["ct"])
    if not hmac.compare_digest(hmac.new(mk, iv + ct, hashlib.sha256).digest(), base64.b64decode(box["mac"])):
        raise ValueError("口令不对，或内容被改过")
    return _aes_cbc(1, ek, iv, ct)


def render(box: dict) -> bytes:
    return PAGE.read_text(encoding="utf-8").replace("__PAYLOAD__", json.dumps(box)).encode("utf-8")


# ---------------------------------------------------------------- 图标和 manifest（加到手机桌面时用）
def icon_png(size: int = 512) -> bytes:
    """和应用图标一样：深石板圆角底、一圈一点（macapp/scripts/icon.swift），纯标准库画。"""
    s = size / 1024
    top, bot, paper = (61, 77, 102), (33, 43, 59), (242, 237, 224)
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        py = (y + 0.5) / s
        t = min(max((py - 100) / 824, 0), 1)
        bg = tuple(round(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        for x in range(size):
            px = (x + 0.5) / s
            qx, qy = max(abs(px - 512) - 227, 0), max(abs(py - 512) - 227, 0)   # 824/2 - 185
            card = min(max((185 - (qx * qx + qy * qy) ** 0.5) * s + 0.5, 0), 1)
            r = ((px - 512) ** 2 + (py - 512) ** 2) ** 0.5
            ink = max(min(max((23 - abs(r - 220)) * s + 0.5, 0), 1), min(max((80 - r) * s + 0.5, 0), 1))
            rows += bytes(round(bg[i] + (paper[i] - bg[i]) * ink) for i in range(3)) + bytes([round(255 * card)])
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def statics() -> dict:
    manifest = {"name": "心里有数", "short_name": "心里有数", "start_url": "/", "scope": "/", "display": "standalone",
                "background_color": "#f6f4ef", "theme_color": "#2a3546",
                "icons": [{"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}
    return {"manifest.webmanifest": (json.dumps(manifest, ensure_ascii=False).encode(), "application/manifest+json"),
            "icon-512.png": (icon_png(), "image/png")}


# ---------------------------------------------------------------- 上传
def put(url: str, name: str, body: bytes, token: str, ctype: str) -> None:
    req = urllib.request.Request(url.rstrip("/") + "/" + name, data=body, method="PUT",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": ctype,
                                          "User-Agent": "xinliyoushu-phone/1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status != 200:
            raise RuntimeError(f"{name} 上传返回 {r.status}")


def run() -> int:
    url, st = page_url(), state()
    if not (url and st.get("salt")):
        print("手机页还没设置：先跑 python3 scripts/snapshot.py setup --url <你的 Worker 网址>", file=sys.stderr)
        return 2
    try:
        pw, token = secret_get("passphrase"), secret_get("upload-token")
        if not (pw and token):
            raise RuntimeError("读不到钥匙串里的口令或上传令牌（钥匙串可能锁着，或条目被删了）")
        page = render(seal(json.dumps(build_view(), ensure_ascii=False).encode(), pw, base64.b64decode(st["salt"])))
        mark = f"{STATIC_V}@{url}"
        if st.get("static_sent") != mark:   # 图标和 manifest 只在第一次、换网址或改版后传
            for name, (body, ctype) in statics().items():
                put(url, name, body, token, ctype)
            st["static_sent"] = mark
        put(url, "index.html", page, token, "text/html; charset=utf-8")
    except Exception as e:   # 什么错都记进 phone.json：配对页靠它报“没传上去”，不然只会停在上次的“已传上去”
        if isinstance(e, urllib.error.HTTPError):
            msg = f"HTTP {e.code}"
        elif isinstance(e, (urllib.error.URLError, OSError, RuntimeError)):
            msg = str(getattr(e, "reason", e))
        else:
            msg = f"{type(e).__name__}: {e}"
        st["last"] = {"at": xlys.iso(), "ok": False, "error": msg[:200]}
        save_state(st)
        print(f"{xlys.iso()} 上传失败：{msg}", file=sys.stderr)
        return 1
    st["last"] = {"at": xlys.iso(), "ok": True, "bytes": len(page)}
    st["last_ok_at"] = st["last"]["at"]
    save_state(st)
    print(f"{xlys.iso()} 已上传 {len(page) // 1024} KB")
    return 0


# ---------------------------------------------------------------- 设置
def _set_url(url: str) -> None:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.netloc or u.path not in ("", "/") or u.query or u.fragment:
        raise SystemExit(f"网址要是 https://域名 这种形式：{url}")
    p = xlys.path("config.json")
    cfg = xlys.read_json(p) or {}
    cfg["phone"] = {**(cfg.get("phone") or {}), "url": f"https://{u.netloc}"}
    xlys.write_json(p, cfg)


def setup(url: str | None) -> str:
    if url:
        _set_url(url)
    if not secret_get("passphrase"):
        secret_set("passphrase", new_passphrase())
    if not secret_get("upload-token"):
        secret_set("upload-token", secrets.token_urlsafe(32))
    st = state()
    st.setdefault("salt", _b64(os.urandom(16)))
    if url:
        st.pop("static_sent", None)   # 重新设置网址（或重建了 Worker）：图标和 manifest 重新传
    save_state(st)
    return (f"已设置。网址：{page_url() or '（还没填，加 --url）'}；口令和上传令牌在钥匙串「{SERVICE}」里。"
            f"在电脑上打开 http://127.0.0.1:{xlys.load_config().get('port', 47817)}/phone 看口令和二维码。")


def rotate(pw: str | None = None) -> str:
    secret_set("passphrase", pw or new_passphrase())
    st = state()
    st["salt"] = _b64(os.urandom(16))
    save_state(st)
    if run() == 0:
        return "已换新口令并上传：旧口令从现在起打不开，手机上要重新输入新口令。"
    return "已换新口令，但这次没传上去：传上去之前手机还是旧口令那一版，新口令打不开。修好网络后跑 run。"


def set_password(raw: str) -> str:
    """自己定的口令。页面谁都能下载回去离线猜，越长越安全；这里只拦明显不行的。"""
    pw = unicodedata.normalize("NFKC", raw).strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", pw):
        raise SystemExit("口令只能用字母、数字、- 和 _（不能有空格和中文）。")
    if len(norm_pass(pw)) < 8:
        raise SystemExit("口令太短：不算横线至少 8 位。")
    return rotate(pw)


def pair_info() -> dict:
    """本机配对页（/phone）用：网址和口令。二维码只放网址：口令放进链接会留在手机浏览记录里，忘掉口令也删不掉。"""
    url, pw, st = page_url(), secret_get("passphrase"), state()
    return {"ok": bool(url and pw and secret_get("upload-token") and st.get("salt")), "url": url, "passphrase": pw,
            "enabled": enabled(), "every_min": EVERY_MIN, "last": st.get("last"), "last_ok_at": st.get("last_ok_at")}


# ---------------------------------------------------------------- 定时（launchd）
def plist_path() -> Path:
    return Path(os.environ.get("XLYS_LAUNCH_AGENTS_DIR") or Path.home() / "Library/LaunchAgents") / f"{LABEL}.plist"


def _launchctl(*args: str) -> int:
    if os.environ.get("XLYS_NO_LAUNCHCTL") == "1":
        return 0
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True).returncode


def enabled() -> bool:
    """plist 在、launchd 里也真有这个任务（只看文件会把 bootstrap 失败的情况当成开着）。"""
    return plist_path().exists() and _launchctl("print", f"gui/{os.getuid()}/{LABEL}") == 0


def enable() -> str:
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONDONTWRITEBYTECODE": "1"}
    if os.environ.get("XLYS_DATA_DIR"):
        env["XLYS_DATA_DIR"] = os.environ["XLYS_DATA_DIR"]
    plist = {"Label": LABEL, "ProgramArguments": ["/usr/bin/python3", str(SELF), "run"],
             "StartInterval": EVERY_MIN * 60, "RunAtLoad": True, "EnvironmentVariables": env,
             "StandardOutPath": str(xlys.path("phone.log")), "StandardErrorPath": str(xlys.path("phone.log")),
             "ProcessType": "Background"}
    p = plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    uid = str(os.getuid())
    if p.exists():
        _launchctl("bootout", f"gui/{uid}/{LABEL}")
    with open(p, "wb") as f:
        plistlib.dump(plist, f)
    rc = _launchctl("bootstrap", f"gui/{uid}", str(p))
    if rc != 0:
        raise SystemExit(f"launchctl bootstrap 失败（退出码 {rc}），定时任务没装上：{p}")
    return f"已打开：每 {EVERY_MIN} 分钟生成并上传一次手机页（{p}）。日志在 {xlys.path('phone.log')}"


def disable() -> str:
    p = plist_path()
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    if p.exists():
        p.unlink()
    return "已关闭：不再上传。云上还留着最后一版密文；要删就在 Cloudflare 删掉 Worker 和它的 KV 命名空间。"


def status() -> str:
    info = pair_info()
    last = info["last"] or {}
    done = (f"上次 {xlys.fmt_mdhm(last.get('at'))} " + ("上传成功" if last.get("ok") else f"失败：{last.get('error')}")) if last else "还没上传过"
    return (f"网址：{info['url'] or '没设置'}；口令：{'有' if info['passphrase'] else '没有'}；"
            f"定时：{'开（每 ' + str(EVERY_MIN) + ' 分钟）' if info['enabled'] else '关'}；{done}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="心里有数 · 手机页")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup").add_argument("--url")
    for c in ("run", "enable", "disable", "status", "rotate", "password"):
        sub.add_parser(c)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run()
    if a.cmd == "password":
        print(set_password(getpass.getpass("新口令：") if sys.stdin.isatty() else sys.stdin.readline()))
        return 0
    print({"setup": lambda: setup(a.url), "enable": enable, "disable": disable, "status": status, "rotate": rotate}[a.cmd]())
    return 0


if __name__ == "__main__":
    sys.exit(main())
