"""Read-only CI credentials. Localhost HTTP, a fresh SQLite DB and real Edge."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from server import WorkbenchServer
from workbench import Store


class NoticeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        server = WorkbenchServer(("127.0.0.1", 0), Store(Path(temp.name) / "demo.sqlite3"))
        self.url = "http://127.0.0.1:" + str(server.server_port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(channel="msedge", headless=True)
        self.addCleanup(browser.close)
        self.page = browser.new_page(locale="zh-CN", timezone_id="Asia/Hong_Kong")
        self.page.set_default_timeout(10000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(self.url + "/#tracking")
        self.assertIn("Edg/", self.page.evaluate("navigator.userAgent"))
        self.common = {"company": "虚构海湾信息科技有限公司", "title": "软件开发实习生"}

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def add(self, code, location, status, **other):
        response = self.page.request.post(self.url + "/api/application", data=dict(
            self.common, requisition=code, location=location, submitted_at="2026-12-01",
            status=status, **other))
        self.assertTrue(response.ok)
        return str(response.json()["application"]["id"])

    def state(self):
        return self.page.request.get(self.url + "/api/state").json()["applications"]

    def preview(self, code, body):
        self.page.reload()
        self.page.locator("[data-tab=tracking]").click()
        for field, value in dict(self.common, requisition=code, text=body,
                                 received_at="2026-12-15 09:00").items():
            self.page.locator("#notice-" + field).fill(value)
        with self.page.expect_response("**/api/notice/preview") as event:
            self.page.get_by_role("button", name="解析并预览", exact=True).click()
        self.assertTrue(event.value.ok)
        return event.value.json()

    def test_cancel_with_uncertain_time(self):
        self.add("HK1", "香港", "interview", interview_at="2026-12-17 15:00",
                 interview_reply_by="2026-12-16 18:00")
        before = self.state()
        for zone in ("CST", "GMT+29:00"):
            with self.subTest(zone=zone):
                stamp = "2026-12-18 14:00 " + zone
                result = self.preview("HK1", "Your interview has been cancelled.\nDate/Time: " + stamp + ".")
                self.assertTrue(result["notice"]["requires_review"])
                self.assertFalse(result["notice"]["interview_cancelled"])
                self.assertIsNone(result["match"]["match_id"])
                for name in ("target", "status", "interview_at", "interview_reply_by"):
                    expect(self.page.locator("#review-" + name)).to_have_value("")
                section = self.page.locator("section.details").filter(has=self.page.locator("#review-target")).last
                evidence = section.locator("summary").filter(has_text="判断证据")
                if evidence.count() and not evidence.evaluate("e => e.parentElement.open"):
                    evidence.click()
                self.assertIn(stamp, section.inner_text())
                self.assertEqual(before, self.state())

    def test_same_name_narrow_view_and_cancel(self):
        a = self.add("HK1", "香港", "interview")
        b = self.add("SZ2", "深圳", "waiting")
        before = self.state()
        body = "Interview invitation. Date/Time: 2026-12-19 10:00 HKT."
        self.assertTrue(self.preview("", body)["match"]["ambiguous"])
        target = self.page.locator("#review-target")
        summary = self.page.locator("#review-selected-target")
        expect(target).to_have_value("")
        for width in (320, 390):
            self.page.set_viewport_size({"width": width, "height": 850})
            for value, label in ((a, "香港 · 面试"), (b, "深圳 · 待反馈")):
                target.select_option(value)
                expect(summary).to_contain_text("#" + value + " · " + label)
                expect(summary).to_contain_text(self.common["company"])
                expect(summary).to_be_visible()
                self.assertTrue(summary.evaluate("""e => e.scrollWidth <= e.clientWidth + 1 &&
                    e.scrollHeight <= e.clientHeight + 1 && e.getBoundingClientRect().right <= innerWidth + 1"""))
            target.select_option("")
            expect(summary).to_be_hidden()
        self.preview("HK1", body)
        expect(target).to_have_value(a)
        target.select_option(b)
        dialogs, writes = [], []
        self.page.on("request", lambda r: writes.append(r.url) if "/api/notice/apply" in r.url else None)
        self.page.once("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        self.page.get_by_role("button", name="确认写入", exact=True).click()
        self.assertEqual(len(dialogs), 1)
        for label in ("香港", "深圳"):
            self.assertIn(label, dialogs[0])
        self.page.reload()
        self.assertEqual(writes, [])
        self.assertEqual(before, self.state())


if __name__ == "__main__":
    unittest.main(verbosity=2)
