import io
import json
import socket
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from feedroom.threads import Threads, ThreadsError


def _response(payload):
    return io.BytesIO(json.dumps(payload).encode("utf-8"))


class ThreadsRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.threads = Threads("synthetic", "11")
        self.threads.opener = Mock()

    def _request(self):
        return self.threads.opener.open.call_args.args[0]

    def _request_data(self):
        return parse_qs(self._request().data.decode())

    def test_account_verification_recovers_from_dns_failure(self):
        self.threads.opener.open.side_effect = [
            URLError(socket.gaierror(socket.EAI_AGAIN, "temporary DNS failure")),
            URLError(socket.gaierror(socket.EAI_AGAIN, "temporary DNS failure")),
            _response({"id": "11"}),
        ]
        with patch("feedroom.threads.sleep") as delay:
            self.threads.verify_account()

        self.assertEqual(delay.call_args_list, [call(2), call(5)])
        requests = [attempt.args[0] for attempt in self.threads.opener.open.call_args_list]
        self.assertEqual([(req.method, urlsplit(req.full_url).path) for req in requests], [("GET", "/v1.0/me")] * 3)

    def test_account_verification_stops_after_three_network_failures(self):
        self.threads.opener.open.side_effect = URLError(socket.gaierror(socket.EAI_AGAIN, "temporary DNS failure"))
        with (patch("feedroom.threads.sleep"),
              self.assertRaisesRegex(ThreadsError, "response was unavailable")):
            self.threads.verify_account()
        self.assertEqual(self.threads.opener.open.call_count, 3)

    def test_account_verification_does_not_retry_unauthorized(self):
        self.threads.opener.open.side_effect = HTTPError("https://graph.threads.com/", 401, "Unauthorized", {}, None)
        with self.assertRaisesRegex(ThreadsError, "HTTP 401"):
            self.threads.verify_account()
        self.threads.opener.open.assert_called_once()

    def test_publish_does_not_retry_after_a_lost_response(self):
        self.threads.opener.open.side_effect = TimeoutError("timed out")
        with self.assertRaisesRegex(ThreadsError, "response was unavailable"):
            self.threads.publish("22")
        self.threads.opener.open.assert_called_once()

    def test_reads_the_timestamp_from_the_published_media_id(self):
        self.threads.opener.open.return_value = _response({"timestamp": "2026-11-22T10:05:00+0000"})
        self.assertEqual(self.threads.publication_time("33"), "2026-11-22T10:05:00+00:00")
        request = self._request()
        url = urlsplit(request.full_url)
        self.assertEqual((request.method, url.path, parse_qs(url.query)), ("GET", "/v1.0/33", {"fields": ["timestamp"]}))

    def test_find_reply_matches_the_url_under_the_root_post(self):
        url = "https://arxiv.org/abs/2611.00001"
        self.threads.opener.open.return_value = _response({"data": [
            {"id": "20", "text": "other"},
            {"id": "34", "text": url},
        ]})

        self.assertEqual(self.threads.find_reply("33", url), "34")

        request = self._request()
        self.assertEqual(urlsplit(request.full_url).path, "/v1.0/33/replies")

    def test_create_containers_encode_their_expected_fields(self):
        url = "https://arxiv.org/abs/2611.00001"
        text = "2026-11-20\n• 研究團隊發佈新模型"
        cases = (
            ("reply", lambda: self.threads.create_reply(url, reply_to_id="33"), "44",
             {"media_type": ["TEXT"], "text": [url], "reply_to_id": ["33"]}),
            ("text", lambda: self.threads.create(text, topic_tag="AI Threads"), "22",
             {"media_type": ["TEXT"], "text": [text], "topic_tag": ["AI Threads"]}),
            ("image", lambda: self.threads.create_image(url, alt_text="圖卡標題", text="摘要", topic_tag="AI Threads"), "22",
             {"media_type": ["IMAGE"], "image_url": [url], "alt_text": ["圖卡標題"],
              "text": ["摘要"], "topic_tag": ["AI Threads"]}),
            ("carousel", lambda: self.threads.create_carousel("摘要", ("54", "13"), topic_tag="AI Threads"), "22",
             {"media_type": ["CAROUSEL"], "text": ["摘要"], "children": ["54,13"], "topic_tag": ["AI Threads"]}),
        )
        for name, create, expected_id, expected_fields in cases:
            with self.subTest(name=name):
                self.threads.opener.reset_mock()
                self.threads.opener.open.return_value = _response({"id": expected_id})
                self.assertEqual(create(), expected_id)
                self.assertEqual(self._request_data(), expected_fields)

    def test_find_post_disambiguates_identical_captions_using_requested_fields(self):
        for field, argument, target, other in (
            ("media_type", "media_type", "CAROUSEL_ALBUM", "TEXT_POST"),
            ("link_attachment_url", "link_attachment", "https://example.com/story", "https://example.org/other"),
        ):
            with self.subTest(field=field):
                self.threads.opener.open.return_value = _response({"data": [
                    {"id": "20", "text": "摘要", field: other}, {"id": "33", "text": "摘要", field: target},
                ]})
                self.assertEqual(self.threads.find_post("摘要", "1700000000", **{argument: target}), "33")
                query = parse_qs(urlsplit(self._request().full_url).query)
                self.assertEqual(query["fields"], [f"id,text,{field}"])

    def test_find_post_follows_pagination_until_the_unique_match(self):
        self.threads.opener.open.side_effect = [
            _response({
                "data": [{"id": "20", "text": "other"}],
                "paging": {"cursors": {"after": "AFTER_CURSOR"}},
            }),
            _response({
                "data": [{"id": "33", "text": "target"}],
                "paging": {},
            }),
        ]

        self.assertEqual(self.threads.find_post("target", "1700000000"), "33")
        first_request, second_request = (attempt.args[0] for attempt in self.threads.opener.open.call_args_list)
        self.assertEqual(
            first_request.full_url,
            "https://graph.threads.com/v1.0/11/threads?fields=id%2Ctext&since=1700000000&limit=25",
        )
        self.assertEqual(
            second_request.full_url,
            "https://graph.threads.com/v1.0/11/threads?fields=id%2Ctext&since=1700000000&limit=25&after=AFTER_CURSOR",
        )
        self.assertEqual(first_request.get_header("Authorization"), "Bearer synthetic")
        self.assertEqual(second_request.get_header("Authorization"), "Bearer synthetic")

    def test_find_post_rejects_duplicate_text_across_pages(self):
        self.threads.opener.open.side_effect = [
            _response({
                "data": [{"id": "20", "text": "target"}],
                "paging": {"cursors": {"after": "AFTER_CURSOR"}},
            }),
            _response({"data": [{"id": "33", "text": "target"}]}),
        ]

        with self.assertRaisesRegex(ThreadsError, "could not be identified uniquely"):
            self.threads.find_post("target", "1700000000")

    def test_find_post_rejects_incomplete_or_unbounded_pagination(self):
        repeated = {"cursors": {"after": "AFTER_CURSOR"}}
        for error, pages in (
            ("invalid pagination response", [{"next": "https://graph.threads.com/v1.0/11/threads"}]),
            ("repeated pagination cursor", [repeated, repeated]),
            ("pagination limit", [{"cursors": {"after": f"cursor-{index}"}} for index in range(20)]),
        ):
            with self.subTest(error=error):
                request = self.threads.opener.open
                request.reset_mock()
                request.side_effect = [_response({"data": [], "paging": page}) for page in pages]
                with self.assertRaisesRegex(ThreadsError, error):
                    self.threads.find_post("target", "1700000000")
                self.assertEqual(request.call_count, len(pages))


if __name__ == "__main__":
    unittest.main()
