from __future__ import annotations

import email.utils
import ipaddress
import json
import math
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from html.parser import HTMLParser
from itertools import islice
from typing import Any, cast
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup, Comment, NavigableString, Tag, UnicodeDammit

from models.website import FetchedPage, PageMetadata
from services.fetch_errors import (
    ExtractionLimitError,
    ResponseTooLargeError,
    UnsupportedContentTypeError,
    UrlValidationError,
    WebsiteFetchError,
)
from services.fetch_errors import FetchCancelledError as FetchCancelledError
from services.fetch_errors import FetchDeadlineError as FetchDeadlineError
from services.isolated_fetch import check_fetch_budget, run_isolated_fetch
from services.pinned_http_adapter import PinnedHTTPAdapter

MAX_URL_LENGTH = 2_048
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_PROMPT_TOKENS = 12_000
ALLOWED_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
REMOVABLE_ELEMENT_PATTERN = re.compile(
    r"(?:cookie|consent|privacy[-_ ]?banner|navigation|navbar|footer|sidebar)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    url: str
    host: str
    port: int
    addresses: tuple[str, ...]


Resolver = Callable[[str, int], Iterable[Any]]
Sleeper = Callable[[float], None]


class UrlValidator:
    def __init__(
        self,
        *,
        allow_private_network: bool = False,
        resolver: Resolver | None = None,
        maximum_url_length: int = MAX_URL_LENGTH,
    ) -> None:
        self.allow_private_network = allow_private_network
        self.resolver = resolver or self._resolve
        self.maximum_url_length = maximum_url_length

    def validate(self, url: str) -> ValidatedUrl:
        candidate = url.strip()
        if not candidate:
            raise UrlValidationError("URLを入力してください")
        if len(candidate) > self.maximum_url_length:
            raise UrlValidationError("URLが長すぎます")
        if any(ord(character) < 32 or ord(character) == 127 for character in candidate):
            raise UrlValidationError("URLに制御文字を含めることはできません")

        try:
            parsed = urlsplit(candidate)
        except ValueError as exc:
            raise UrlValidationError("有効なURLを指定してください") from exc
        if parsed.scheme.lower() not in {"http", "https"}:
            raise UrlValidationError("httpまたはhttpsのURLだけを指定できます")
        if parsed.username is not None or parsed.password is not None:
            raise UrlValidationError("認証情報を含むURLは指定できません")
        try:
            if parsed.port == 0:
                raise ValueError("port zero")
        except ValueError as exc:
            raise UrlValidationError("有効なポート番号を指定してください") from exc

        # Validate exactly the normalized URL that Requests will consume (including IDNA).
        try:
            prepared = requests.PreparedRequest()
            prepared.prepare_url(candidate, None)
            candidate = prepared.url or ""
            parsed = urlsplit(candidate)
        except (requests.RequestException, ValueError) as exc:
            raise UrlValidationError("有効なURLを指定してください") from exc

        host = (parsed.hostname or "").rstrip(".").lower()
        if (
            not host
            or "%" in host
            or len(host) > 253
            or any(character.isspace() for character in host)
        ):
            raise UrlValidationError("有効なホスト名を指定してください")
        if host == "localhost" or host.endswith(".localhost"):
            raise UrlValidationError("ローカルアドレスへのアクセスは許可されていません")

        try:
            explicit_port = parsed.port
        except ValueError as exc:
            raise UrlValidationError("有効なポート番号を指定してください") from exc
        if explicit_port == 0:
            raise UrlValidationError("有効なポート番号を指定してください")
        port = (
            explicit_port
            if explicit_port is not None
            else (443 if parsed.scheme == "https" else 80)
        )

        try:
            resolved = tuple(dict.fromkeys(self._addresses(host, port)))
        except (OSError, UnicodeError, ValueError) as exc:
            raise UrlValidationError("ホスト名を解決できませんでした") from exc
        if not resolved:
            raise UrlValidationError("ホスト名を解決できませんでした")

        if not self.allow_private_network:
            for address in resolved:
                try:
                    ip = ipaddress.ip_address(address)
                except ValueError as exc:
                    raise UrlValidationError("DNSから無効なIPアドレスが返されました") from exc
                if not ip.is_global:
                    raise UrlValidationError(
                        "ローカル、プライベート、または予約済みアドレスへのアクセスは許可されていません"
                    )
        # Keep a trailing dot in the actual authority consistent with Requests/TLS.
        return ValidatedUrl(candidate, parsed.hostname or host, port, resolved)

    def _addresses(self, host: str, port: int) -> Iterable[str]:
        try:
            yield str(ipaddress.ip_address(host))
            return
        except ValueError:
            pass
        for result in self.resolver(host, port):
            if isinstance(result, str):
                yield result
            else:
                yield result[4][0]

    @staticmethod
    def _resolve(host: str, port: int) -> Iterable[Any]:
        return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


class _HtmlBudgetParser(HTMLParser):
    """Reject excessive structure before allocating a BeautifulSoup tree."""

    VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    def __init__(self, maximum_nodes: int, maximum_depth: int) -> None:
        super().__init__(convert_charrefs=True)
        self.maximum_nodes = maximum_nodes
        self.maximum_depth = maximum_depth
        self.nodes = 0
        self.stack: list[str] = []

    def _node(self) -> None:
        self.nodes += 1
        if self.nodes > self.maximum_nodes:
            raise ExtractionLimitError("HTMLの要素数が処理上限を超えています")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._node()
        # HTML permits omitted end tags for adjacent list items and paragraphs.
        # Stop at their scope boundary so genuinely nested lists remain bounded.
        scopes = {"li": {"ul", "ol", "menu"}, "p": {"div", "section", "article", "td"}}
        if tag in scopes:
            for index in range(len(self.stack) - 1, -1, -1):
                previous = self.stack[index]
                if previous == tag:
                    del self.stack[index:]
                    break
                if previous in scopes[tag]:
                    break
        if tag not in self.VOID_TAGS:
            self.stack.append(tag)
            if len(self.stack) > self.maximum_depth:
                raise ExtractionLimitError("HTMLの入れ子が処理上限を超えています")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._node()

    def handle_endtag(self, tag: str) -> None:
        self._node()
        if tag in self.stack:
            index = len(self.stack) - 1 - self.stack[::-1].index(tag)
            del self.stack[index:]

    def handle_data(self, data: str) -> None:
        self._node()

    def handle_comment(self, data: str) -> None:
        self._node()


class WebsiteContentExtractor:
    def __init__(
        self,
        *,
        maximum_prompt_tokens: int = MAX_PROMPT_TOKENS,
        maximum_nodes: int = 20_000,
        maximum_depth: int = 128,
        maximum_content_chars: int = 96_000,
    ) -> None:
        self.maximum_prompt_tokens = maximum_prompt_tokens
        self.maximum_nodes = maximum_nodes
        self.maximum_depth = maximum_depth
        self.maximum_content_chars = maximum_content_chars

    def extract(self, html: bytes, requested_url: str, final_url: str) -> FetchedPage:
        if len(html) > MAX_RESPONSE_BYTES:
            raise ResponseTooLargeError("Webページのサイズが上限を超えています")
        decoded = UnicodeDammit(html, is_html=True).unicode_markup
        if decoded is None:
            raise WebsiteFetchError("Webページの文字コードを解釈できませんでした")
        guard = _HtmlBudgetParser(self.maximum_nodes, self.maximum_depth)
        guard.feed(decoded)
        guard.close()
        soup = BeautifulSoup(decoded, "html.parser")
        metadata = self._metadata(soup, final_url)
        content_parts: list[str] = []
        seen: set[str] = set()
        pending: list[str] = []
        remaining = self.maximum_content_chars
        truncated = False
        blocks = {"h1", "h2", "h3", "p", "li", "th", "td", "div", "section", "article", "br"}
        excluded = {
            "script",
            "style",
            "noscript",
            "template",
            "svg",
            "nav",
            "footer",
            "header",
            "aside",
            "form",
            "dialog",
        }

        # Remove excluded subtrees before selecting the main/article root.
        # Iteration also tolerates html.parser's artificial nesting when optional
        # end tags are omitted; the streaming guard already bounds source structure.
        candidates: list[Tag] = [soup]
        while candidates:
            candidate = candidates.pop()
            if candidate.name in excluded or self._looks_like_boilerplate(candidate):
                candidate.decompose()
            else:
                candidates.extend(child for child in candidate.children if isinstance(child, Tag))
        root = soup.find("main") or soup.find("article") or soup.body or soup

        def flush() -> None:
            text = self._normalize(" ".join(pending))
            pending.clear()
            key = text.casefold()
            if text and key not in seen:
                seen.add(key)
                content_parts.append(text)

        def visit(node: Any) -> bool:
            nonlocal remaining, truncated
            if isinstance(node, Comment):
                return False
            if isinstance(node, NavigableString):
                # Each text node contributes once, never again through an ancestor.
                text = str(node).strip()
                if text:
                    if len(text) + 1 > remaining:
                        truncated = True
                    pending.append(text[: max(0, remaining - 1)])
                    remaining = max(0, remaining - len(text) - 1)
                return False
            if (
                not isinstance(node, Tag)
                or node.name in excluded
                or self._looks_like_boilerplate(node)
            ):
                return False
            if node.name in blocks:
                flush()
            return True

        traversal: list[tuple[Any, bool]] = [(root, False)]
        while traversal:
            if remaining <= 0:
                truncated = True
                break
            node, leaving = traversal.pop()
            if leaving:
                flush()
            elif visit(node):
                if node.name in blocks:
                    traversal.append((node, True))
                traversal.extend((child, False) for child in reversed(node.contents))
        flush()

        page = FetchedPage(
            requested_url=requested_url,
            final_url=final_url,
            metadata=metadata,
            content="\n".join(content_parts),
            content_truncated=truncated,
        )
        return page

    def _metadata(self, soup: BeautifulSoup, final_url: str) -> PageMetadata:
        title = self._bounded(soup.title.get_text(" ", strip=True)) if soup.title else ""
        description = self._meta_content(soup, name="description")
        robots = self._meta_content(soup, name="robots")
        language = ""
        if soup.html:
            language = self._attribute(soup.html, "lang")

        canonical_url = ""
        canonical = soup.find("link", rel=lambda value: value and "canonical" in value)
        if isinstance(canonical, Tag):
            canonical_url = urljoin(final_url, self._attribute(canonical, "href"))

        open_graph: dict[str, str] = {}
        for meta in soup.find_all("meta", limit=100):
            property_name = self._attribute(meta, "property")
            if property_name.lower().startswith("og:"):
                content = self._attribute(meta, "content")
                if content:
                    open_graph[property_name[:100]] = self._bounded(content)
                    if len(open_graph) >= 50:
                        break

        return PageMetadata(
            title=title,
            description=description,
            canonical_url=canonical_url,
            robots=robots,
            language=language,
            open_graph=open_graph,
            structured_data=self._structured_data(soup),
        )

    def _structured_data(self, soup: BeautifulSoup) -> tuple[str, ...]:
        summaries: list[str] = []
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}, limit=20):
            raw = script.string or script.get_text()
            if len(raw) > 64_000:
                continue
            try:
                data = json.loads(raw)
            except (ValueError, TypeError, RecursionError):
                continue
            for item in islice(self._json_ld_items(data), 100):
                summary = self._summarize_json_ld(item)
                if summary and summary not in summaries:
                    summaries.append(summary)
                    if len(summaries) >= 20:
                        return tuple(summaries)
        return tuple(summaries[:20])

    @staticmethod
    def _json_ld_items(data: Any) -> Iterable[dict[str, Any]]:
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    yield item
        elif isinstance(data, dict):
            graph = data.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    if isinstance(item, dict):
                        yield item
            else:
                yield data

    def _summarize_json_ld(self, item: dict[str, Any]) -> str:
        values: list[str] = []
        data_type = item.get("@type")
        if isinstance(data_type, list):
            types = [self._bounded(value) for value in data_type[:6] if isinstance(value, str)]
            if types:
                values.append(f"type={','.join(types)}")
        elif isinstance(data_type, str) and data_type:
            values.append(f"type={self._bounded(data_type)}")
        for key in (
            "name",
            "headline",
            "description",
            "sku",
            "datePublished",
            "dateModified",
        ):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                values.append(f"{key}={self._normalize(value)[:500]}")
        brand = item.get("brand")
        if isinstance(brand, dict) and isinstance(brand.get("name"), str):
            values.append(f"brand={self._bounded(brand['name'])}")
        elif isinstance(brand, str):
            values.append(f"brand={self._bounded(brand)}")
        offers = item.get("offers")
        offer_items = offers if isinstance(offers, list) else [offers]
        for offer in offer_items[:5]:
            if not isinstance(offer, dict):
                continue
            offer_values = [
                f"{key}={self._bounded(str(offer[key]))}"
                for key in ("price", "priceCurrency", "availability")
                if isinstance(offer.get(key), (str, int, float, bool))
            ]
            if offer_values:
                values.append(f"offer({','.join(offer_values)})")
        main_entity = item.get("mainEntity")
        if isinstance(main_entity, list):
            questions: list[str] = []
            for entity in main_entity[:10]:
                if not isinstance(entity, dict) or not isinstance(entity.get("name"), str):
                    continue
                question = self._bounded(str(entity["name"]))
                accepted_answer = entity.get("acceptedAnswer")
                if isinstance(accepted_answer, dict) and isinstance(
                    accepted_answer.get("text"), str
                ):
                    question += f" -> {self._bounded(str(accepted_answer['text']))}"
                questions.append(question)
            if questions:
                values.append(f"questions={' / '.join(questions[:10])}")
        return "; ".join(values)[:2_000]

    @staticmethod
    def _meta_content(soup: BeautifulSoup, *, name: str) -> str:
        meta = soup.find("meta", attrs={"name": re.compile(f"^{re.escape(name)}$", re.I)})
        if not isinstance(meta, Tag):
            return ""
        return WebsiteContentExtractor._bounded(WebsiteContentExtractor._attribute(meta, "content"))

    @staticmethod
    def _attribute(tag: Tag, name: str) -> str:
        value = tag.get(name, "")
        return value[:MAX_URL_LENGTH].strip() if isinstance(value, str) else ""

    @staticmethod
    def _looks_like_boilerplate(tag: Tag) -> bool:
        class_attribute = tag.get("class")
        classes = class_attribute if isinstance(class_attribute, list) else []
        identifiers = " ".join(
            [
                WebsiteContentExtractor._attribute(tag, "id"),
                *(str(class_name) for class_name in classes),
            ]
        )
        return bool(identifiers and REMOVABLE_ELEMENT_PATTERN.search(identifiers))

    @staticmethod
    def _normalize(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip()

    @staticmethod
    def _bounded(value: str, maximum_chars: int = 500) -> str:
        return WebsiteContentExtractor._normalize(value[: maximum_chars * 4])[:maximum_chars]


class WebsiteFetchService:
    def __init__(
        self,
        *,
        validator: UrlValidator | None = None,
        extractor: WebsiteContentExtractor | None = None,
        session: requests.Session | None = None,
        sleeper: Sleeper = time.sleep,
        connect_timeout: float = 5.0,
        read_timeout: float = 15.0,
        maximum_response_bytes: int = MAX_RESPONSE_BYTES,
        maximum_redirects: int = 5,
        maximum_attempts: int = 3,
        backoff_factor: float = 0.5,
        total_timeout: float = 45.0,
    ) -> None:
        if not math.isfinite(total_timeout) or total_timeout <= 0:
            raise ValueError("total_timeout must be positive and finite")
        self.validator = validator or UrlValidator()
        self.extractor = extractor or WebsiteContentExtractor()
        self.session = session or requests.Session()
        self.session.trust_env = False
        self.sleeper = sleeper
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.maximum_response_bytes = maximum_response_bytes
        self.maximum_redirects = maximum_redirects
        self.maximum_attempts = maximum_attempts
        self.backoff_factor = backoff_factor
        self.total_timeout = total_timeout
        self._fetch_lock = threading.Lock()
        self._adapter: PinnedHTTPAdapter | None = None

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        state.pop("_fetch_lock")
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self._fetch_lock = threading.Lock()

    def fetch(self, url: str, *, cancel_event: threading.Event | None = None) -> FetchedPage:
        return cast(FetchedPage, self._run(url, cancel_event, as_text=False))

    def _run(self, url: str, cancel: threading.Event | None, *, as_text: bool) -> Any:
        deadline = time.monotonic() + self.total_timeout
        while True:
            check_fetch_budget(deadline, cancel)
            if self._fetch_lock.acquire(timeout=min(0.05, max(0.0, deadline - time.monotonic()))):
                break
        try:
            return run_isolated_fetch(partial(self._fetch_result, url, as_text), deadline, cancel)
        finally:
            self._fetch_lock.release()

    def _fetch_result(self, url: str, as_text: bool) -> FetchedPage | str:
        try:
            page = self._fetch(url)
            return page.to_prompt_text(self.extractor.maximum_prompt_tokens) if as_text else page
        finally:
            self.session.close()

    def _fetch(self, url: str) -> FetchedPage:
        requested_url = url.strip()
        current_url = requested_url
        for redirect_count in range(self.maximum_redirects + 1):
            response = self._request_with_retry(current_url)
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise WebsiteFetchError("リダイレクト先が指定されていません")
                if redirect_count >= self.maximum_redirects:
                    raise WebsiteFetchError("リダイレクト回数が上限を超えました")
                current_url = urljoin(current_url, location)
                continue
            try:
                self._validate_response(response)
                body = self._read_bounded(response)
            finally:
                response.close()
            return self.extractor.extract(body, requested_url, current_url)
        raise WebsiteFetchError("リダイレクト回数が上限を超えました")

    def fetch_text(self, url: str, *, cancel_event: threading.Event | None = None) -> str:
        return cast(str, self._run(url, cancel_event, as_text=True))

    def _request_with_retry(self, url: str) -> requests.Response:
        headers = {
            "User-Agent": "MetaDescriptionGenerator/1.5 (+https://github.com/suzuryuquark/Meta-Description-Generator)",
            "Accept": "text/html,application/xhtml+xml",
        }
        for attempt in range(1, self.maximum_attempts + 1):
            validated = self.validator.validate(url)
            if self._adapter is not None:
                self._adapter.close()
            self._adapter = PinnedHTTPAdapter(
                host=validated.host,
                port=validated.port,
                scheme=urlsplit(validated.url).scheme,
                address=validated.addresses[(attempt - 1) % len(validated.addresses)],
            )
            self.session.mount("http://", self._adapter)
            self.session.mount("https://", self._adapter)
            try:
                response = self.session.get(
                    validated.url,
                    headers=headers,
                    timeout=(self.connect_timeout, self.read_timeout),
                    stream=True,
                    allow_redirects=False,
                )
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt >= self.maximum_attempts:
                    raise WebsiteFetchError("Webサイトへの接続に失敗しました") from exc
                self.sleeper(self._backoff_delay(attempt, None))
                continue
            except requests.RequestException as exc:
                raise WebsiteFetchError("Webサイトの取得に失敗しました") from exc

            if response.status_code not in RETRYABLE_STATUS_CODES:
                return response
            if attempt >= self.maximum_attempts:
                status_code = response.status_code
                response.close()
                raise WebsiteFetchError(
                    f"Webサイトが一時的に応答できませんでした (HTTP {status_code})"
                )
            retry_after = response.headers.get("Retry-After")
            response.close()
            self.sleeper(self._backoff_delay(attempt, retry_after))
        raise WebsiteFetchError("Webサイトの取得に失敗しました")

    def _validate_response(self, response: requests.Response) -> None:
        if response.status_code >= 400:
            raise WebsiteFetchError(f"WebサイトがHTTP {response.status_code}を返しました")
        content_type = response.headers.get("Content-Type", "").split(";", maxsplit=1)[0].lower()
        if content_type not in ALLOWED_CONTENT_TYPES:
            raise UnsupportedContentTypeError("HTMLまたはXHTML以外のページは取得できません")
        content_length = response.headers.get("Content-Length")
        if content_length:
            try:
                if int(content_length) > self.maximum_response_bytes:
                    raise ResponseTooLargeError("Webページのサイズが上限を超えています")
            except ValueError as exc:
                raise WebsiteFetchError("不正なContent-Lengthが返されました") from exc

    def _read_bounded(self, response: requests.Response) -> bytes:
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > self.maximum_response_bytes:
                raise ResponseTooLargeError("Webページのサイズが上限を超えています")
            chunks.append(chunk)
        return b"".join(chunks)

    def _backoff_delay(self, attempt: int, retry_after: str | None) -> float:
        parsed_retry_after = self._parse_retry_after(retry_after)
        if parsed_retry_after is not None:
            return min(parsed_retry_after, 60.0)
        return float(min(self.backoff_factor * pow(2.0, attempt - 1), 10.0))

    @staticmethod
    def _parse_retry_after(value: str | None) -> float | None:
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                target = email.utils.parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if target.tzinfo is None:
                target = target.replace(tzinfo=UTC)
            return max(0.0, (target - datetime.now(UTC)).total_seconds())
