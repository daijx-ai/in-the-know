"""考试排期：没做完自动往后排、时间不够砍最不值分的、按实际做完的量调整；和总账、朝夕两边对得上。"""
import datetime as dt
import json, os, unittest
from unittest import mock
from helpers import Env
import app, brief, study, xlys

D = dt.date
EXAMS = [{"id": "jr", "name": "金融", "at": "2026-11-13T13:30:00+08:00"}, {"id": "zn", "name": "智能", "at": "2026-11-15T09:00:00+08:00"}]


def blocks(**n):
    return [{"id": f"{e}{i}", "exam": e, "title": f"第 {i} 块", "how": f"课件第 {i} 页", "worth": 10 - i} for e, k in n.items() for i in range(1, k + 1)]


def doc(bs, per_day=2, **kw):
    return {"exams": EXAMS, "blocks": bs, "per_day": per_day if isinstance(per_day, dict) else {"default": per_day}, **kw}


class PlanTests(unittest.TestCase):
    TODAY = D(2026, 11, 9)

    def plan(self, d, pins=None, ids=None):
        return study.plan(d, ids or [b["id"] for b in d["blocks"]], pins or {}, self.TODAY)

    def test_every_block_lands_before_its_exam_within_capacity(self):
        d = doc(blocks(jr=5, zn=5))
        dates, cut = self.plan(d)
        self.assertEqual((len(dates), cut), (10, []))
        self.assertTrue(all(v < study._day(EXAMS[0 if k.startswith("jr") else 1]["at"]) for k, v in dates.items()))
        per = {}
        for v in dates.values(): per[v] = per.get(v, 0) + 1
        self.assertTrue(all(n <= study.capacity(d, day) for day, n in per.items()), per)
        self.assertEqual(sorted((k for k in dates if k[:2] == "jr"), key=lambda k: dates[k]), [f"jr{i}" for i in range(1, 6)], "一门课里按写的顺序来")

    def test_not_enough_time_cuts_the_least_valuable(self):
        """金融考前只有 4 天 × 1 块：7 块里留最值分的 4 块。"""
        dates, cut = self.plan(doc(blocks(jr=7), per_day=1))
        self.assertEqual(sorted(dates), ["jr1", "jr2", "jr3", "jr4"])
        self.assertEqual(sorted(cut), ["jr5", "jr6", "jr7"])

    def test_near_exam_is_not_starved_by_the_later_one(self):
        """两门加起来刚好排满时，先考的必须排完。"""
        dates, cut = self.plan(doc(blocks(jr=4, zn=2), per_day=1))
        self.assertEqual(cut, [], (dates, cut))
        self.assertTrue(all(dates[f"jr{i}"] < D(2026, 11, 13) for i in range(1, 5)))

    def test_later_exam_waits_when_there_is_room_after_the_near_one(self):
        """后一门在前一门考完后还很宽裕：考前不插进来，空出的日子留给没做完的；不宽裕就提前穿插。"""
        far = {"id": "web", "name": "WEB", "at": "2026-11-20T13:30:00+08:00"}
        d = doc(blocks(jr=5, web=4)); d["exams"] = [EXAMS[0], far]
        dates, cut = self.plan(d)
        self.assertEqual(cut, [])
        self.assertTrue(all(v >= D(2026, 11, 13) for k, v in dates.items() if k.startswith("web")), dates)
        d = doc(blocks(jr=5, web=12)); d["exams"] = [EXAMS[0], far]
        dates, cut = self.plan(d)
        self.assertEqual(cut, [])
        self.assertTrue(any(v < D(2026, 11, 13) for k, v in dates.items() if k.startswith("web")), dates)

    def test_eve_block_and_own_choice_are_kept(self):
        bs = blocks(jr=3); bs[2]["eve"] = True
        dates, _ = self.plan(doc(bs), pins={"jr1": D(2026, 11, 11)})
        self.assertEqual((dates["jr3"], dates["jr1"]), (D(2026, 11, 12), D(2026, 11, 11)))

    def test_capacity_follows_what_he_really_does(self):
        log = [{"date": "2026-11-07", "planned": 4, "done": 1}, {"date": "2026-11-08", "planned": 4, "done": 1}]
        self.assertEqual(study.capacity(doc([], per_day=4), self.TODAY), 4)
        self.assertEqual(study.capacity(doc([], per_day=4, log=log[:1]), self.TODAY), 4, "只有一天的数据先不下结论")
        self.assertEqual(study.capacity(doc([], per_day=4, log=log), self.TODAY), 1)
        self.assertEqual(study.capacity(doc([], per_day={"default": 3, "2026-11-08..2026-11-10": 1, "2026-11-11": 0}), self.TODAY), 1)
        self.assertEqual(study.capacity(doc([], per_day={"default": 3, "2026-11-11": 0}), D(2026, 11, 11)), 0)
        self.assertEqual(study.capacity(doc([], per_day=3), D(2026, 11, 13)), 2, "考试当天少排一块")


