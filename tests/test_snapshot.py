import json, os, re, shutil, tempfile, threading, unittest.mock as mock
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from helpers import Env
import collect, merge, snapshot

TOKEN = "t-123"
REAL_ICON = snapshot.icon_png
REAL_SECRET_SET = snapshot.secret_set


class FakeWorker(BaseHTTPRequestHandler):
    """cloud/worker.js 的本机替身：PUT 要带对的令牌，存下来；GET 原样给回。"""
    files, puts = {}, []

    def log_message(self, *a):
        pass

    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self.send_response(401); self.end_headers(); return
        name = self.path.lstrip("/")
        FakeWorker.files[name] = body; FakeWorker.puts.append(name)
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")


class SnapshotTests(Env):
    def setUp(self):
        super().setUp()
        self.chaoxi([
            {"id": "R1", "title": "上班打卡", "date": "2026-11-02", "time": "09:00", "repeat_rule": "weekly", "note": "私人备注不该上云"},
            {"id": "S1", "title": "组会", "date": "2026-11-10", "time": "14:00"},
            {"id": "C1", "title": "报名校园创新赛", "date": None},
        ])
        collect.main(["--only", "chaoxi"])
        self.cand_file("20261109-090000.json", [
            {"source": "wechat", "source_ref": "班级群·1", "quote": "11月9日20:00前交 /Users/someone/作业.docx", "title": "交实验报告",
             "type": "due", "dom": "学校", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "@所有人"},
        ])
        merge.main([])
        self.keychain = {"passphrase": "abcd-efgh-jkmn-pqrs-tuvw", "upload-token": TOKEN}
        self.patches = [mock.patch.object(snapshot, "secret_get", side_effect=lambda a: self.keychain.get(a)),
                        mock.patch.object(snapshot, "secret_set", side_effect=lambda a, v: self.keychain.__setitem__(a, v)),
                        mock.patch.object(snapshot, "ITER", 1000), mock.patch.object(snapshot, "icon_png", return_value=b"\x89PNG-test")]
        for p in self.patches:
            p.start()
        self.agents = Path(tempfile.mkdtemp())   # 别碰真的 ~/Library/LaunchAgents 和 launchctl
        os.environ.update(XLYS_LAUNCH_AGENTS_DIR=str(self.agents), XLYS_NO_LAUNCHCTL="1")
        FakeWorker.files, FakeWorker.puts = {}, []
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeWorker)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        for p in self.patches:
            p.stop()
        for k in ("XLYS_LAUNCH_AGENTS_DIR", "XLYS_NO_LAUNCHCTL"):
            os.environ.pop(k, None)
        shutil.rmtree(self.agents, ignore_errors=True)
        super().tearDown()

    def configure(self):
        snapshot.setup(None)
        self.write_config(phone={"url": self.url})

    def page_box(self):
        html = FakeWorker.files["index.html"].decode()
        return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1))

    def test_view_has_groups_and_chaoxi_week_without_private_fields(self):
        v = snapshot.build_view()
        titles = [x["title"] for g in v["groups"] for x in g["items"]]
        self.assertIn("交实验报告", titles)
        days = {d["date"]: [s["title"] for s in d["items"]] for d in v["chaoxi"]["days"]}
        self.assertEqual(sorted(days), [f"2026-11-{d:02d}" for d in range(9, 16)])   # 今天起 7 天
        self.assertIn("组会", days["2026-11-10"])
        self.assertEqual(v["chaoxi"]["todo"], ["报名校园创新赛"])
        reps = {s["title"]: s["rep"] for d in v["chaoxi"]["days"] for s in d["items"]}
        self.assertEqual(reps, {"上班打卡": True, "组会": False})   # 手机页只折叠设了重复的
        item = next(x for g in v["groups"] for x in g["items"] if x["title"] == "交实验报告")
        self.assertTrue(item["due"].startswith("2026-11-09"))       # 手机按当前时间重算“今天/明天”
        dump = json.dumps(v, ensure_ascii=False)
        for leak in ("私人备注", "/Users/", "revision", "occurrence_id", "result_path", "session", '"note"', '"id"'):
            self.assertNotIn(leak, dump)

    def test_clip_removes_local_paths(self):
        """路径中间有空格（Application Support）、$DATA 写法、/var/folders 都要整段去掉，文件名不能残留。"""
        cases = {
            "草稿已备好：/Users/x/Library/Application Support/心里有数/advance/回复王总-报价单.md，你看一眼发出": "草稿已备好：（电脑上的文件），你看一眼发出",
            "见 $DATA/advance/体检 结果.md。": "见 （电脑上的文件）。",
            "存在 /var/folders/ab/T/体检报告.pdf": "存在 （电脑上的文件）",
            "看 ~/Desktop/c.txt（明天前）": "看 （电脑上的文件）（明天前）",
            "file:///Volumes/盘/作业 1.docx": "（电脑上的文件）",
        }
        for raw, want in cases.items():
            self.assertEqual(snapshot._clip(raw), want, raw)
        self.assertEqual(snapshot._clip("没有路径，就原样"), "没有路径，就原样")

    def test_passphrase_normalization_matches_phone(self):
        """手机输入法可能打出全角横线、破折号、全角字母：和 phone.html 的 norm() 一样都认。"""
        for typed in ("ABCD efgh-jkmn-pqrs-tuvw", "abcd－efgh—jkmn–pqrs tuvw", "ａｂｃｄefghjkmnpqrstuvw"):
            self.assertEqual(snapshot.norm_pass(typed), "abcdefghjkmnpqrstuvw", typed)

    def test_no_secret_on_any_command_line(self):
        """同机其他账户能看到别人进程的参数：加密不起子进程，写钥匙串时口令走标准输入。"""
        with mock.patch.object(snapshot.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            snapshot.seal(b"x", "abcd-efgh-jkmn-pqrs-tuvw", b"s" * 16, 1000)
            self.assertFalse(run.called)
            REAL_SECRET_SET("passphrase", "abcd-efgh-jkmn-pqrs-tuvw")
            args, kw = run.call_args
            self.assertEqual(args[0], ["/usr/bin/security", "-i"])
            self.assertNotIn("abcd-efgh", " ".join(args[0]))
            self.assertIn("abcd-efgh-jkmn-pqrs-tuvw", kw["input"])
        with self.assertRaises(ValueError):
            REAL_SECRET_SET("passphrase", 'x" ; delete-keychain')   # 不让奇怪字符混进 security -i 的命令行

    def test_seal_roundtrip_and_tamper(self):
        box = snapshot.seal("今天".encode(), "ABCD-efgh-jkmn-pqrs-tuvw", b"s" * 16, 1000)
        self.assertEqual(snapshot.unseal(box, "abcdefghjkmnpqrstuvw").decode(), "今天")   # 大小写、横线不影响
        with self.assertRaises(ValueError):
            snapshot.unseal(box, "abcd-efgh-jkmn-pqrs-tuvx")
        bad = dict(box, ct=box["ct"][:-4] + ("AAAA" if box["ct"][-4:] != "AAAA" else "BBBB"))
        with self.assertRaises(ValueError):
            snapshot.unseal(bad, "abcd-efgh-jkmn-pqrs-tuvw")

    def test_run_uploads_encrypted_page_then_only_index(self):
        self.configure()
        self.assertEqual(snapshot.run(), 0)
        self.assertEqual(sorted(FakeWorker.puts), ["icon-512.png", "index.html", "manifest.webmanifest"])
        html = FakeWorker.files["index.html"].decode()
        self.assertNotIn("交实验报告", html)          # 云上看不到明文
        self.assertNotIn("__PAYLOAD__", html)
        view = json.loads(snapshot.unseal(self.page_box(), self.keychain["passphrase"]))
        self.assertIn("交实验报告", [x["title"] for g in view["groups"] for x in g["items"]])
        FakeWorker.puts.clear()
        self.assertEqual(snapshot.run(), 0)
        self.assertEqual(FakeWorker.puts, ["index.html"])   # 图标和 manifest 不重复传
        self.assertTrue(snapshot.state()["last"]["ok"])

    def test_wrong_token_is_reported_not_raised(self):
        self.configure()
        self.keychain["upload-token"] = "wrong"
        self.assertEqual(snapshot.run(), 1)
        self.assertEqual(snapshot.state()["last"]["error"], "HTTP 401")
        self.assertIn("失败：HTTP 401", snapshot.status())

    def test_any_failure_is_recorded_and_last_success_kept(self):
        self.configure()
        self.assertEqual(snapshot.run(), 0)
        ok_at = snapshot.state()["last_ok_at"]
        with mock.patch.object(snapshot, "build_view", side_effect=KeyError("groups")):
            self.assertEqual(snapshot.run(), 1)   # 不是网络错也要记下来，配对页才不会停在“已传上去”
        st = snapshot.state()
        self.assertEqual((st["last"]["ok"], st["last_ok_at"]), (False, ok_at))
        self.assertIn("KeyError", st["last"]["error"])
        self.assertEqual(snapshot.pair_info()["last_ok_at"], ok_at)

    def test_unreadable_keychain_is_recorded_not_reported_as_unset(self):
        self.configure()
        del self.keychain["upload-token"]
        self.assertEqual(snapshot.run(), 1)
        self.assertIn("钥匙串", snapshot.state()["last"]["error"])

    def test_enabled_needs_plist_and_launchd_job(self):
        self.assertFalse(snapshot.enabled())
        snapshot.plist_path().write_bytes(b"")
        self.assertTrue(snapshot.enabled())
        with mock.patch.object(snapshot, "_launchctl", return_value=113):   # plist 在，但 launchd 里没有这个任务
            self.assertFalse(snapshot.enabled())

    def test_stale_scan_warns_on_phone(self):
        self.write_config(automation_id="launchd", sources={"wechat": False})
        note = snapshot.build_view()["stale_note"]
        self.assertIn("还没有简报生成记录", note)
        self.assertNotIn("微信", note)
        self.assertNotIn("没跑成", note)

    def test_not_configured(self):
        self.assertEqual(snapshot.run(), 2)
        self.assertFalse(snapshot.pair_info()["ok"])

    def test_setup_keeps_secrets_and_rotate_changes_them(self):
        with self.assertRaises(SystemExit):
            snapshot.setup("http://phone.example.com")   # 只收 https
        snapshot.setup("https://phone.example.com/")
        info = snapshot.pair_info()
        self.assertEqual((info["ok"], info["url"]), (True, "https://phone.example.com"))
        self.assertNotIn("link", info)   # 二维码只放网址：口令放进链接会留在手机浏览记录里
        salt = snapshot.state()["salt"]
        snapshot.setup(None)
        self.assertEqual((snapshot.state()["salt"], self.keychain["passphrase"]), (salt, "abcd-efgh-jkmn-pqrs-tuvw"))
        with mock.patch.object(snapshot, "run", return_value=0) as run:
            self.assertIn("已换新口令并上传", snapshot.rotate())
            run.assert_called_once()                     # 换完马上传一版，新口令立刻能用
        self.assertNotEqual(snapshot.state()["salt"], salt)
        self.assertRegex(self.keychain["passphrase"], r"^([2-9a-hjkmnp-z]{4}-){4}[2-9a-hjkmnp-z]{4}$")

    def test_own_password(self):
        with mock.patch.object(snapshot, "run", return_value=0):
            for bad in ("short1", "has space 123456", "中文口令12345678"):
                with self.assertRaises(SystemExit):
                    snapshot.set_password(bad)
            salt = snapshot.state().get("salt")
            self.assertIn("已换新口令并上传", snapshot.set_password("Ｍｙｏｗｎ-pass2024\n"))   # 全角转半角，去掉换行
        self.assertEqual(self.keychain["passphrase"], "Myown-pass2024")
        self.assertNotEqual(snapshot.state()["salt"], salt)

    def test_icon_is_valid_png(self):
        import struct, zlib
        png = REAL_ICON(64)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", png[16:24])
        n = struct.unpack(">I", png[33:37])[0]
        self.assertEqual((w, h, len(zlib.decompress(png[41:41 + n]))), (64, 64, (1 + 64 * 4) * 64))


if __name__ == "__main__":
    import unittest
    unittest.main()
