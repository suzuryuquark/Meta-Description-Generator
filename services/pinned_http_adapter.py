"""Requests transport bound to one validated address; hostname remains the TLS identity."""

import ipaddress
from typing import Any
from urllib.parse import urlsplit

from requests import PreparedRequest
from requests.adapters import HTTPAdapter
from requests.exceptions import InvalidURL


class PinnedHTTPAdapter(HTTPAdapter):
    def __init__(self, *, host: str, port: int, scheme: str, address: str) -> None:
        super().__init__(max_retries=0)
        self.host = host
        self.port = port
        self.scheme = scheme
        self.address = str(ipaddress.ip_address(address))

    def get_connection_with_tls_context(
        self, request: PreparedRequest, verify: Any, proxies: Any = None, cert: Any = None
    ) -> Any:
        parsed = urlsplit(request.url or "")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if (
            parsed.hostname != self.host
            or port != self.port
            or parsed.scheme != self.scheme
            or proxies
            or verify is False
        ):
            raise InvalidURL("検証済みの接続条件と一致しません")
        # Preserve Requests' trusted CA/SSL context and client certificate handling.
        _, settings = self.build_connection_pool_key_attributes(request, verify, cert)
        tls: dict[str, Any] = dict(settings)
        if self.scheme == "https":
            tls.update(assert_hostname=self.host, server_hostname=self.host)
        authority = f"[{self.host}]" if ":" in self.host else self.host
        default_port = 443 if self.scheme == "https" else 80
        request.headers["Host"] = authority + (f":{self.port}" if self.port != default_port else "")
        return self.poolmanager.connection_from_host(
            self.address, port=self.port, scheme=self.scheme, pool_kwargs=tls
        )
