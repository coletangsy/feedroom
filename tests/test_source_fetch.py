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
                with self.assertRaises(OSError) as raised:
                    require_https_url(url)
                self.assertEqual(str(raised.exception), "Source URL must stay on public HTTPS.")
                self.assertNotIn("secret", str(raised.exception))

    def test_private_and_mixed_addresses_are_refused(self):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "::1", "fe80::1"):
            with self.subTest(ip=ip):
                with patch("feedroom.http.socket.getaddrinfo") as resolve:
                    with self.assertRaises(OSError) as raised:
                        public_connect_addresses(ip)
                resolve.assert_not_called()
                self.assertNotIn(ip, str(raised.exception))

        with patch("feedroom.http.socket.getaddrinfo", return_value=_address("1.1.1.1") + _address("10.0.0.1")):
            with self.assertRaises(OSError):
                public_connect_addresses("blog.google")

    def test_resolution_failure_does_not_echo_the_host(self):
        def fail(*_args, **_kwargs):
            raise socket.gaierror("nodename nor servname: metadata.internal")

        with patch("feedroom.http.socket.getaddrinfo", side_effect=fail):
            with self.assertRaises(OSError) as raised:
                public_connect_addresses("metadata.internal")
        self.assertNotIn("metadata.internal", str(raised.exception))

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
                with self.assertRaises(OSError) as raised:
                    self.redirect(url, location)
                message = str(raised.exception)
                self.assertNotIn("169.254.169.254", message)
                self.assertNotIn("secret", message)
                self.assertNotIn("evil.example", message)

    def test_same_host_name_that_resolves_privately_is_refused(self):
        with patch("feedroom.http.socket.getaddrinfo", return_value=_address("10.1.2.3")):
            with self.assertRaises(OSError):
                self.redirect("https://blog.google/technology/ai/rss/", "https://blog.google/secret")


class FetchOpenerTests(unittest.TestCase):
    def test_fetch_rejects_a_private_literal_before_connecting(self):
        with patch("http.client.socket.create_connection") as connect:
            with self.assertRaises(OSError) as raised:
                fetch("https://127.0.0.1/feed")
        connect.assert_not_called()
        self.assertNotIn("127.0.0.1", str(raised.exception))

    def test_fetch_installs_same_host_redirects_for_public_https(self):
        with patch("feedroom.collector.urllib.request.build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.read.return_value = b"<rss/>"
            self.assertEqual(fetch("https://blog.google/technology/ai/rss/"), b"<rss/>")
        redirect, https = build.call_args.args
        self.assertIsInstance(redirect, SameHostRedirect)
        self.assertIsInstance(https, PublicHTTPSHandler)

    def test_disabled_redirects_keep_the_refusal_handler(self):
        with patch("feedroom.collector.urllib.request.build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.read.return_value = b"{}"
            fetch("https://huggingface.co/api/daily_papers?week=2026-W48&limit=1", follow_redirects=False)
        self.assertIsInstance(build.call_args.args[0], NoRedirect)

    def test_connection_pins_the_resolved_address_and_keeps_the_tls_name(self):
        connection = PublicHTTPSConnection("blog.google", 443, timeout=5)
        sock = Mock()
        wrapped = Mock()
        with (
            patch("feedroom.http.socket.getaddrinfo", return_value=_address("1.1.1.1")),
            patch.object(connection, "_create_connection", return_value=sock) as create,
            patch.object(connection._context, "wrap_socket", return_value=wrapped) as wrap,
        ):
            connection.connect()
        self.assertEqual(create.call_args.args[0][0], "1.1.1.1")
        self.assertEqual(wrap.call_args.kwargs["server_hostname"], "blog.google")
        self.assertIs(connection.sock, wrapped)

    def test_direct_connect_tries_later_public_addresses(self):
        connection = PublicHTTPSConnection("blog.google", 443, timeout=5)
        sock = Mock()
        attempted = []

        def create(address, timeout, source_address):
            attempted.append(address[0])
            if address[0] == "2001:4860:4860::8888":
                raise OSError("network unreachable")
            return sock

        infos = _address("2001:4860:4860::8888") + _address("1.1.1.1")
        with (
            patch("feedroom.http.socket.getaddrinfo", return_value=infos),
            patch.object(connection, "_create_connection", side_effect=create),
            patch.object(connection._context, "wrap_socket", return_value=Mock()) as wrap,
        ):
            connection.connect()
        self.assertEqual(attempted, ["2001:4860:4860::8888", "1.1.1.1"])
        self.assertEqual(wrap.call_args.kwargs["server_hostname"], "blog.google")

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
