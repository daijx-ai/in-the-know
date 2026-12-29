"""邮箱来源：用代码现造一个和「邮件」应用 Envelope Index 同结构的合成 SQLite 库。全部是合成数据。"""
import datetime as dt, hashlib, json, sqlite3, subprocess
from unittest import mock
from helpers import Env
import collect, xlys

TZ = xlys.TZ
G, Q = "AAAA-GMAIL", "BBBB-QQ"


def ts(s):
    return int(dt.datetime.fromisoformat(s).timestamp())


class MailDB:
    """最小同结构库：messages / subjects / summaries / addresses / recipients / mailboxes / labels。"""
    def __init__(self, path):
        self.path = path
        c = self.c = sqlite3.connect(path)
        c.executescript("""
        CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT, total_count INTEGER);
        CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
        CREATE TABLE summaries (ROWID INTEGER PRIMARY KEY, summary TEXT);
        CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
        CREATE TABLE senders (ROWID INTEGER PRIMARY KEY, contact_identifier TEXT, bucket INTEGER, user_initiated INTEGER);
        CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, message_id INTEGER, sender INTEGER, subject_prefix TEXT,
            subject INTEGER, summary INTEGER, date_sent INTEGER, date_received INTEGER, mailbox INTEGER,
            flags INTEGER, read INTEGER, deleted INTEGER);
        CREATE TABLE recipients (ROWID INTEGER PRIMARY KEY, message INTEGER, address INTEGER, type INTEGER, position INTEGER);
        CREATE TABLE labels (message_id INTEGER, mailbox_id INTEGER);
        """)
        self.box = {}
        for url in [f"imap://{G}/INBOX", f"imap://{G}/%5BGmail%5D/Sent%20Mail", f"imap://{G}/%5BGmail%5D/All%20Mail",
                    f"imap://{G}/%5BGmail%5D/Spam", f"imap://{G}/%5BGmail%5D/Trash", f"imap://{G}/%5BGmail%5D/Drafts",
                    f"imap://{Q}/INBOX", f"imap://{Q}/%E5%B7%B2%E5%8F%91%E9%80%81", f"imap://{Q}/%E5%9E%83%E5%9C%BE%E9%82%AE%E4%BB%B6",
                    f"imap://{Q}/%E8%8D%89%E7%A8%BF%E7%AE%B1", f"imap://{Q}/Deleted%20Messages", f"local://{G}/Outbox"]:
            self.box[url.split("/", 3)[2] + "/" + url.split("/", 3)[3]] = c.execute(
                "INSERT INTO mailboxes(url, total_count) VALUES (?, 0)", (url,)).lastrowid

    def addr(self, a, name=""):
        r = self.c.execute("SELECT ROWID FROM addresses WHERE address=?", (a,)).fetchone()
        return r[0] if r else self.c.execute("INSERT INTO addresses(address, comment) VALUES (?, ?)", (a, name)).lastrowid

    def msg(self, box, at, frm, to, subject, summary=None, labels=(), deleted=0, read=1, mid=None):
        s = self.c.execute("INSERT INTO subjects(subject) VALUES (?)", (subject,)).lastrowid
        su = self.c.execute("INSERT INTO summaries(summary) VALUES (?)", (summary,)).lastrowid if summary else None
        mid = mid if mid is not None else int(hashlib.sha1(f"{subject}{at}".encode()).hexdigest()[:12], 16)
        rid = self.c.execute(
            "INSERT INTO messages(message_id, sender, subject_prefix, subject, summary, date_sent, date_received, mailbox, flags, read, deleted)"
            " VALUES (?,?,?,?,?,?,?,?,0,?,?)",
            (mid, self.addr(*frm), "", s, su, ts(at) - 5, ts(at), self.box[box], read, deleted)).lastrowid
        for i, a in enumerate(to):
            self.c.execute("INSERT INTO recipients(message, address, type, position) VALUES (?,?,0,?)", (rid, self.addr(a), i))
        for lb in labels:
            self.c.execute("INSERT INTO labels(message_id, mailbox_id) VALUES (?, ?)", (rid, self.box[lb]))
        return rid

    def close(self):
        self.c.commit(); self.c.close()


ME_G, ME_Q = "me@example.com", "123456789@qq.com"
ALL, GIN, GSENT = f"{G}/%5BGmail%5D/All%20Mail", f"{G}/INBOX", f"{G}/%5BGmail%5D/Sent%20Mail"
QIN, QSENT = f"{Q}/INBOX", f"{Q}/%E5%B7%B2%E5%8F%91%E9%80%81"
HISTORY_SQL = "SELECT m.ROWID, m.mailbox, a.address FROM messages m JOIN addresses a ON a.ROWID = m.sender"


