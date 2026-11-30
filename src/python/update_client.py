"""Bounded, dependency-injectable update discovery for the stable and development channels."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import socket
import ssl
import threading
import zipfile
from urllib.error import HTTPError, URLError
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import version
from update_model import (
    CHANNEL_DEVELOPMENT,
    CHANNEL_STABLE,
    ERROR_CREDENTIALS_MISSING,
    ERROR_CREDENTIALS_REJECTED,
    ERROR_DNS,
    ERROR_HTTP,
    ERROR_INVALID_CHANNEL,
    ERROR_INVALID_VERSION,
    ERROR_MALFORMED_JSON,
    ERROR_NO_RELEASE,
    ERROR_OFFLINE,
    ERROR_RATE_LIMIT,
    ERROR_RESPONSE_TOO_LARGE,
    ERROR_SERVER,
    ERROR_SOURCE_UNREACHABLE,
    ERROR_TIMEOUT,
    ERROR_TOO_MANY_REDIRECTS,
    ERROR_INVALID_SOURCE,
    ERROR_TLS,
    ERROR_DNS_BLOCKED,
    ERROR_PROXY,
    ERROR_TRANSPORT,
    FORGEJO_BRANCH,
    FORGEJO_BRANCH_API,
    LATEST_RELEASE_API,
    LATEST_RELEASE_HOST,
    MAX_SOURCE_ARCHIVE_SIZE,
    NoStableRelease,
    STATUS_ERROR,
    STATUS_NO_STABLE_RELEASE,
    STATUS_UPDATE_AVAILABLE,
    STATUS_UP_TO_DATE,
    UpdateResult,
    UpdateValidationError,
    development_descriptor,
    forgejo_archive_url,
    forgejo_version_url,
    parse_branch_payload,
    parse_source_version,
    validate_manifest_payload,
    validate_release_payload,
    validate_source_archive,
    validate_source_url,
)


API_TIMEOUT_SECONDS = 10
MANIFEST_TIMEOUT_SECONDS = 10
API_RESPONSE_MAX_BYTES = 1024 * 1024
MANIFEST_RESPONSE_MAX_BYTES = 256 * 1024
MAX_MANIFEST_REDIRECTS = 5
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_UNREACHABLE_CODES = frozenset({ERROR_TIMEOUT, ERROR_DNS, ERROR_OFFLINE, ERROR_TRANSPORT,
                                ERROR_TLS, ERROR_DNS_BLOCKED, ERROR_PROXY})
UNREACHABLE_MESSAGE = ("Forgejo is not reachable; the development channel needs the own "
                       "network or VPN. The check is repeated automatically.")
SOURCE_TIMEOUT_SECONDS = 60
# Verified archive digests per commit: a periodic re-check of an unchanged
# main does not download the source archive again.
_source_digests = {}
_source_digests_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class HttpRequest:
    url: str
    headers: dict
    timeout: int
    max_bytes: int


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    headers: dict
    body: bytes


class ResponseTooLarge(OSError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


class UrllibTransport:
    """One-request transport; redirect decisions remain in the update client."""

    def __init__(self, resolver=socket.getaddrinfo):
        self._opener = build_opener(_NoRedirect())
        # Asked only after a failed connect: does a DNS filter answer 0.0.0.0?
        self.resolver = resolver

    def request(self, request):
        raw_request = Request(request.url, headers=request.headers, method="GET")
        try:
            response = self._opener.open(raw_request, timeout=request.timeout)
        except HTTPError as exc:
            response = exc
        with response:
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > request.max_bytes:
                        raise ResponseTooLarge("response exceeds byte limit")
                except ValueError:
                    pass
            body = response.read(request.max_bytes + 1)
            if len(body) > request.max_bytes:
                raise ResponseTooLarge("response exceeds byte limit")
            return HttpResponse(
                status=response.getcode(),
                headers=dict(response.headers.items()),
                body=body,
            )


def _emit(logger, code, message):
    if logger is None:
        return
    try:
        logger(code, message)
    except Exception:
        pass


def _error(code, message, logger, status=STATUS_ERROR, host=None):
    _emit(logger, code, f"{message} [host {host}]" if host else message)
    return UpdateResult(status=status, error_code=code, message=message, host=host)


def _header(headers, name):
    for key, value in headers.items():
        if str(key).lower() == name.lower():
            return value
    return None


# Windows (WSA*) and POSIX error numbers of the same network failures.
_DNS_NO_ANSWER = frozenset({11002, 11003, -3, -4})      # DNS server did not answer
_NO_ROUTE = frozenset({10050, 10051, 10065, 100, 101, 113})
_ADDRESS_NOT_AVAILABLE = frozenset({10049, 99, 49})     # e.g. connect to 0.0.0.0
_BLOCKED_ADDRESSES = ("0.0.0.0", "::", "127.", "::1")
_DETAIL_LIMIT = 160


def _host_of(url):
    try:
        return (urlsplit(url).hostname or "").lower() or None
    except ValueError:
        return None


def _service(host):
    return "Forgejo" if host and "github" not in host else "GitHub"


def _short_reason(exc):
    text = " ".join(str(getattr(exc, "reason", None) or exc or type(exc).__name__).split())
    return text[:_DETAIL_LIMIT]


def _errno(exc):
    number = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    return number if isinstance(number, int) else None


def _blocked_by_dns_filter(host, resolver):
    """True when ``host`` resolves only to 0.0.0.0/::/loopback: a DNS filter
    (Pi-hole, router or security program) answers instead of GitHub."""
    if resolver is None or not host:
        return False
    try:
        rows = resolver(host, 443, 0, socket.SOCK_STREAM)
    except (OSError, UnicodeError, ValueError):
        return False
    addresses = {row[4][0] for row in rows if isinstance(row, tuple) and len(row) > 4}
    return bool(addresses) and all(str(address).startswith(_BLOCKED_ADDRESSES) for address in addresses)


def classify_network_error(exc, host, timeout=None, resolver=None):
    """One failed request as ``UpdateValidationError`` with the kind of
    failure (DNS, DNS filter, TLS, timeout, refused, proxy) and the host.

    Viktor 30.11.: the laptop only showed "The connection to GitHub failed";
    the Pi-hole of the home network was off for a while on 28.11.
    """
    host_text = host or "the update server"
    service = _service(host)
    reason = getattr(exc, "reason", None) if isinstance(exc, URLError) else None
    inner = reason if isinstance(reason, BaseException) else exc
    number = _errno(inner)
    if isinstance(inner, (TimeoutError, socket.timeout)):
        seconds = f" within {int(timeout)} s" if timeout else " in time"
        return UpdateValidationError(
            ERROR_TIMEOUT, f"{host_text} did not answer{seconds} (slow or interrupted internet "
                           "connection)", host)
    if isinstance(inner, socket.gaierror):
        if number in _DNS_NO_ANSWER:
            text = (f"DNS: the DNS server did not answer for {host_text} (no internet yet, or the "
                    "DNS server of the network is off; at home: is the Pi-hole running?)")
        else:
            text = (f"DNS: {host_text} could not be found (the DNS server does not know the name; "
                    "a DNS filter such as Pi-hole may block it, or there is no internet)")
        return UpdateValidationError(ERROR_DNS, f"{text} [{_short_reason(inner)}]", host)
    if isinstance(inner, ssl.SSLCertVerificationError):
        detail = getattr(inner, "verify_message", None) or _short_reason(inner)
        return UpdateValidationError(
            ERROR_TLS, f"TLS: the certificate of {host_text} is not trusted on this PC ({detail}); "
                       "usually a security program or proxy that inspects HTTPS, or a wrong PC clock",
            host)
    if isinstance(inner, ssl.SSLError):
        return UpdateValidationError(
            ERROR_TLS, f"TLS: the secure connection to {host_text} failed ({_short_reason(inner)}); "
                       "usually a security program or proxy that inspects HTTPS", host)
    text = _short_reason(inner)
    if "tunnel connection failed" in text.lower() or "proxy" in text.lower():
        return UpdateValidationError(
            ERROR_PROXY, f"Proxy: the proxy of this PC refused the connection to {host_text} "
                         f"({text})", host)
    if (isinstance(inner, ConnectionRefusedError) or number in _ADDRESS_NOT_AVAILABLE
            or number in _NO_ROUTE) and _blocked_by_dns_filter(host, resolver):
        return UpdateValidationError(
            ERROR_DNS_BLOCKED, f"DNS filter: {host_text} resolves to 0.0.0.0 on this network, so a "
                               f"DNS filter (for example Pi-hole) blocks {service}; allow {host_text} "
                               "there", host)
    if number in _NO_ROUTE:
        return UpdateValidationError(
            ERROR_OFFLINE, f"No network route to {host_text} (no internet connection) [{text}]", host)
    if isinstance(inner, ConnectionRefusedError):
        return UpdateValidationError(
            ERROR_OFFLINE, f"{host_text} refused the connection (no internet connection, or a "
                           f"firewall blocks it) [{text}]", host)
    if isinstance(inner, (ConnectionResetError, ConnectionAbortedError)):
        return UpdateValidationError(
            ERROR_TRANSPORT, f"The connection to {host_text} was cut off (often a security program, "
                             f"proxy or unstable connection) [{text}]", host)
    if isinstance(inner, ConnectionError):
        return UpdateValidationError(ERROR_OFFLINE, f"{host_text} is unreachable [{text}]", host)
    return UpdateValidationError(
        ERROR_TRANSPORT, f"The connection to {host_text} failed ({type(inner).__name__}: {text})", host)


def _request(transport, request):
    host = _host_of(request.url)
    try:
        response = transport.request(request) if hasattr(transport, "request") else transport(request)
        if not isinstance(response, HttpResponse):
            raise TypeError("transport must return HttpResponse")
        if len(response.body) > request.max_bytes:
            raise ResponseTooLarge("response exceeds byte limit")
        return response
    except ResponseTooLarge as exc:
        raise UpdateValidationError(ERROR_RESPONSE_TOO_LARGE, str(exc), host) from exc
    except (OSError, URLError) as exc:
        raise classify_network_error(exc, host, request.timeout,
                                     getattr(transport, "resolver", None)) from exc
    except Exception as exc:
        raise UpdateValidationError(
            ERROR_TRANSPORT, f"The connection to {host or 'the update server'} failed "
                             f"({type(exc).__name__})", host) from exc


def _decode_json(body, context):
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateValidationError(ERROR_MALFORMED_JSON, f"{context} is not valid UTF-8 JSON") from exc


def _rate_limit_reset(headers):
    value = _header(headers, "X-RateLimit-Reset")
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).strftime("%H:%M UTC")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _is_rate_limited(response):
    if response.status == 429:
        return True
    if response.status != 403:
        return False
    if str(_header(response.headers, "X-RateLimit-Remaining") or "").strip() == "0":
        return True
    return b"rate limit" in response.body[:2048].lower()


def _check_api_status(response, host=LATEST_RELEASE_HOST):
    if response.status == 200:
        return
    if _is_rate_limited(response):
        reset = _rate_limit_reset(response.headers)
        raise UpdateValidationError(
            ERROR_RATE_LIMIT,
            f"{host}: GitHub's limit of 60 checks per hour for this network (without sign-in) is "
            f"used up (HTTP {response.status}); "
            + (f"free again at {reset}" if reset else "free again within an hour"), host)
    if response.status == 403:
        raise UpdateValidationError(
            ERROR_HTTP, f"{host} refused access (HTTP 403, no rate limit); a proxy or web filter "
                        "on this network may block GitHub", host)
    if response.status == 404:
        raise NoStableRelease(ERROR_NO_RELEASE, "GitHub has no latest release", host)
    if 500 <= response.status <= 599:
        raise UpdateValidationError(ERROR_SERVER, f"{host} had a server error (HTTP {response.status})",
                                    host)
    raise UpdateValidationError(ERROR_HTTP, f"{host} answered unexpectedly (HTTP {response.status})",
                                host)


def _fetch_manifest(transport, initial_url, headers, channel=CHANNEL_STABLE):
    url = validate_source_url(initial_url, channel)
    redirects = 0
    while True:
        response = _request(transport, HttpRequest(
            url=url,
            headers=headers,
            timeout=MANIFEST_TIMEOUT_SECONDS,
            max_bytes=MANIFEST_RESPONSE_MAX_BYTES,
        ))
        if response.status == 200:
            return response.body
        if response.status in _REDIRECT_STATUSES:
            if redirects >= MAX_MANIFEST_REDIRECTS:
                raise UpdateValidationError(ERROR_TOO_MANY_REDIRECTS, "manifest redirect limit exceeded")
            location = _header(response.headers, "Location")
            if not isinstance(location, str) or not location:
                raise UpdateValidationError(ERROR_HTTP, "manifest redirect has no Location")
            url = validate_source_url(urljoin(url, location), channel)
            redirects += 1
            continue
        if channel == CHANNEL_DEVELOPMENT and response.status in {401, 403, 404}:
            raise UpdateValidationError(ERROR_CREDENTIALS_REJECTED,
                                        "Forgejo refused the package download")
        host = _host_of(url)
        if response.status in {403, 429}:
            if _is_rate_limited(response):
                _check_api_status(response, host)
            raise UpdateValidationError(
                ERROR_HTTP, f"{host} refused the update description (HTTP {response.status}); a "
                            "proxy or web filter on this network may block the GitHub file host", host)
        if 500 <= response.status <= 599:
            raise UpdateValidationError(ERROR_SERVER, f"{host} had a server error (HTTP "
                                                      f"{response.status})", host)
        raise UpdateValidationError(ERROR_HTTP, f"{host} answered unexpectedly (HTTP "
                                                f"{response.status})", host)


def discover_stable_release(current_version=version.APP_VERSION, transport=None, logger=None):
    """Discover and validate the fixed repository's latest stable release."""
    try:
        # Validate before making any request and use the same value in User-Agent.
        current = version.parse_semver(current_version)
    except ValueError:
        return _error(ERROR_INVALID_VERSION, "current version is not valid SemVer", logger)

    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": f"FlowShift/{current_version}",
    }
    transport = transport or UrllibTransport()
    try:
        response = _request(transport, HttpRequest(
            url=LATEST_RELEASE_API,
            headers=headers,
            timeout=API_TIMEOUT_SECONDS,
            max_bytes=API_RESPONSE_MAX_BYTES,
        ))
        _check_api_status(response)
        release = validate_release_payload(_decode_json(response.body, "release response"), current)
        manifest = _decode_json(_fetch_manifest(transport, release.manifest_url, headers), "manifest")
        descriptor = validate_manifest_payload(manifest, release)
    except NoStableRelease as exc:
        return _error(exc.code, str(exc), logger, STATUS_NO_STABLE_RELEASE, getattr(exc, "host", None))
    except UpdateValidationError as exc:
        return _error(exc.code, str(exc), logger, host=getattr(exc, "host", None))

    status = STATUS_UPDATE_AVAILABLE if descriptor.relation == "newer" else STATUS_UP_TO_DATE
    _emit(logger, status, f"stable release {descriptor.tag} validated")
    return UpdateResult(status=status, release=descriptor)