class SyncTests(Env):
    def setUp(self):
        super().setUp()
        self.write_config(sources={"chaoxi": True})
        self.save(doc(blocks(jr=5, zn=3)))

    def save(self, d):
        (self.data / "study.json").write_text(json.dumps(d, ensure_ascii=False))

    def at(self, t):
        os.environ["XLYS_NOW"] = t

    def sync(self):
        self.assertEqual(study.main(["sync"]), 0)
        return study.load()

    def refresh(self):
        """和点 ↻ 一样：先读朝夕再重排。"""
        import collect, merge
        collect.main(["--only", "chaoxi"]); merge.main(["--keep-going"])
        return self.sync()

    def cards(self):
        return {x["title"]: x for g in brief.build()["groups"] for x in g["items"]}

    def in_chaoxi(self):
        return {i["title"]: i for i in self.cx()["items"]}

    def test_today_in_menu_and_two_days_in_chaoxi(self):
        d = self.sync()
        today = [k for k, v in d["plan"].items() if v == "2026-11-09"]
        self.assertEqual(len(today), 2)
        cards = self.cards()
        self.assertEqual(len(cards), 2, "菜单栏只摆今天的")
        card = cards["金融：第 1 块"]
        self.assertEqual((card["you"], card["when"]), ("课件第 1 页", "已排 今天"))
        cx = self.in_chaoxi()
        self.assertEqual(sorted(i["date"] for i in cx.values()), ["2026-11-09"] * 2 + ["2026-11-10"] * 2)
        self.assertTrue(all(not i.get("time") for i in cx.values()), "不定钟点")
        self.assertEqual(app.load_undo(), [], "自动排的不占撤销")
        n = len(self.cx()["calls"])
        self.sync()
        self.assertEqual([c for c in self.cx()["calls"][n:] if c.get("mode") in ("--capture", "--change")], [], "没变化就不重写")
        self.assertIn("今天复习 2 块，还剩 2 块。金融 11/13 考，还差 5 块", brief.build()["study"]["line"])

    def test_unfinished_rolls_over_without_debt(self):
        d = self.sync()
        first, second = d["today"]["ids"]
        by = {b["id"]: b for b in d["blocks"]}
        brief.act(study.iid(by[first]), "done")
        self.assertIn("还剩 1 块", brief.build()["study"]["line"])
        self.at("2026-11-10T08:00:00+08:00")
        d = self.sync()
        self.assertEqual(d["log"], [{"date": "2026-11-09", "planned": 2, "done": 1}])
        self.assertGreaterEqual(d["plan"][second], "2026-11-10")
        self.assertNotIn(first, d["plan"])
        b = brief.build()
        self.assertFalse(any(x["overdue"] for g in b["groups"] for x in g["items"]), "没做完的不算过点")
        self.assertFalse(any(self.ledger()["items"][study.iid(x)].get("change") for x in d["blocks"] if study.iid(x) in self.ledger()["items"]))
        item = self.in_chaoxi()[f"金融：第 {second[-1]} 块" if second[:2] == "jr" else f"智能：第 {second[-1]} 块"]
        self.assertEqual(item["date"], d["plan"][second], "朝夕里那条跟着挪")

    def test_tick_in_chaoxi_counts(self):
        d = self.sync()
        s = self.cx()
        it = next(i for i in s["items"] if i["title"] == "金融：第 1 块")
        it["completed"] = True
        self.cx_state.write_text(json.dumps(s, ensure_ascii=False))
        self.at("2026-11-09T10:00:00+08:00")
        d = self.refresh()
        self.assertTrue(next(b for b in d["blocks"] if b["id"] == "jr1").get("done_at"))
        self.assertNotIn("jr1", d["plan"])

    def test_moved_by_him_stays_and_deleted_is_not_put_back(self):
        d = self.sync()
        i = study.iid(next(b for b in d["blocks"] if b["id"] == "jr1"))
        brief.act(i, "reschedule", {"when": "date", "date": "2026-11-12"})
        self.at("2026-11-09T11:00:00+08:00")
        self.assertEqual(self.refresh()["plan"]["jr1"], "2026-11-12")
        s = self.cx()
        s["items"] = [x for x in s["items"] if x["title"] != "金融：第 2 块"]
        self.cx_state.write_text(json.dumps(s, ensure_ascii=False))
        self.at("2026-11-09T12:00:00+08:00")
        self.refresh(); self.refresh()
        self.assertNotIn("金融：第 2 块", self.in_chaoxi())

    def test_cut_blocks_leave_the_list_and_are_named(self):
        self.save(doc(blocks(jr=5), per_day={"default": 1}))
        d = self.sync()
        self.assertEqual(d["cut"], ["jr5"])
        self.assertIn("时间不够，先不做 1 块：金融：第 5 块", brief.build()["study"]["line"])
        # 接着两天一块没做：再砍，已经进过总账的也要退出来
        for day in ("10", "11", "12"):
            self.at(f"2026-11-{day}T08:00:00+08:00")
            d = self.sync()
        self.assertEqual([k for k in d["plan"]], ["jr1"])
        self.assertEqual(list(self.cards()), ["金融：第 1 块"])

    def test_without_chaoxi(self):
        with mock.patch.object(xlys, "find_chaoxi", return_value=None), mock.patch.object(app, "chaoxi_run", side_effect=AssertionError("没装朝夕")):
            self.write_config(chaoxi_bin=None, sources={})
            self.sync()
            self.assertEqual(len(self.cards()), 2)
            i = study.iid({"exam": "jr", "id": "jr1"})
            brief.act(i, "reschedule", {"when": "tomorrow"})
            self.assertEqual(self.sync()["plan"]["jr1"], "2026-11-10")
            self.at("2026-11-11T08:00:00+08:00")
            self.assertGreaterEqual(self.sync()["plan"]["jr1"], "2026-11-11", "挪到的那天也过了，回到自动排")
            self.assertFalse(any(c["overdue"] for c in self.cards().values()))

    def test_bad_file_says_what_to_fix(self):
        self.save(doc([{"id": "a", "exam": "没有", "title": "x"}]))
        self.assertEqual(study.main(["sync"]), 1)
        self.assertEqual(len(study.check(study.load())), 2)

    def test_after_the_exam_nothing_is_left(self):
        self.sync()
        self.at("2026-11-16T08:00:00+08:00")
        d = self.sync()
        self.assertEqual(d["plan"], {})
        self.assertEqual(self.cards(), {})
        self.assertIsNone(brief.build()["study"])


if __name__ == "__main__":
    unittest.main()
