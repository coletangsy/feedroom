"""HTTP policy for source requests that must stay on public HTTPS."""

import errno
import ipaddress
import json
import os
import socket
import sys
from http import client
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

_REFUSED = "Source URL must stay on public HTTPS."


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _https_parts(url: str):
    try:
        parts = urlsplit(url)
    except ValueError:
        raise OSError(_REFUSED) from None
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)):
        raise OSError(_REFUSED)
    return parts


def require_https_url(url: str) -> None:
    """Reject a source URL before any connection is opened."""

    _https_parts(url)


def _dns_over_https(host: str):
    """Look up the real addresses behind a fake-IP DNS response."""

    addresses = []
    try:
        name = host.encode("idna").decode("ascii").rstrip(".").lower()
        if "." not in name or name.endswith((".localhost", ".local", ".internal")):
            raise OSError(_REFUSED)
        opener = build_opener(NoRedirect())
        for kind, record in (("A", 1), ("AAAA", 28)):
            query = urlencode({"name": name, "type": kind})
            request = Request("https://cloudflare-dns.com/dns-query?" + query,
                              headers={"Accept": "application/dns-json"})
            with opener.open(request, timeout=10) as response:
                data = json.load(response)
            if data["Status"] != 0 or data.get("TC"):
                raise OSError(_REFUSED)
            for answer in data.get("Answer", []):
                if answer["type"] == record:
                    addresses.append(ipaddress.ip_address(answer["data"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, client.HTTPException):
        raise OSError(_REFUSED) from None
    return addresses


def public_connect_addresses(host: str) -> tuple[str, ...]:
    """Return every global address for a source host, in resolver order.

    Every resolved address must be global. A name that also points at a
    private, loopback, or link-local address is refused.
    """

    if not host:
        raise OSError(_REFUSED)
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            addresses = [ipaddress.ip_address(info[4][0].split("%", 1)[0]) for info in infos]
        except (OSError, ValueError):
            raise OSError(_REFUSED) from None
    fake_network = ipaddress.ip_network("198.18.0.0/15")
    if (os.environ.get("FEEDROOM_FAKE_IP_DNS") == "1" and addresses
            and all(address.version == 4 and address in fake_network for address in addresses)):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            # IP literals remain refused; only hostnames may be checked through public DNS.
            addresses = _dns_over_https(host)
    if not addresses or any(not address.is_global for address in addresses):
        raise OSError(_REFUSED)
    return tuple(str(address) for address in addresses)


class SameHostRedirect(HTTPRedirectHandler):
    """Follow a redirect only when it stays on the same public HTTPS host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            absolute = urljoin(req.full_url, newurl)
            target = _https_parts(absolute)
            origin = _https_parts(req.full_url)
        except ValueError:
            raise OSError(_REFUSED) from None
        if target.hostname != origin.hostname:
            raise OSError(_REFUSED)
        public_connect_addresses(target.hostname)
        return super().redirect_request(req, fp, code, msg, headers, absolute)


class PublicHTTPSConnection(client.HTTPSConnection):
    """Connect to a vetted global address and keep the original name for TLS."""

    def connect(self):
        hostname = self._tunnel_host or self.host
        tunneled = self._tunnel_host is not None
        addresses = public_connect_addresses(hostname)
        if not tunneled:
            sys.audit("http.client.connect", self, self.host, self.port)
        try:
            for address in addresses:
                try:
                    if tunneled:
                        # The proxy must connect to the vetted address, without resolving the name again.
                        self._tunnel_host = address
                        client.HTTPConnection.connect(self)
                    else:
                        self.sock = self._create_connection((address, self.port), self.timeout, self.source_address)
                    break
                except OSError as error:
                    last_error = error
                    sock, self.sock = self.sock, None
                    if sock is not None:
                        sock.close()
            else:
                raise last_error
        finally:
            if tunneled:
                self._tunnel_host = hostname
        if not tunneled:
            try:
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as error:
                if error.errno != errno.ENOPROTOOPT:
                    raise
        self.sock = self._context.wrap_socket(self.sock, server_hostname=hostname)


class PublicHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(PublicHTTPSConnection, req, context=self._context)