def development_headers(current_version, token):
    """Forgejo headers; only ever sent to URLs that passed ``validate_forgejo_url``."""
    return {
        "Accept": "application/json",
        "User-Agent": f"FlowShift/{current_version}",
        "Authorization": f"token {token}",
    }


def _check_forgejo_status(response):
    if response.status == 200:
        return
    if response.status in {401, 403, 404}:
        # A private repository answers 404 to a token without read access.
        raise UpdateValidationError(ERROR_CREDENTIALS_REJECTED,
                                    "Forgejo refused the access token (missing or without read access)")
    if 500 <= response.status <= 599:
        raise UpdateValidationError(ERROR_SERVER, "Forgejo server error")
    raise UpdateValidationError(ERROR_HTTP, f"unexpected Forgejo API status {response.status}")


def _fetch_forgejo(transport, initial_url, headers, timeout, max_bytes):
    """GET on the Forgejo origin; redirects are followed only within that origin."""
    url = validate_source_url(initial_url, CHANNEL_DEVELOPMENT)
    redirects = 0
    while True:
        response = _request(transport, HttpRequest(
            url=url, headers=headers, timeout=timeout, max_bytes=max_bytes))
        if response.status in _REDIRECT_STATUSES:
            if redirects >= MAX_MANIFEST_REDIRECTS:
                raise UpdateValidationError(ERROR_TOO_MANY_REDIRECTS, "Forgejo redirect limit exceeded")
            location = _header(response.headers, "Location")
            if not isinstance(location, str) or not location:
                raise UpdateValidationError(ERROR_HTTP, "Forgejo redirect has no Location")
            url = validate_source_url(urljoin(url, location), CHANNEL_DEVELOPMENT)
            redirects += 1
            continue
        _check_forgejo_status(response)
        return response.body


