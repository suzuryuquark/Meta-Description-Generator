import socket
import ssl
from typing import NamedTuple
from unittest.mock import Mock

import pytest
import requests
import urllib3.connection

from services.pinned_http_adapter import PinnedHTTPAdapter
from services.website_fetch_service import UrlValidator


class WrappedSocketResult(NamedTuple):
    socket: object
    is_verified: bool


@pytest.mark.parametrize("address", ["93.184.216.34", "2606:4700:4700::1111"])
def test_transport_connects_only_to_validated_numeric_address(monkeypatch, address):
    checked = UrlValidator(resolver=lambda *_: [address]).validate("http://example.com:8080/page")
    adapter = PinnedHTTPAdapter(
        host=checked.host, port=checked.port, scheme="http", address=checked.addresses[0]
    )
    request = requests.Request("GET", checked.url).prepare()
    pool = adapter.get_connection_with_tls_context(request, True)
    destinations = []

    def resolve(host, port, *args, **kwargs):
        # A second hostname lookup would return a blocked address. Numeric resolution is safe.
        destinations.append(host)
        selected = address if host == address else "127.0.0.1"
        family = socket.AF_INET6 if ":" in selected else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (selected, port))]

    fake_socket = Mock()
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", lambda *_args, **_kwargs: fake_socket)
    connection = pool._new_conn()
    connection.connect()
    assert destinations == [address]
    assert fake_socket.connect.call_args.args[0][0] == address
    assert request.headers["Host"] == "example.com:8080"
    connection.close()
    adapter.close()


def test_https_keeps_sni_hostname_and_certificate_verification(monkeypatch):
    adapter = PinnedHTTPAdapter(
        host="example.com", port=8443, scheme="https", address="93.184.216.34"
    )
    request = requests.Request("GET", "https://example.com:8443/").prepare()
    pool = adapter.get_connection_with_tls_context(request, True)
    connection = pool._new_conn()
    monkeypatch.setattr(connection, "_new_conn", lambda: Mock())
    observed = {}

    def wrap(**kwargs):
        observed.update(kwargs)
        return WrappedSocketResult(socket=Mock(), is_verified=True)

    monkeypatch.setattr(urllib3.connection, "_ssl_wrap_socket_and_match_hostname", wrap)
    connection.connect()
    assert observed["server_hostname"] == "example.com"
    assert observed["assert_hostname"] == "example.com"
    assert observed["cert_reqs"] in (ssl.CERT_REQUIRED, "CERT_REQUIRED")
    assert request.headers["Host"] == "example.com:8443"
    connection.close()
    adapter.close()


def test_ipv6_host_header_and_transport_guard():
    host = "2606:4700:4700::1111"
    adapter = PinnedHTTPAdapter(host=host, port=8443, scheme="https", address=host)
    request = requests.Request("GET", f"https://[{host}]:8443/").prepare()
    adapter.get_connection_with_tls_context(request, True)
    assert request.headers["Host"] == f"[{host}]:8443"
    for verify, proxies in [(False, None), (True, {"https": "http://proxy"})]:
        with pytest.raises(requests.exceptions.InvalidURL):
            adapter.get_connection_with_tls_context(request, verify, proxies)
    with pytest.raises(requests.exceptions.InvalidURL):
        adapter.get_connection_with_tls_context(
            requests.Request("GET", "https://other.example/").prepare(), True
        )
    adapter.close()


def test_normalized_idna_and_mixed_dns_are_validated():
    checked = UrlValidator(resolver=lambda *_: ["93.184.216.34"]).validate(
        "https://例え.テスト/ページ"
    )
    assert checked.host == "xn--r8jz45g.xn--zckzah"
    assert requests.Request("GET", checked.url).prepare().url == checked.url
    from services.website_fetch_service import UrlValidationError

    with pytest.raises(UrlValidationError):
        UrlValidator(resolver=lambda *_: ["93.184.216.34", "127.0.0.1"]).validate(
            "http://example.com"
        )
