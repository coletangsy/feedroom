"""HTTP policy for source requests that must stay on public HTTPS."""

import errno
import ipaddress
import socket
import sys
from http import client
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler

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


def public_connect_address(host: str) -> str:
    """Return one global address for a source host.

    Every resolved address must be global. A name that also points at a
    private, loopback, or link-local address is refused.
    """

    if not host:
        raise OSError(_REFUSED)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    else:
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            raise OSError(_REFUSED) from None
        addresses = []
        for info in infos:
            raw = info[4][0].split("%", 1)[0]
            try:
                addresses.append(ipaddress.ip_address(raw))
            except ValueError:
                raise OSError(_REFUSED) from None
    if not addresses or any(not address.is_global for address in addresses):
        raise OSError(_REFUSED)
    return str(addresses[0])


class SameHostRedirect(HTTPRedirectHandler):
    """Follow a redirect only when it stays on the same public HTTPS host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            absolute = urljoin(req.full_url, newurl)
            target = _https_parts(absolute)
            origin = _https_parts(req.full_url)
        except ValueError:
            raise OSError(_REFUSED) from None
        if target.hostname != origin.hostname or (target.port or 443) != (origin.port or 443):
            raise OSError(_REFUSED)
        public_connect_address(target.hostname)
        return super().redirect_request(req, fp, code, msg, headers, absolute)


class PublicHTTPSConnection(client.HTTPSConnection):
    """Connect to a vetted global address and keep the original name for TLS."""

    def connect(self):
        destination = self._tunnel_host or self.host
        address = public_connect_address(destination)
        if self._tunnel_host:
            client.HTTPConnection.connect(self)
        else:
            sys.audit("http.client.connect", self, self.host, self.port)
            self.sock = self._create_connection((address, self.port), self.timeout, self.source_address)
            try:
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as error:
                if error.errno != errno.ENOPROTOOPT:
                    raise
        server_hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(self.sock, server_hostname=server_hostname)


class PublicHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(PublicHTTPSConnection, req, context=self._context)