def _verified_source_digest(transport, headers, commit, remote):
    """Download the source archive of ``commit`` once and return (size, sha256)."""
    with _source_digests_lock:
        cached = _source_digests.get(commit)
    if cached is not None and cached[0] == str(remote):
        return cached[1], cached[2]
    archive_headers = dict(headers, Accept="application/zip")
    body = _fetch_forgejo(transport, forgejo_archive_url(commit), archive_headers,
                          SOURCE_TIMEOUT_SECONDS, MAX_SOURCE_ARCHIVE_SIZE)
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            validate_source_archive(archive, commit, remote)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError) as exc:
        raise UpdateValidationError(ERROR_INVALID_SOURCE, "source archive is not a valid ZIP") from exc
    size, digest = len(body), hashlib.sha256(body).hexdigest()
    with _source_digests_lock:
        _source_digests.clear()
        _source_digests[commit] = (str(remote), size, digest)
    return size, digest


def discover_development_release(current_version=version.APP_VERSION, transport=None,
                                 logger=None, token_provider=None):
    """Find a newer merged state on Forgejo main and verify its source archive.

    Steps: branch head commit, VERSION at that commit; only if it is newer the
    source archive of exactly that commit is downloaded once and checked (ZIP
    comment = commit, safe paths, VERSION). Its size and SHA-256 then bind the
    later download and the installation to what was checked here.
    """
    try:
        current = version.parse_semver(current_version)
    except ValueError:
        return _error(ERROR_INVALID_VERSION, "current version is not valid SemVer", logger)
    try:
        token = token_provider() if token_provider is not None else None
    except Exception:
        token = None
    if not token:
        return _error(ERROR_CREDENTIALS_MISSING,
                      "Forgejo access is not set up for the development channel", logger)

    headers = development_headers(current_version, token)
    transport = transport or UrllibTransport()
    try:
        commit, summary = parse_branch_payload(_decode_json(
            _fetch_forgejo(transport, FORGEJO_BRANCH_API, headers,
                           API_TIMEOUT_SECONDS, API_RESPONSE_MAX_BYTES),
            "Forgejo branch response"))
        remote = parse_source_version(_fetch_forgejo(
            transport, forgejo_version_url(commit), dict(headers, Accept="text/plain"),
            API_TIMEOUT_SECONDS, 256))
        if remote <= current:
            relation = "same" if remote == current else "older"
            message = f"Forgejo {FORGEJO_BRANCH} is {remote} ({commit[:10]}); installed {current}"
            _emit(logger, STATUS_UP_TO_DATE, message)
            return UpdateResult(status=STATUS_UP_TO_DATE, message=f"{message} ({relation})")
        size, digest = _verified_source_digest(transport, headers, commit, remote)
        descriptor = development_descriptor(current, remote, commit, summary, size, digest)
    except UpdateValidationError as exc:
        host = getattr(exc, "host", None)
        if exc.code in _UNREACHABLE_CODES:
            return _error(ERROR_SOURCE_UNREACHABLE, f"{UNREACHABLE_MESSAGE} ({exc})", logger, host=host)
        return _error(exc.code, str(exc), logger, host=host)

    _emit(logger, STATUS_UPDATE_AVAILABLE,
          f"development state {descriptor.version} ({commit[:10]}) verified")
    return UpdateResult(status=STATUS_UPDATE_AVAILABLE, release=descriptor)


def discover_release(current_version=version.APP_VERSION, transport=None, logger=None,
                     channel=CHANNEL_STABLE, token_provider=None):
    """Channel dispatcher used by the update manager."""
    if channel == CHANNEL_DEVELOPMENT:
        return discover_development_release(current_version, transport, logger, token_provider)
    if channel == CHANNEL_STABLE:
        return discover_stable_release(current_version, transport, logger)
    return _error(ERROR_INVALID_CHANNEL, "update channel is not supported", logger)
