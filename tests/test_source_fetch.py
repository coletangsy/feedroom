import io
import json
import os
import socket
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

from feedroom.collector import fetch
from feedroom.http import (
    NoRedirect,
    PublicHTTPSConnection,
    PublicHTTPSHandler,
    SameHostRedirect,
    public_connect_addresses,
    require_https_url,
)


def _address(ip: str):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (ip, 443))]


def assert_refused(test, callback, *forbidden):
    with test.assertRaises(OSError) as raised:
        callback()
    test.assertEqual(str(raised.exception), "Source URL must stay on public HTTPS.")
    for value in forbidden:
        test.assertNotIn(value, str(raised.exception))


class SourceUrlTests(unittest.TestCase):
    def test_https_url_shape_is_checked_without_resolving(self):
        with patch("feedroom.http.socket.getaddrinfo") as resolve:
            require_https_url("https://blog.google/technology/ai/rss/")
        resolve.assert_not_called()

    def test_non_https_and_credential_urls_are_refused(self):
        for url in (
            "http://127.0.0.1/feed",
            "ftp://blog.google/feed",
            "https://user:secret@blog.google/feed",
            "https://blog.google:8443/feed",
            "file:///etc/passwd",
        ):
            with self.subTest(url=url):
                assert_refused(self, lambda: require_https_url(url), "secret")

    def test_private_and_mixed_addresses_are_refused(self):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "::1", "fe80::1"):
            with self.subTest(ip=ip):
                with patch("feedroom.http.socket.getaddrinfo") as resolve:
                    assert_refused(self, lambda: public_connect_addresses(ip), ip)
                resolve.assert_not_called()

        with patch("feedroom.http.socket.getaddrinfo", return_value=_address("1.1.1.1") + _address("10.0.0.1")):
            assert_refused(self, lambda: public_connect_addresses("blog.google"))

    def test_resolution_failure_does_not_echo_the_host(self):
        def fail(*_args, **_kwargs):
            raise socket.gaierror("nodename nor servname: metadata.internal")

        with patch("feedroom.http.socket.getaddrinfo", side_effect=fail):
            assert_refused(self, lambda: public_connect_addresses("metadata.internal"), "metadata.internal")

    def test_public_resolution_keeps_every_global_address_in_order(self):
        infos = _address("2001:4860:4860::8888") + _address("1.1.1.1")
        with patch("feedroom.http.socket.getaddrinfo", return_value=infos):
            self.assertEqual(public_connect_addresses("blog.google"), ("2001:4860:4860::8888", "1.1.1.1"))


class RedirectTests(unittest.TestCase):
    def setUp(self):
        self.handler = SameHostRedirect()
        self.enterContext(patch("feedroom.http.socket.getaddrinfo", return_value=_address("1.1.1.1")))

    def redirect(self, url, location, *, code=301):
        return self.handler.redirect_request(Request(url), None, code, "Moved", {}, location)

    def test_same_host_https_redirects_used_by_current_feeds_are_allowed(self):
        cases = (
            ("https://blog.google/technology/ai/rss/", "https://blog.google/innovation-and-ai/technology/ai/rss/"),
            ("https://engineering.atspotify.com/feed/", "/feed"),
            ("https://pytorch.org/blog/feed.xml", "/blog/feed/"),
        )
        for url, location in cases:
            with self.subTest(url=url):
                redirected = self.redirect(url, location)
                self.assertTrue(redirected.full_url.startswith("https://"))
                self.assertEqual(redirected.host, Request(url).host)

    def test_cross_host_non_https_and_private_redirects_are_refused(self):
        url = "https://blog.google/technology/ai/rss/"
        for location in (
            "https://169.254.169.254/latest/meta-data",
            "http://blog.google/rss/",
            "ftp://blog.google/rss/",
            "https://user:secret@blog.google/rss/",
            "https://blog.google:444/rss/",
            "https://evil.example/rss/",
        ):
            with self.subTest(location=location):
                assert_refused(self, lambda: self.redirect(url, location),
                               "169.254.169.254", "secret", "evil.example")

    def test_same_host_name_that_resolves_privately_is_refused(self):
        with patch("feedroom.http.socket.getaddrinfo", return_value=_address("10.1.2.3")):
            assert_refused(self, lambda: self.redirect("https://blog.google/technology/ai/rss/", "https://blog.google/secret"))


