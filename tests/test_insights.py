import csv
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from feedroom.insights import HKT, METRICS, collect, export, pages, report
from feedroom.threads import Threads, ThreadsError


class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 19, 15, tzinfo=HKT)
        self.api = Mock(spec=Threads)
        self.days = [{"value": i, "end_time": (self.now - timedelta(days=30-i, hours=8)).isoformat()}
                     for i in range(31)]
        self.authors = [{"username": "owner"}, {"username": "reader", "replied_to": {"id": "23"}}]
        self.api.request.side_effect = self.respond

    def respond(self, path, params):
        if path == "me":
            return {"username": "owner"}
        if path == "me/threads_insights":
            if params["metric"] == "followers_count":
                self.assertEqual(params, {"metric": "followers_count"})
                return {"data": [{"name": "followers_count", "total_value": {"value": 6}}]}
            self.assertEqual(params["metric"], "views")
            self.assertEqual(int(params["until"]) - int(params["since"]), 30 * 86400)
            return {"data": [{"name": "views", "values": self.days}]}
        if path == "me/threads":
            self.assertNotIn("is_reply", params["fields"])
            if "after" not in params:
                return {"data": [{"media_type": "REPOST_FACADE"}, {"media_type": "TEXT_POST", "is_reply": True}],
                        "paging": {"next": "untrusted", "cursors": {"after": "cursor"}}}
            self.assertEqual(params["after"], "cursor")
            return {"data": [{"id": "22", "media_type": "TEXT_POST", "text": "Practical tip\nMore",
                              "timestamp": (self.now - timedelta(days=1)).isoformat()}]}
        if path == "22/insights":
            return {"data": [{"name": k, "values": [{"value": v}]}
                             for k, v in zip(METRICS, [100, 1, 2, 2, 0])]}
        if path == "22/conversation":
            return {"data": self.authors}
        self.fail(path)

    def test_snapshot_and_exports(self):
        result = collect(self.api, self.now)
        self.api.verify_account.assert_called_once()
        followers, days, rows = result
        self.assertEqual((followers, len(days), days[0][1], len(rows)), (6, 30, 1, 1))
        self.assertEqual((rows[0]["self_replies"], rows[0]["reader_replies"]), (1, 1))
        with TemporaryDirectory() as tmp:
            folder = export(self.now, *result, root=Path(tmp))
            with (folder / "posts.csv").open(encoding="utf-8-sig") as file:
                self.assertEqual(list(csv.DictReader(file))[0]["lead"], "More")
            self.assertEqual(len((folder / "account-views.csv").read_text().splitlines()), 31)
            summary = (folder / "report.md").read_text()
            self.assertIn("4.00%", summary)
            self.assertIn("140 → latest seven 189", summary)
            self.assertIn("Other / no header | 1", summary)
            self.assertIn("Practical tip", summary)

    def test_recent_post_is_excluded_from_cohort_and_csv_text_is_escaped(self):
        result = collect(self.api, self.now)
        result[2][0].update(published_hkt=self.now.isoformat(), first_line="=2+2")
        with TemporaryDirectory() as tmp:
            folder = export(self.now, *result, root=Path(tmp))
            self.assertIn("'=2+2", (folder / "posts.csv").read_text())
            self.assertNotIn("Other / no header | 1", (folder / "report.md").read_text())

    def test_unverified_replies_do_not_inflate_rate(self):
        self.authors.pop()
        result = collect(self.api, self.now)
        self.assertIsNone(result[2][0]["reader_replies"])
        self.assertIn("Reader interaction rate | N/A", report(self.now, *result))

    def test_incomplete_days_stop_collection(self):
        del self.days[15]
        with self.assertRaisesRegex(ThreadsError, "consecutive"):
            collect(self.api, self.now)

    def test_stale_consecutive_periods_stop_collection(self):
        self.days.pop()
        with self.assertRaisesRegex(ThreadsError, "latest completed"):
            collect(self.api, self.now)

    def test_post_text_cannot_embed_remote_images_in_report(self):
        result = collect(self.api, self.now)
        result[2][0]["first_line"] = "![x](https://example.org/image) | <img src=x>"
        summary = report(self.now, *result)
        self.assertNotIn("![x]", summary)
        self.assertNotIn("<img", summary)

    def test_repeated_cursor_cannot_loop(self):
        self.api.request.side_effect = None
        self.api.request.return_value = {"data": [], "paging": {"next": "url", "cursors": {"after": "x"}}}
        with self.assertRaisesRegex(ThreadsError, "pagination"):
            list(pages(self.api, "me/threads", "id"))

    def test_wrong_account_stops_before_collection(self):
        self.api.verify_account.side_effect = ThreadsError("mismatch")
        with self.assertRaisesRegex(ThreadsError, "mismatch"):
            collect(self.api, self.now)
        self.api.request.assert_not_called()
