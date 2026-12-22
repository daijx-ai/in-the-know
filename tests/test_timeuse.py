"""时间去哪了：凌晨算前一天、分摊不多不少、来源过期后存档还在。全部合成数据。"""
import datetime, os, sqlite3
from helpers import Env
import timeuse, xlys


class TimeuseTest(Env):
    def setUp(self):
        super().setUp()
        self.db = self.tmp / "knowledgeC.db"
        self.sky = self.tmp / "skysight"; self.sky.mkdir()
        con = sqlite3.connect(self.db)
        con.execute("create table ZOBJECT (ZSTREAMNAME text, ZVALUESTRING text, ZSTARTDATE real, ZENDDATE real)")
        con.commit(); con.close()
        os.environ.update(XLYS_KNOWLEDGE_DB=str(self.db), XLYS_SKYSIGHT_DIR=str(self.sky))
        xlys.write_json(xlys.data_dir() / "timeuse" / "rules.json", {
            "rules": [["零散", "^其他"], ["写报告", "报告"], ["聊天", "聊天|群"]],
            "app_categories": {"chat.app": "聊天"}})

    def tearDown(self):
        os.environ.pop("XLYS_KNOWLEDGE_DB", None); os.environ.pop("XLYS_SKYSIGHT_DIR", None); super().tearDown()

    def use(self, app, start, minutes):
        """start 是北京时间 'YYYY-MM-DD HH:MM'。"""
        t = datetime.datetime.strptime(start, "%Y-%m-%d %H:%M").replace(tzinfo=xlys.TZ).timestamp() - timeuse.MAC_EPOCH
        con = sqlite3.connect(self.db)
        con.execute("insert into ZOBJECT values ('/app/usage', ?, ?, ?)", (app, t, t + minutes * 60))
        con.commit(); con.close()

    def summary(self, start, title, sections):
        """start 是北京时间；文件名按来源的写法用 UTC。sections: [(小标题, 正文字数)]"""
        utc = datetime.datetime.strptime(start, "%Y-%m-%d %H:%M") - datetime.timedelta(hours=8)
        body = "".join(f"### {h}\n\n{'字' * n}\n\n" for h, n in sections)
        (self.sky / f"{utc:%Y-%m-%dT%H-%M}-00-abcd-10min-memory-summary.md").write_text(
            f"---\ntitle: {title}\n---\n\n## Recording summary\n\n{body}## Citations\n\n- {'x' * 500}\n", encoding="utf-8")

    def day(self, d):
        timeuse._last_archive = 0
        return next(x for x in timeuse.view()["days"] if x["d"] == d)

    def test_after_midnight_counts_as_previous_day(self):
        self.use("doc.app", "2026-11-09 01:00", 10)
        self.use("doc.app", "2026-11-09 04:00", 10)
        timeuse._last_archive = 0
        days = {d["d"]: sum(d["cats"].values()) for d in timeuse.view()["days"]}
        self.assertEqual(days, {"2026-11-08": 10.0, "2026-11-09": 10.0})

    def test_split_keeps_total_and_ignores_citations(self):
        self.use("doc.app", "2026-11-09 10:00", 10)
        self.summary("2026-11-09 10:00", "写报告和聊天", [("课程报告", 300), ("群聊天", 100), ("其他活动", 40)])
        d = self.day("2026-11-09")
        self.assertAlmostEqual(sum(d["cats"].values()), 10.0, places=1)
        # 聊天应用一秒没在前台，这一格不能记到聊天上；零散并进主项
        self.assertEqual(list(d["cats"]), ["写报告"])

    def test_app_category_capped_by_real_foreground_time(self):
        self.use("doc.app", "2026-11-09 10:00", 8)
        self.use("chat.app", "2026-11-09 10:08", 2)
        self.summary("2026-11-09 10:00", "写报告和聊天", [("课程报告", 100), ("群聊天", 300)])
        d = self.day("2026-11-09")
        self.assertAlmostEqual(d["cats"]["聊天"], 2.0, places=1)
        self.assertAlmostEqual(d["cats"]["写报告"], 8.0, places=1)

    def test_no_summary_falls_back_to_app(self):
        self.use("chat.app", "2026-11-09 10:00", 6)
        self.use("doc.app", "2026-11-09 10:06", 4)
        d = self.day("2026-11-09")
        self.assertEqual(d["cats"], {"聊天": 6.0, timeuse.UNKNOWN: 4.0})

    def test_archive_survives_source_expiry(self):
        self.use("doc.app", "2026-11-09 10:00", 10)
        self.summary("2026-11-09 10:00", "写报告", [("课程报告", 100)])
        self.assertEqual(self.day("2026-11-09")["cats"], {"写报告": 10.0})
        # 两个来源都过期清空了
        con = sqlite3.connect(self.db); con.execute("delete from ZOBJECT"); con.commit(); con.close()
        for p in self.sky.iterdir(): p.unlink()
        self.assertEqual(self.day("2026-11-09")["cats"], {"写报告": 10.0})

    def test_unreadable_usage_is_reported_not_hidden(self):
        self.use("doc.app", "2026-11-09 10:00", 10)
        self.day("2026-11-09")
        os.environ["XLYS_KNOWLEDGE_DB"] = str(self.tmp / "不存在.db")
        timeuse._last_archive = 0
        v = timeuse.view()
        self.assertFalse(v["sources"]["usage"]["ok"])
        self.assertTrue(v["sources"]["usage"]["last_ok"])   # 上次读成功的时间还留着，页面靠它说“记到几点”
        self.assertEqual(len(v["days"]), 1)   # 存下来的那天还在