class FetchOpenerTests(unittest.TestCase):
    def test_fetch_rejects_a_private_literal_before_connecting(self):
        with patch("http.client.socket.create_connection") as connect:
            with self.assertRaises(OSError) as raised:
                fetch("https://127.0.0.1/feed")
        connect.assert_not_called()
        self.assertNotIn("127.0.0.1", str(raised.exception))

    def test_fetch_uses_the_selected_redirect_policy_and_https_handler(self):
        cases = (
            ("https://blog.google/technology/ai/rss/", True, b"<rss/>", SameHostRedirect),
            ("https://huggingface.co/api/daily_papers?week=2026-W48&limit=1", False, b"{}", NoRedirect),
        )
        for url, follow_redirects, body, redirect_type in cases:
            with self.subTest(url=url), patch("feedroom.collector.urllib.request.build_opener") as build:
                build.return_value.open.return_value.__enter__.return_value.read.return_value = body
                self.assertEqual(fetch(url, follow_redirects=follow_redirects), body)
                redirect, https = build.call_args.args
                self.assertIsInstance(redirect, redirect_type)
                self.assertIsInstance(https, PublicHTTPSHandler)

    def test_direct_connect_retries_public_addresses_and_wraps_successful_socket(self):
        connection = PublicHTTPSConnection("blog.google", 443, timeout=5)
        sock = Mock()
        wrapped = Mock()
        attempted = []

        def create(address, timeout, source_address):
            attempted.append(address[0])
            if address[0] == "2001:4860:4860::8888":
                raise OSError("network unreachable")
            return sock

        infos = _address("2001:4860:4860::8888") + _address("1.1.1.1")
        with (
            patch("feedroom.http.socket.getaddrinfo", return_value=infos),
            patch.object(connection, "_create_connection", side_effect=create) as connect,
            patch.object(connection._context, "wrap_socket", return_value=wrapped) as wrap,
        ):
            connection.connect()
        self.assertEqual(attempted, ["2001:4860:4860::8888", "1.1.1.1"])
        self.assertEqual(connect.call_args_list[-1].args, (("1.1.1.1", 443), 5, None))
        self.assertIs(wrap.call_args.args[0], sock)
        self.assertEqual(wrap.call_args.kwargs["server_hostname"], "blog.google")
        self.assertIs(connection.sock, wrapped)

    def test_proxy_tunnel_uses_vetted_addresses_and_keeps_the_tls_name(self):
        connection = PublicHTTPSConnection("proxy.internal", 443, timeout=5)
        connection.set_tunnel("blog.google", 443)
        attempted = []

        def tunnel_connect(self):
            attempted.append(self._tunnel_host)
            if self._tunnel_host == "2001:4860:4860::8888":
                raise OSError("proxy unreachable")
            self.sock = Mock()

        infos = _address("2001:4860:4860::8888") + _address("1.1.1.1")
        with (
            patch("feedroom.http.socket.getaddrinfo", return_value=infos),
            patch("feedroom.http.client.HTTPConnection.connect", tunnel_connect),
            patch.object(connection._context, "wrap_socket", return_value=Mock()) as wrap,
        ):
            connection.connect()
        self.assertEqual(attempted, ["2001:4860:4860::8888", "1.1.1.1"])
        self.assertEqual(connection._tunnel_host, "blog.google")
        self.assertEqual(wrap.call_args.kwargs["server_hostname"], "blog.google")


class FakeIpDnsTests(unittest.TestCase):
    def resolve(self, answers):
        def open_dns(request, timeout):
            kind = 28 if "type=AAAA" in request.full_url else 1
            data = {"Status": 0, "Answer": [
                {"type": kind, "data": ip} for ip in answers if (":" in ip) == (kind == 28)
            ]}
            return io.BytesIO(json.dumps(data).encode())
        return open_dns

    def test_fake_ip_dns_is_refused_by_default(self):
        with (
            patch.dict("os.environ", {}, clear=False),
            patch("feedroom.http.socket.getaddrinfo", return_value=_address("198.18.128.3")),
            patch("feedroom.http.build_opener") as opener,
        ):
            os.environ.pop("FEEDROOM_FAKE_IP_DNS", None)
            assert_refused(self, lambda: public_connect_addresses("blog.google"))
        opener.assert_not_called()

    def test_opt_in_checks_real_public_addresses(self):
        with (
            patch.dict("os.environ", {"FEEDROOM_FAKE_IP_DNS": "1"}),
            patch("feedroom.http.socket.getaddrinfo", return_value=_address("198.18.128.3")) as resolve,
            patch("feedroom.http.build_opener") as build,
        ):
            build.return_value.open.side_effect = self.resolve(["1.1.1.1", "2001:4860:4860::8888"])
            self.assertEqual(public_connect_addresses("blog.google"), ("1.1.1.1", "2001:4860:4860::8888"))
            build.return_value.open.side_effect = self.resolve(["1.1.1.1", "::1"])
            assert_refused(self, lambda: public_connect_addresses("blog.google"))
            build.return_value.open.side_effect = self.resolve([])
            assert_refused(self, lambda: public_connect_addresses("blog.google"))
            build.return_value.open.side_effect = OSError("DNS unavailable")
            assert_refused(self, lambda: public_connect_addresses("blog.google"))

            build.reset_mock()
            for ip in ("198.18.128.3", "127.0.0.1", "10.0.0.1", "169.254.169.254"):
                assert_refused(self, lambda: public_connect_addresses(ip))
            for infos in (_address("10.0.0.1"), _address("198.18.128.3") + _address("10.0.0.1")):
                resolve.return_value = infos
                assert_refused(self, lambda: public_connect_addresses("blog.google"))
            build.assert_not_called()

    def test_opt_in_redirect_still_refuses_private_destination(self):
        with (
            patch.dict("os.environ", {"FEEDROOM_FAKE_IP_DNS": "1"}),
            patch("feedroom.http.socket.getaddrinfo", return_value=_address("198.18.128.3")),
            patch("feedroom.http.build_opener") as build,
        ):
            handler = SameHostRedirect()
            args = (Request("https://blog.google/feed"), None, 301, "Moved", {})
            build.return_value.open.side_effect = self.resolve(["1.1.1.1"])
            self.assertIsNotNone(handler.redirect_request(*args, "/new-feed"))
            build.return_value.open.side_effect = self.resolve(["127.0.0.1"])
            assert_refused(self, lambda: handler.redirect_request(*args, "/new-feed"))