class MailTests(Env):
    def setUp(self):
        super().setUp()
        self.store = self.tmp / "Mail" / "V10" / "MailData" / "Envelope Index"
        self.store.parent.mkdir(parents=True)
        self.write_config(sources={"mail": True}, mail={"store": str(self.store), "open_app": True, "sync_wait": 1})

    def build(self, newest="2026-11-09T08:00:00+08:00"):
        db = MailDB(self.store)
        # Gmail：邮件挂在 All Mail，收件箱 / 已发送是标签
        db.msg(ALL, newest, ("teacher@school.edu", "王老师"), [ME_G], "实验报告提交截止改到 11/12",
               "各位同学：实验报告截止改为 11 月 12 日 24:00，验证码 556677 请勿外传", labels=[GIN])
        db.msg(ALL, "2026-11-08T21:00:00+08:00", (ME_G, "我"), ["ta@school.edu"], "运筹学作业 3 提交", labels=[GSENT])
        db.msg(ALL, "2026-11-07T10:00:00+08:00", ("ads@shop.com", ""), [ME_G], "广告：双十一", labels=[f"{G}/%5BGmail%5D/Spam"])
        db.msg(ALL, "2026-11-07T11:00:00+08:00", ("x@y.com", ""), [ME_G], "已进垃圾箱的", labels=[GIN, f"{G}/%5BGmail%5D/Trash"])
        db.msg(ALL, "2026-11-07T12:00:00+08:00", (ME_G, ""), ["z@y.com"], "草稿一封", labels=[f"{G}/%5BGmail%5D/Drafts"])
        db.msg(ALL, "2026-11-07T13:00:00+08:00", ("x@y.com", ""), [ME_G], "标了已删除", labels=[GIN], deleted=1)
        db.msg(ALL, "2026-11-08T13:00:00+08:00", ("x@y.com", ""), [ME_G], "只归档没在收件箱")
        db.msg(ALL, "2026-10-20T13:00:00+08:00", ("x@y.com", ""), [ME_G], "太早了", labels=[GIN])
        db.msg(f"{G}/Outbox", "2026-11-08T14:00:00+08:00", (ME_G, ""), ["z@y.com"], "还在发件箱")
        # 同一封在 All Mail 和 INBOX 各一行（同 message_id）：只算一封
        db.msg(ALL, "2026-11-08T09:00:00+08:00", ("svc@cloud.com", "算力平台"), [ME_G], "账号已开通", mid=4242)
        db.msg(GIN, "2026-11-08T09:00:00+08:00", ("svc@cloud.com", "算力平台"), [ME_G], "账号已开通", mid=4242)
        # QQ：普通 IMAP，中文文件夹名
        db.msg(QIN, "2026-11-08T08:30:00+08:00", ("invoice@corp.cn", "财务"), [ME_Q], "电子发票已开具", "发票号码 12345678")
        db.msg(QSENT, "2026-11-08T22:00:00+08:00", (ME_Q, "我"), ["hr@corp.cn"], "实习证明材料")
        db.msg(f"{Q}/%E5%9E%83%E5%9C%BE%E9%82%AE%E4%BB%B6", "2026-11-08T07:00:00+08:00", ("s@p.com", ""), [ME_Q], "中奖了")
        db.msg(f"{Q}/%E8%8D%89%E7%A8%BF%E7%AE%B1", "2026-11-08T07:10:00+08:00", (ME_Q, ""), ["a@b.com"], "QQ 草稿")
        db.msg(f"{Q}/Deleted%20Messages", "2026-11-08T07:20:00+08:00", ("a@b.com", ""), [ME_Q], "QQ 已删除")
        db.close()

    def run_mail(self):
        with mock.patch.object(collect.subprocess, "run", wraps=subprocess.run) as run:
            collect.main(["--only", "mail"])
        self.assertFalse(any(c.args and c.args[0] and c.args[0][0] in ("open", "pgrep") for c in run.call_args_list),
                         "测试环境里不执行 open")
        row = [r for r in xlys.read_jsonl(self.data / "scanlog.jsonl") if r["source"] == "mail"][-1]
        snap = xlys.read_json(self.data / "raw" / "mail" / "latest.json")
        return row, snap

    def test_ok_dedupe_and_filters(self):
        self.build()
        before = self.store.read_bytes()
        row, snap = self.run_mail()
        self.assertEqual(row["state"], "ok")
        self.assertEqual(row["found"], 0)
        self.assertEqual(row["range"], "2 个邮箱 · 收件箱 + 已发送 · 最近 7 天")
        self.assertEqual(row["read"], "收 3 封、发 2 封")
        self.assertIn("me***@example.com 最新一封 11/9", row["note"])
        self.assertIn("12***@qq.com 最新一封", row["note"])
        self.assertFalse(snap["stale"]); self.assertEqual(snap["days"], 7)
        self.assertIn("generated", snap)
        acc = {a["account"]: a for a in snap["accounts"]}
        self.assertEqual({k: (v["inbox"], v["sent"]) for k, v in acc.items()},
                         {"me***@example.com": (2, 1), "12***@qq.com": (1, 1)})
        subj = [m["subject"] for m in snap["messages"]]
        self.assertEqual(subj.count("账号已开通"), 1, "All Mail 和 INBOX 各一行的同一封要去重")
        for bad in ("广告：双十一", "已进垃圾箱的", "草稿一封", "标了已删除", "只归档没在收件箱", "太早了", "还在发件箱",
                    "中奖了", "QQ 草稿", "QQ 已删除"):
            self.assertNotIn(bad, subj)
        by = {m["subject"]: m for m in snap["messages"]}
        self.assertEqual(by["实习证明材料"]["box"], "sent", "中文“已发送”文件夹")
        self.assertEqual(by["运筹学作业 3 提交"]["box"], "sent")
        self.assertEqual(by["运筹学作业 3 提交"]["to"], ["ta@school.edu"])
        t = by["实验报告提交截止改到 11/12"]
        self.assertEqual((t["box"], t["from"], t["at"]), ("inbox", {"name": "王老师", "email": "teacher@school.edu"}, "2026-11-09T08:00:00+08:00"))
        self.assertNotIn("556677", t["snippet"]); self.assertLessEqual(len(t["snippet"]), 200)
        self.assertNotIn("12345678", by["电子发票已开具"]["snippet"])
        self.assertEqual(by["实习证明材料"]["snippet"], "")
        self.assertEqual(self.store.read_bytes(), before, "只读：库文件一个字节都不变")

    def test_account_fallback_name(self):
        db = MailDB(self.store)   # 没有已发送、收件人也分散：推不出地址
        db.msg(QIN, "2026-11-08T08:00:00+08:00", ("a@b.com", ""), ["x1@qq.com"], "甲")
        db.msg(QIN, "2026-11-08T09:00:00+08:00", ("a@b.com", ""), ["x2@qq.com"], "乙")
        db.msg(QIN, "2026-11-08T10:00:00+08:00", ("a@b.com", ""), ["x3@qq.com"], "丙")
        db.close()
        row, snap = self.run_mail()
        self.assertEqual([a["account"] for a in snap["accounts"]], ["账号1"])

    def read_traced(self, db):
        queries = []
        db.c.set_trace_callback(queries.append)
        got = collect.mail_read(db.c, 7)
        return got, queries.count(HISTORY_SQL)

    def test_no_sent_mailbox_skips_history(self):
        for has_labels in (True, False):
            for has_inbox in (True, False):
                with self.subTest(labels=has_labels, inbox=has_inbox):
                    db = MailDB(":memory:")
                    self.addCleanup(db.c.close)
                    for bid, url in db.c.execute("SELECT ROWID, url FROM mailboxes").fetchall():
                        if collect.mail_box_kind(url) == "sent":
                            db.c.execute("DELETE FROM mailboxes WHERE ROWID=?", (bid,))
                    if not has_labels:
                        db.c.execute("DROP TABLE labels")
                    if has_inbox:
                        db.msg(QIN, "2026-11-08T08:00:00+08:00", ("teacher@example.com", ""),
                               [ME_Q], "收件人推断账号")
                        db.msg(QIN, "2020-01-01T08:00:00+08:00", ("old@example.com", ""), [], "旧邮件")
                    got, history_calls = self.read_traced(db)
                    self.assertEqual(history_calls, 0, "无 Sent 信箱时不查询全量发件人历史")
                    self.assertEqual([a["account"] for a in got["accounts"]],
                                     [collect.mail_mask(ME_Q)] if has_inbox else [])
                    self.assertEqual(len(got["messages"]), int(has_inbox))

    def test_sent_aliases_and_label_only_keep_history(self):
        for alias in sorted(collect.MAIL_SENT):
            with self.subTest(alias=alias):
                db = MailDB(":memory:")
                self.addCleanup(db.c.close)
                db.c.execute("DELETE FROM mailboxes WHERE ROWID=?", (db.box[QSENT],))
                db.c.execute("UPDATE mailboxes SET url=? WHERE ROWID=?",
                             (f"local:///{alias.upper()}", db.box[GSENT]))
                # Sent 只作标签；跨账号、无账号的 Sent 也保持原来的历史统计。
                db.msg(QIN, "2026-11-08T08:00:00+08:00", ("teacher@example.com", ""), [ME_Q], "近期收件")
                db.msg(ALL, "2020-01-01T08:00:00+08:00", ("Alias@example.com", ""), [], "历史发件",
                       labels=[GSENT, GSENT], deleted=1)
                got, history_calls = self.read_traced(db)
                self.assertEqual(history_calls, 1)
                by_account = {a["account"]: a for a in got["accounts"]}
                self.assertIn("al***@example.com", by_account)
                self.assertEqual(by_account["al***@example.com"]["sent"], 0)

    def test_empty_accounts_with_sent_still_query_history(self):
        db = MailDB(":memory:")
        self.addCleanup(db.c.close)
        got, history_calls = self.read_traced(db)
        self.assertEqual(history_calls, 1)
        self.assertEqual(got, {"accounts": [], "messages": [], "newest": None})

    def test_no_sent_still_reports_bad_address_schema(self):
        db = MailDB(":memory:")
        self.addCleanup(db.c.close)
        db.c.execute("DELETE FROM mailboxes")
        db.c.execute("ALTER TABLE addresses RENAME COLUMN address TO missing_address")
        with self.assertRaisesRegex(sqlite3.OperationalError, "a.address"):
            collect.mail_read(db.c, 7)

    def test_stale_warn(self):
        self.build(newest="2026-11-05T08:00:00+08:00")
        self.write_config(sources={"mail": True}, mail={"store": str(self.store), "open_app": True})
        # 把其他邮件都挪到 11/5 之前：最新一封就是 11/5
        c = sqlite3.connect(self.store)
        c.execute("UPDATE messages SET date_received = MIN(date_received, ?), date_sent = MIN(date_sent, ?)",
                  (ts("2026-11-05T08:00:00+08:00"),) * 2)
        c.commit(); c.close()
        row, snap = self.run_mail()
        self.assertEqual(row["state"], "warn")
        self.assertTrue(row["note"].startswith("邮件应用最新一封是 11/5，可能没在同步；这轮的‘没查到’不算数"))
        self.assertTrue(snap["stale"])

    def test_missing_store_fail(self):
        row, snap = self.run_mail()
        self.assertEqual(row["state"], "fail")
        self.assertIn("没找到邮件应用的索引", row["note"])
        self.assertIsNone(snap)

    def test_denied_mail_directory_reports_permission(self):
        self.write_config(sources={"mail": True}, mail={"open_app": True})
        with mock.patch.object(collect.Path, "home", return_value=self.tmp), \
             mock.patch.object(collect.Path, "iterdir", side_effect=PermissionError("Operation not permitted")):
            row, snap = self.run_mail()
        self.assertEqual(row["state"], "fail")
        self.assertIn("完全磁盘访问权限", row["note"])
        self.assertIsNone(snap)

    def test_off_means_no_row(self):
        self.build()
        self.write_config(mail={"store": str(self.store)})
        collect.main(["--only", "mail"])
        self.assertFalse(any(r["source"] == "mail" for r in xlys.read_jsonl(self.data / "scanlog.jsonl")))
        self.assertFalse((self.data / "raw" / "mail").exists())

    def test_readonly_connection(self):
        self.build()
        conn = collect.mail_open_ro(self.store)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM messages")
        conn.close()

    def test_box_kinds(self):
        k = collect.mail_box_kind
        self.assertEqual(k(f"imap://{Q}/Sent%20Messages"), "sent")
        self.assertEqual(k(f"imap://{Q}/%E5%B7%B2%E5%8F%91%E9%80%81"), "sent")
        self.assertEqual(k(f"imap://{G}/%5BGmail%5D/All%20Mail"), "other")
        self.assertEqual(k(f"imap://{Q}/Junk"), "skip")
        self.assertEqual(k("local://x/Outbox"), "skip")

    def test_wake_skipped_in_test_env(self):
        with mock.patch.object(collect.subprocess, "run") as run:
            msg = collect.mail_wake({"mail": {"open_app": True}}, self.store)
        run.assert_not_called()
        self.assertIn("测试环境", msg)


if __name__ == "__main__":
    import unittest; unittest.main()
