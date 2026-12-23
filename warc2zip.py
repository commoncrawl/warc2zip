import argparse
import asyncio
import configparser
import copy
import csv
import io
import json
import mimetypes
import os
import platform
import posixpath
import random
import re
import secrets
import shutil
import sys
import tempfile
import time
import zipfile
from collections import Counter
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from urllib.request import url2pathname

import aiohttp
from aiohttp import hdrs
from fsspec.implementations.http import HTTPFileSystem
from fsspec.registry import register_implementation
from fsspec.utils import stringify_path
from tqdm import tqdm
from warcio.archiveiterator import ArchiveIterator
from warcio.recordloader import ARC2WARCHeadersParser
from warcio.utils import fsspec_open

# --- Internet Archive input: ia://<identifier>/<filename> ------------------------------------------
#
# Read over https://archive.org/download/, not over IA's S3-like API (s3.us.archive.org): that
# endpoint ignores Range headers and answers GET with a 307 to a plain-http data node, so neither
# fsspec's block reads nor --select could use it (a 100-byte read pulled the whole 1.6 GB file). The
# download URL 302s to a data node that honours Range; it is also what the `internetarchive`
# package itself downloads from. So ia:// is HTTPFileSystem plus a path mapping and credentials.
#
# The class is written to be lifted verbatim into fsspec (fsspec/implementations/ia.py). Once a
# fsspec release ships it, delete everything down to the register_implementation() call.

IA_DOWNLOAD_URL = "https://archive.org/download/"
IA_AUTH_DOMAIN = ".archive.org"
# The internetarchive package's own names (not the shorter ones one might guess).
IA_ENV_ACCESS_KEY = "IA_ACCESS_KEY_ID"
IA_ENV_SECRET_KEY = "IA_SECRET_ACCESS_KEY"
IA_ENV_CONFIG_FILE = "IA_CONFIG_FILE"


def ia_config_path():
    """The ia.ini that `ia configure` wrote, or None.

    Searched the way the internetarchive package searches: $IA_CONFIG_FILE, then
    $XDG_CONFIG_HOME/internetarchive/ia.ini (XDG_CONFIG_HOME defaulting to ~/.config), then
    ~/.config/ia.ini, then ~/.ia. The first existing file wins.
    """
    home = os.path.expanduser("~")
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    candidates = [
        os.environ.get(IA_ENV_CONFIG_FILE),
        os.path.join(xdg, "internetarchive", "ia.ini"),
        os.path.join(home, ".config", "ia.ini"),
        os.path.join(home, ".ia"),
    ]
    return next((path for path in candidates if path and os.path.isfile(path)), None)


@dataclass(frozen=True)
class IACredentials:
    """The IA-S3 key pair that logs a request in at archive.org; None means anonymous."""

    access_key: str | None = None
    secret_key: str | None = None
    config_file: str | None = None  # where they were read from, for messages

    @property
    def anonymous(self):
        return not self.access_key

    @property
    def authorization(self):
        """The ``Authorization`` header value, or None when anonymous."""
        if self.anonymous:
            return None
        return f"LOW {self.access_key}:{self.secret_key}"


def load_ia_credentials(config_file=None):
    """Credentials from ia.ini and the environment; anonymous when there are none.

    `[s3] access/secret` are read from `config_file` (default: ia_config_path()); the `[cookies]`
    section `ia configure` also writes is ignored, as the keys log a request in on their own.
    IA_ACCESS_KEY_ID / IA_SECRET_ACCESS_KEY override the file's keys and must be set together. A
    missing file or section is not an error: public items need nothing.
    """
    path = config_file or ia_config_path()
    access_key = secret_key = None
    if path and os.path.isfile(path):
        # RawConfigParser: the file's cookie values contain '%' (URL-encoded emails), which the
        # default interpolation would reject.
        parser = configparser.RawConfigParser()
        parser.read(path, encoding="utf-8")
        access_key = parser.get("s3", "access", fallback="").strip() or None
        secret_key = parser.get("s3", "secret", fallback="").strip() or None

    env_access, env_secret = os.environ.get(IA_ENV_ACCESS_KEY), os.environ.get(IA_ENV_SECRET_KEY)
    if bool(env_access) != bool(env_secret):
        raise ValueError(f"{IA_ENV_ACCESS_KEY} and {IA_ENV_SECRET_KEY} must be set together")
    if env_access:
        access_key, secret_key = env_access, env_secret
    if not (access_key and secret_key):
        access_key = secret_key = None
    return IACredentials(access_key, secret_key, path if path and os.path.isfile(path) else None)


def in_domain(host, domain):
    """Whether `host` is `domain` (leading dot optional) or a subdomain of it."""
    if not host:
        return False
    domain = domain.lower().lstrip(".")
    host = host.lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def authorized_request_class(authorization, domain, base=aiohttp.ClientRequest):
    """A ``ClientRequest`` that sends `authorization` to every host in `domain`.

    aiohttp drops ``Authorization`` when a redirect changes origin, and every archive.org download
    is such a redirect (to a data node). It builds a new request from the session's
    ``request_class`` for each hop, so setting the header here puts it back on the data-node hop;
    testing the host keeps it from leaving `domain` should a data node redirect elsewhere.
    """

    class AuthorizedRequest(base):
        def update_headers(self, headers):
            super().update_headers(headers)
            if in_domain(self.url.host, domain):
                self.headers[hdrs.AUTHORIZATION] = authorization

    return AuthorizedRequest


class InternetArchiveFileSystem(HTTPFileSystem):
    """Files in Internet Archive items, addressed as ``ia://<identifier>/<filename>``.

    Every path is read from ``https://archive.org/download/<identifier>/<filename>``, which
    redirects to a data node that honours HTTP Range requests, so this is ``HTTPFileSystem``
    with a path mapping and archive.org credentials. Public items need no credentials.
    Restricted items need the account's IA-S3 keys, as written by ``ia configure`` from the
    ``internetarchive`` package to ``ia.ini``; that file is found the way the package finds it
    (``$IA_CONFIG_FILE``, ``$XDG_CONFIG_HOME/internetarchive/ia.ini``, ``~/.config/ia.ini``,
    ``~/.ia``). Explicit arguments win over the file.

    Parameters
    ----------
    access_key, secret_key: str, optional
        IA S3 keys, sent as ``Authorization: LOW <access>:<secret>`` to every archive.org host,
        including the data node the download URL redirects to (aiohttp drops the header on a
        cross-origin redirect; the session's request class puts it back, and only for
        ``.archive.org`` hosts). Both or neither; ``IA_ACCESS_KEY_ID`` / ``IA_SECRET_ACCESS_KEY``
        in the environment override ``ia.ini``. Pass empty strings to stay anonymous despite an
        ``ia.ini``.
    config_file: str, optional
        Path to an ``ia.ini`` to read credentials from instead of the default lookup.
    kwargs:
        Passed to ``HTTPFileSystem``.
    """

    protocol = "ia"
    download_url = IA_DOWNLOAD_URL
    auth_domain = IA_AUTH_DOMAIN

    def __init__(self, access_key=None, secret_key=None, config_file=None, **kwargs):
        if access_key is None and secret_key is None:
            found = load_ia_credentials(config_file)
            access_key, secret_key = found.access_key, found.secret_key
        elif bool(access_key) != bool(secret_key):
            raise ValueError("access_key and secret_key must be given together")
        credentials = IACredentials(access_key or None, secret_key or None)
        self.access_key = credentials.access_key
        self.authorization = credentials.authorization
        if self.authorization:
            client_kwargs = dict(kwargs.pop("client_kwargs", None) or {})
            client_kwargs["request_class"] = authorized_request_class(
                self.authorization,
                self.auth_domain,
                client_kwargs.get("request_class", aiohttp.ClientRequest),
            )
            kwargs["client_kwargs"] = client_kwargs
        super().__init__(**kwargs)

    @classmethod
    def _strip_protocol(cls, path):
        """``ia://item/file`` (or a bare ``item/file``) becomes the download URL; URLs pass through."""
        if isinstance(path, list):
            return [cls._strip_protocol(p) for p in path]
        path = stringify_path(path)
        if path.startswith("ia://"):
            path = path[5:]
        elif "://" in path:
            return path
        return cls.download_url + path.lstrip("/")

    def unstrip_protocol(self, name):
        if name.startswith(self.download_url):
            return "ia://" + name[len(self.download_url) :]
        if name.startswith("ia://"):
            return name
        return "ia://" + name.lstrip("/")

    # archive.org answers a restricted item with 403 (401 for a bad LOW key). HTTPFileSystem
    # reports every failed HEAD/GET as FileNotFoundError and every other status through
    # raise_for_status(); both are turned into PermissionError so callers can tell "no such
    # file" from "log in".
    # HTTPFileSystem's methods take the path as the URL verbatim; the two that callers reach
    # with an ia:// path directly (open() strips before _open) map it here.
    async def _info(self, url, **kwargs):
        url = self._strip_protocol(url)
        try:
            return await super()._info(url, **kwargs)
        except FileNotFoundError as exc:
            cause = exc.__cause__
            if isinstance(cause, aiohttp.ClientResponseError) and cause.status in (401, 403):
                raise PermissionError(url) from cause
            raise

    async def _cat_file(self, url, start=None, end=None, **kwargs):
        return await super()._cat_file(self._strip_protocol(url), start=start, end=end, **kwargs)

    def _raise_not_found_for_status(self, response, url):
        if response.status in (401, 403):
            raise PermissionError(url)
        super()._raise_not_found_for_status(response, url)


# clobber=True: if a fsspec release ever lists its own "ia" implementation, ours must still win
# until this inline copy is deleted, rather than fail at import.
register_implementation("ia", InternetArchiveFileSystem, clobber=True)


def format_ia_permission_error(input_file, credentials=None):
    """The stderr message for a 401/403 from archive.org on an ia:// input."""
    credentials = credentials or load_ia_credentials()
    item = urlparse(input_file).netloc
    if credentials.anonymous:
        where = credentials.config_file or "no ia.ini found"
        how = f"no archive.org credentials ({where}), so the request was anonymous"
    else:
        where = credentials.config_file or "the environment"
        how = f"the IA-S3 keys from {where} were refused (a revoked or mistyped key looks the same)"
    return "\n".join(
        [
            f"Error: archive.org refused access to item '{item}': {how}.",
            "",
            "A restricted item needs the account that can see it to be logged in:",
            "",
            "  pip install internetarchive && ia configure     # writes ~/.config/internetarchive/ia.ini",
            "",
            f"or set {IA_ENV_ACCESS_KEY} and {IA_ENV_SECRET_KEY}. Public items need neither; check the item name.",
            f"Underlying URL: {InternetArchiveFileSystem._strip_protocol(input_file)}",
        ]
    )


# botocore only arrives transitively, via warcio[s3], and LoginTokenLoadError is newer than
# MissingDependencyException -- import them separately so a botocore predating the `aws login`
# provider still gets the MissingDependencyException handler rather than silently losing both.
try:
    from botocore.exceptions import MissingDependencyException
except ImportError:

    class MissingDependencyException(Exception):
        """Placeholder so the handler in cli() stays valid when botocore is absent."""


try:
    from botocore.exceptions import LoginTokenLoadError
except ImportError:

    class LoginTokenLoadError(Exception):
        """Placeholder so the handler in cli() stays valid when botocore is absent."""


MIME_EXTENSION_OVERRIDES = {
    "text/html": ".html",
    "text/plain": ".txt",
    "image/jpeg": ".jpg",
    # ARC-era Heritrix wrote DNS lookups as their own records with this type. It has no
    # registered extension, and ".txt" would say less than the archive knows, so name it after
    # the type rather than after the fact that the body happens to be readable.
    "text/dns": ".dns",
}

# Payload kinds settled by the URL rather than by the Content-Type. Servers hand robots.txt out as
# text/plain, text/html, application/octet-stream and worse, and none of those say "this is an
# exclusion file" — the path does. Keyed on urlparse().path exactly: RFC 9309 puts the exclusion
# file at the site root and nowhere else, so "/help/robots.txt" is an ordinary page.
#
# Add other well-known *root* paths here as they come up (e.g. "/sitemap.xml"). Kinds that live at
# arbitrary URLs cannot be caught this way at all — see choose_extension().
PATH_EXTENSION_OVERRIDES = {
    "/robots.txt": ".robots",
}

# Pseudo-header carrying the content-type the ARC record itself declared. warcio's ARC->WARC
# mapping overwrites that field with "application/http;msgtype=response" (see _ARC2WARCKeepMime),
# and for the many ARC records with no HTTP layer at all — dns:, whois:, ntp: — it is the only
# mime information the archive has. Present on ARC-derived records only; its presence is also
# how the rest of this module recognises that the input was an ARC.
ARC_CONTENT_TYPE_HEADER = "ARC-Content-Type"

DRY_RUN_MAX = 10  # hard cap on capture records scanned by --dry-run

# The record types main() actually consumes, in the order the summary table lists them.
# Anything else (resource, conversion, continuation, ...) is read and discarded, and the
# table printed by format_record_type_summary() is the only place it shows up at all.
EXTRACTED_RECORD_TYPES = ("warcinfo", "response", "revisit", "request", "metadata")


# Transient-failure policy for reading a remote input (see CountingStream).
FETCH_DEFAULT_RETRIES = 8  # retries after the first attempt
FETCH_MAX_BACKOFF = 60.0  # seconds; the cap on one exponential-backoff wait
FETCH_RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def error_status(exc):
    """HTTP status carried by an exception (aiohttp's ClientResponseError), else None."""
    status = getattr(exc, "status", None)
    return status if isinstance(status, int) else None


def retry_after_seconds(exc):
    """The Retry-After delay the server asked for, in seconds; only the delta-seconds form."""
    headers = getattr(exc, "headers", None)
    if not headers:
        return None
    try:
        return max(0.0, float(headers.get("Retry-After")))
    except (TypeError, ValueError):
        return None


def is_retryable(exc):
    """Transient failures only: throttling, server errors, timeouts, dropped connections.

    A 404/403 (fsspec raises FileNotFoundError / PermissionError) and any other 4xx are
    deterministic and re-raised at once. aiohttp's non-OSError exceptions (payload/disconnect)
    are recognised by module, so aiohttp is not imported here.
    """
    status = error_status(exc)
    if status is not None:
        return status in FETCH_RETRYABLE_STATUSES
    if isinstance(exc, (FileNotFoundError, PermissionError)):
        return False
    if isinstance(exc, (OSError, TimeoutError, asyncio.TimeoutError)):
        return True
    return type(exc).__module__.split(".")[0] == "aiohttp"


def fetch_with_retry(fetch, *, retries=FETCH_DEFAULT_RETRIES, label="", sleep=time.sleep, rng=random.random):
    """Call the zero-argument `fetch` until it returns, retrying transient failures.

    Waits Retry-After when the server sends one, otherwise an exponential backoff (2^attempt
    seconds, capped at FETCH_MAX_BACKOFF) with jitter in [0.5, 1.5). One stderr line per retry.
    Re-raises on a non-retryable error or once `retries` retries are used up.
    """
    attempts = max(1, retries + 1)
    for attempt in range(1, attempts + 1):
        try:
            return fetch()
        except Exception as exc:
            if attempt == attempts or not is_retryable(exc):
                raise
            delay = retry_after_seconds(exc)
            if delay is None:
                delay = min(FETCH_MAX_BACKOFF, 2.0**attempt) * (0.5 + rng())
            print(
                f"warning: {label}: attempt {attempt}/{attempts} failed ({exc}), retrying in {delay:.1f} s",
                file=sys.stderr,
            )
            sleep(delay)


class CountingStream(io.IOBase):
    """Read-through wrapper: tracks the position and retries transient failures.

    tell() is the count, which is what the progress bar reads (sys.stdin.buffer has a tell()
    that crashes on a pipe). A read that fails with a transient error — throttling, a 5xx, a
    connection dropped mid-block — is retried after seeking the underlying stream back to the
    count, so the caller sees one contiguous byte stream and never a duplicated or missing
    block. A stream that cannot seek (a pipe) gets no retry: there is nothing to rewind to,
    so the error propagates as before.
    """

    def __init__(self, raw_stream, *, label="", retries=FETCH_DEFAULT_RETRIES, sleep=time.sleep):
        self._stream = raw_stream
        self._bytes_read = 0
        self._label = label
        self._retries = retries
        self._sleep = sleep
        try:
            self._seekable = bool(raw_stream.seekable())
        except (AttributeError, OSError, ValueError):
            self._seekable = False

    def seekable(self):
        return self._seekable

    def seek(self, offset, whence=io.SEEK_SET):
        if not self._seekable:
            raise io.UnsupportedOperation("input is not seekable")
        self._bytes_read = self._stream.seek(offset, whence)
        return self._bytes_read

    def tell(self):
        """Acts as the progress tracker for progress bar libraries."""
        return self._bytes_read

    def _read_with_retry(self, method, size):
        attempts = 0

        def once():
            nonlocal attempts
            if attempts:  # a failed attempt may have moved the underlying position
                self._stream.seek(self._bytes_read)
            attempts += 1
            return method(size)

        if self._seekable:
            data = fetch_with_retry(once, retries=self._retries, label=self._label, sleep=self._sleep)
        else:
            data = once()
        if data:
            self._bytes_read += len(data)
        return data

    def read(self, size=-1):
        return self._read_with_retry(self._stream.read, size)

    def readline(self, size=-1):
        return self._read_with_retry(self._stream.readline, size)

    # Forward other essential methods to the underlying stream
    def readable(self):
        return getattr(self._stream, 'readable', lambda: True)()

    def close(self):
        self._stream.close()


class PrefixedStream(io.RawIOBase):
    """Replay format-detection bytes before continuing a nonseekable input."""

    def __init__(self, prefix, stream):
        self.prefix = prefix
        self.stream = stream

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.prefix:
            data = self.prefix[:len(buffer)]
            self.prefix = self.prefix[len(data):]
        else:
            data = self.stream.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


class _ARC2WARCKeepMime(ARC2WARCHeadersParser):
    """warcio's ARC->WARC header mapper, minus the content-type amnesia.

    The stock parser rewrites parts[3] to "application/http;msgtype=response" so an ARC record
    looks like a WARC application/http envelope. That is right for the envelope and wrong for the
    archive: the ARC header line's fourth field is the only place a dns:/whois:/ntp: record — which
    has no HTTP layer to fall back on — ever states what it contains. Re-attach it under
    ARC_CONTENT_TYPE_HEADER so nothing is lost.
    """

    def _get_protocol_and_headers(self, headerline, parts):
        # Read before super(), which mutates parts[3] in place for non-filedesc records.
        arc_content_type = parts[3] if len(parts) > 3 else ""
        protocol, headers = super()._get_protocol_and_headers(headerline, parts)
        headers.append((ARC_CONTENT_TYPE_HEADER, arc_content_type))
        return protocol, headers


def open_archive_iterator(stream):
    """ArchiveIterator that understands ARC as well as WARC.

    arc2warc=True is what makes ARC input work at all: without it warcio exposes the raw ARC
    5-tuple ("uri", "archive-date", ...) and every WARC-Target-URI / WARC-Date lookup in this
    module quietly returns None. It also mints a WARC-Record-ID per record, which the grouping
    dict needs as a key — ARC/1.1 predates record IDs, so every record would otherwise collide
    under the single key None and only the last one would survive into the manifest.

    The flag costs pure-WARC input nothing but warcio's per-record format-caching shortcut.
    """
    iterator = ArchiveIterator(stream, arc2warc=True)
    iterator.loader.arc_parser = _ARC2WARCKeepMime()
    return iterator


@dataclass
class RecordGroup:
    payload_filename: str = ""
    payload_size: int = 0
    response_mime_type: str | None = None
    response_warc_headers: list[tuple[str, str]] = field(default_factory=list)
    response_http_headers: list[tuple[str, str]] = field(default_factory=list)
    response_target_uri: str = ""
    response_date: str = ""
    response_record_id: str = ""
    # True when response_record_id was minted by warcio for an ARC record rather than read from
    # the archive. Usable as a grouping key, but never written out: it is a fresh random UUID on
    # every run, and a CSV consumer would reasonably read it as identifying the source record.
    response_record_id_synthetic: bool = False
    http_status_code: str = ""
    content_type_header: str = ""
    response_order: int = -1
    response_offset: int | None = None  # byte offset of the response record in the WARC
    response_length: int | None = None  # byte length of that record (gzip member size)
    http_status_line: str = ""  # Full HTTP status line, e.g. "HTTP/1.1 200 OK"
    response_domain: str = ""  # Domain from WARC-Target-URI, e.g. "example.com"
    concurrent_to: str = ""  # WARC-Concurrent-To from the response record (points to request)
    # "response" or "revisit". A revisit capture gets every CSV row a response does, but no
    # payload file: its content lives in an earlier capture, named by the refers_to_* fields.
    warc_type: str = "response"
    refers_to_record_id: str = ""  # WARC-Refers-To (on CC revisits: the request's record id)
    refers_to_target_uri: str = ""  # WARC-Refers-To-Target-URI
    refers_to_date: str = ""  # WARC-Refers-To-Date (absent on ~2% of CC revisits)
    requests: list[list[tuple[str, str]]] = field(default_factory=list)
    request_http_headers: list[list[tuple[str, str]]] = field(default_factory=list)
    request_http_lines: list[str] = field(default_factory=list)  # e.g. "GET /path HTTP/1.1"
    request_bodies: list[bytes] = field(default_factory=list)
    request_offsets: list[int | None] = field(default_factory=list)
    request_lengths: list[int | None] = field(default_factory=list)
    # (warc header pairs, body text, byte offset, byte length)
    metadata_entries: list[tuple[list[tuple[str, str]], str, int | None, int | None]] = field(default_factory=list)


def is_arc_record(record):
    """True when this record came from an ARC, i.e. warcio synthesized its WARC-* header names."""
    return record.rec_headers.get_header(ARC_CONTENT_TYPE_HEADER) is not None


def archive_header_pairs(record):
    """A record's headers, minus anything warcio invented that the archive never contained.

    For ARC input every WARC-* name is warcio's rename of a real ARC field — except
    WARC-Record-ID, which has no ARC counterpart at all and is a fresh random UUID on every run.
    Emitting it would invite a CSV consumer to read a per-run value as an identity, and it would
    break the --metadata-only invariant, which compares the metadata of two separate runs byte
    for byte.
    """
    pairs = list(record.rec_headers.headers)
    if not is_arc_record(record):
        return pairs
    return [(name, value) for name, value in pairs if name != "WARC-Record-ID"]


def normalize_mime_type(value):
    """Bare lowercase type from a Content-Type value, or "" if there isn't one."""
    if not value:
        return ""
    return value.split(";")[0].strip().lower()


def detect_mime_type(record):
    """Best available content-type for a record's payload.

    Two sources, and which one applies is decided by whether the record has an HTTP layer at all,
    never by whether that layer happened to declare a type:

      1. `record.http_headers` is not None — an HTTP transaction was captured. Its Content-Type is
         authoritative, **including when it is missing**: a capture whose server sent no
         Content-Type genuinely has no declared type, and saying so is the honest answer.
      2. `record.http_headers` is None — there was no HTTP transaction to parse, so field 4 of the
         ARC header line (ARC_CONTENT_TYPE_HEADER) is the only place the archive ever states what
         the payload contains. ARC's dns:/whois:/ntp: records are the case that matters; warcio
         also reports None for a zero-length record or a non-http(s) scheme, which are the same
         situation.

    The split is deliberately at `is None` rather than at "no Content-Type value". Letting the ARC
    type fill in for an HTTP layer that declared nothing would put a value in manifest.csv's
    detected_mime_type that its own content_type_header column cannot corroborate — and that column
    is how a CSV-only consumer checks the tool's work. Nothing is lost by the strict rule: the ARC
    declaration still reaches the output as an `arc_content_type` row in response_warc_headers.csv
    for every ARC record (see archive_header_pairs()), it is just not promoted into a column that
    cannot be cross-checked.
    """
    if record.http_headers is None:
        return normalize_mime_type(record.rec_headers.get_header(ARC_CONTENT_TYPE_HEADER)) or "application/octet-stream"
    return normalize_mime_type(record.http_headers.get_header("Content-Type")) or "application/octet-stream"


def mime_to_extension(mime_type):
    if mime_type in MIME_EXTENSION_OVERRIDES:
        return MIME_EXTENSION_OVERRIDES[mime_type]
    return mimetypes.guess_extension(mime_type) or ".unk"


def path_extension_override(target_uri):
    """Extension implied by a capture's URL alone, or None.

    Guards on netloc so an opaque scheme is never read as a path: urlparse("dns:ntsb.gov") puts
    the host in .path and leaves .netloc empty, and ARC input is full of those. A query string is
    tolerated ("/robots.txt?v=2" is the same resource, .query holds the rest); case is not, since
    the path is case-sensitive and a server is under no obligation to serve "/Robots.txt".
    """
    if not target_uri:
        return None
    parsed = urlparse(target_uri)
    if not parsed.netloc:
        return None
    return PATH_EXTENSION_OVERRIDES.get(parsed.path)


def choose_extension(mime_type, target_uri):
    """File extension for a payload: the URL where it knows better, else the declared type.

    The URL rule is deliberately unconditional — status and body length do not gate it. The
    extension records what was *requested*; whether the server actually served it is what
    http_status_code and payload_size are for in manifest.csv, and a consumer that cares must
    filter there anyway. In the EOT-2004 file that means 336 of 533 ".robots" files are in fact
    404 error pages, and the 5 zero-byte 200s — an empty robots.txt is a real allow-all answer,
    not a missing one — keep the extension they deserve.

    This mechanism only reaches kinds that live at a fixed, well-known path. Feeds do not: they
    sit at arbitrary URLs and are announced by <link rel="alternate">, so the thing that
    identifies them is their registered type (application/rss+xml, application/atom+xml) and
    they belong in MIME_EXTENSION_OVERRIDES instead. Sitemaps are half and half — "/sitemap.xml"
    is conventional enough for the table above, but the ones announced by a robots.txt "Sitemap:"
    line can be anywhere, and catching those would need the XML root element (<urlset> /
    <sitemapindex>), i.e. reading the payload rather than the headers.
    """
    return path_extension_override(target_uri) or mime_to_extension(mime_type)


# Every C0 control except TAB, plus DEL. TAB is harmless inside a quoted field and occurs
# legitimately in header values; NUL and CR/LF are not — see sanitize_csv_value().
CSV_CONTROL_RE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")

# The dialect is pinned field-by-field rather than inherited from csv.excel's class attributes,
# so a mutated global dialect can't silently change how values are quoted. No escapechar on
# purpose: QUOTE_ALL + doublequote covers every case, and setting one would double every
# backslash in a value (including the \xNN sequences sanitize_csv_value emits).
CSV_DIALECT = {
    "delimiter": ",",
    "quotechar": '"',
    "doublequote": True,
    "lineterminator": "\r\n",
    "quoting": csv.QUOTE_ALL,
}


def sanitize_csv_value(value):
    r"""Make control characters visible so CSV output stays reader-parseable.

    Header values off the wire can carry a NUL (seen in CC-MAIN-2026-21: `connection: close\x00`)
    or, via obs-fold, an embedded CR/LF. A single NUL makes csv.reader reject the whole file;
    rendering these as `\xNN` keeps rows single-line and the file parseable, without discarding
    the evidence that the byte was there.
    """
    if not isinstance(value, str):
        value = str(value)
    return CSV_CONTROL_RE.sub(lambda m: f"\\x{ord(m.group()):02x}", value)


def write_denormalized_csv(rows, label="csv"):
    """Write denormalized CSV: filename, header_name, header_value (multiple rows per file).

    Returns (content, skipped) — a row that still fails to write is reported and skipped rather
    than aborting a conversion that has already streamed the whole WARC.
    """
    sio = io.StringIO()
    writer = csv.writer(sio, **CSV_DIALECT)
    writer.writerow(["filename", "header_name", "header_value"])
    skipped = 0
    for row in rows:
        filename, header_name, header_value = row
        header_name = header_name.strip().lower().replace("-", "_")

        try:
            writer.writerow((filename, header_name, sanitize_csv_value(header_value)))
        except (csv.Error, UnicodeError) as e:
            skipped += 1
            print(f"warning: {label}: skipped header {header_name!r} of {filename}: {e}", file=sys.stderr)
    return sio.getvalue(), skipped


def write_multiline_csv(rows, label="csv"):
    """Write multiline CSV: filename, headers (one row per file, headers as multiline string).

    Returns (content, skipped) — see write_denormalized_csv().
    """
    sio = io.StringIO()
    writer = csv.writer(sio, **CSV_DIALECT)
    writer.writerow(["filename", "headers"])
    skipped = 0
    for filename, header_pairs in rows:
        headers_str = "\n".join(
            f"{name.replace('-', '_').lower()}: {sanitize_csv_value(value)}" for name, value in header_pairs
        )
        try:
            writer.writerow([filename, headers_str])
        except (csv.Error, UnicodeError) as e:
            skipped += 1
            print(f"warning: {label}: skipped headers of {filename}: {e}", file=sys.stderr)
    return sio.getvalue(), skipped


# A warc-fields name is an HTTP token (RFC 9110 5.6.2). Checking the charset, not just the
# presence of a colon, is what stops a one-line JSON body ({"just": "json"}) from being read as a
# field named '{"just"' — a real risk, since some producers put JSON in a metadata record.
WARC_FIELD_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+\-.^_`|~]+$")


def parse_warc_fields(text):
    r"""Parse an application/warc-fields body into (name, value) pairs.

    Returns None when the body doesn't look like warc-fields, so callers keep the raw block
    instead of mangling something that was never a field list (a JSON blob, free text).
    Only the first ':' splits a line: CC emits fields like
    `http-header-user-agent: Mozilla/5.0 (X11; Linux)` whose value carries its own colons.
    Duplicate names are kept as separate pairs, the way repeated WARC headers already are.
    """
    pairs = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line.strip():
            continue
        if line[0] in " \t":
            # obs-fold continuation of the previous field
            if not pairs:
                return None
            name, value = pairs[-1]
            pairs[-1] = (name, f"{value} {line.strip()}")
            continue
        name, sep, value = line.partition(":")
        if not sep or not WARC_FIELD_NAME_RE.match(name.strip()):
            return None
        pairs.append((name.strip(), value.strip()))
    return pairs or None


def flatten_body_rows(body_text, prefix="_body"):
    """Shallow-flatten a warc-fields body into ("_body.<field>", value) pairs.

    One level only: a field whose value is JSON (CC's languages-cld2) stays a single opaque
    value, because the list nested inside it doesn't flatten into columns usefully. Names are
    normalized here rather than left to the writers, since write_denormalized_csv() and
    write_multiline_csv() normalize slightly differently. A body that isn't warc-fields falls
    back to one raw row, so nothing is lost.
    """
    pairs = parse_warc_fields(body_text)
    if pairs is None:
        return [(prefix, body_text)]
    return [(f"{prefix}.{n.strip().lower().replace('-', '_')}", v) for n, v in pairs]


def record_location_pairs(offset, length):
    """Pseudo-headers locating a record inside the source WARC.

    Same triple a CDX index carries (filename, offset, length): with the WARC filename from
    manifest.csv, these two make a record re-fetchable with a single HTTP range request,
    because each record is its own gzip member.
    """
    if offset is None or length is None:
        return []
    return [("warc_record_offset", str(offset)), ("warc_record_length", str(length))]


def request_line_pairs(line):
    """Split an HTTP request line into request_method / request_target pseudo-header pairs.

    Expects "GET /path HTTP/1.1". A leading HTTP/x token is skipped rather than trusted, so a
    line assembled protocol-first can't turn into a row claiming the method is "HTTP/1.1".
    """
    parts = line.split()
    if parts and parts[0].upper().startswith("HTTP/"):
        parts = parts[1:]
    if len(parts) >= 2:
        return [("request_method", parts[0]), ("request_target", parts[1])]
    return []


MANIFEST_COLUMNS = (
    "filename",
    # "response" or "revisit". Revisit rows name no file in the zip (their filename is the
    # synthetic {counter}.revisit key); filter warc_type == "response" for the files that exist.
    "warc_type",
    "warc_record_id",
    "warc_target_uri",
    "warc_date",
    "http_status_code",
    "detected_mime_type",
    "content_type_header",
    "payload_size",
    # The re-fetch pointer of a revisit: which capture holds the content this one deduplicated.
    # Empty on response rows (and warc_refers_to_date is absent on a few CC revisits).
    "warc_refers_to_target_uri",
    "warc_refers_to_date",
    # Where this record came from: enough to re-fetch it from this row alone, with no join
    # against warcinfo.csv and no knowledge of the zip it was extracted from.
    "warc_filename",
    "source_uri",
    "warc_record_offset",
    "warc_record_length",
)


def write_manifest_csv(entries, label="manifest.csv"):
    """Write the wide CSV mirror of manifest.jsonl: one row per capture, one column per key.

    Fed from the same entry dicts as the JSONL so the two files cannot drift.
    Returns (content, skipped) - see write_denormalized_csv().
    """
    sio = io.StringIO()
    writer = csv.writer(sio, **CSV_DIALECT)
    writer.writerow(list(MANIFEST_COLUMNS))
    skipped = 0
    for entry in entries:
        try:
            writer.writerow([sanitize_csv_value(entry.get(column, "")) for column in MANIFEST_COLUMNS])
        except (csv.Error, UnicodeError) as e:
            skipped += 1
            print(f"warning: {label}: skipped entry {entry.get('filename')!r}: {e}", file=sys.stderr)
    return sio.getvalue(), skipped


def build_warcinfo_rows(warcinfos, source_uri=""):
    """Build denormalized and multiline CSV rows for the warcinfo record(s).

    warcinfo is crawl-level and belongs to no payload file, so the filename column carries a
    synthetic key: "warcinfo", then "warcinfo.1" etc. for the extra records a concatenated
    WARC brings along.

    `source_uri` is the input this zip was converted from, recorded as a synthetic row. The
    WARC's own WARC-Filename says what the file is called; this says where it was read from,
    which is what a range request actually needs. Emitted even when the WARC carries no
    warcinfo record at all, so the provenance is never lost.
    """
    rows = []
    multi = []
    for i, (headers, body_text, offset, length) in enumerate(warcinfos):
        key = "warcinfo" if i == 0 else f"warcinfo.{i}"
        pairs = record_location_pairs(offset, length) + list(headers)
        for n, v in pairs:
            rows.append((key, str.lower(n.replace("-", "_")), v))
        rows.extend((key, n, v) for n, v in flatten_body_rows(body_text))
        multi.append((key, pairs + [("_body", body_text)]))
    if source_uri:
        rows.insert(0, ("warcinfo", "source_uri", source_uri))
        if multi:
            multi[0] = (multi[0][0], [("source_uri", source_uri)] + multi[0][1])
        else:
            multi.append(("warcinfo", [("source_uri", source_uri)]))
    return rows, multi


def write_warcinfo_files(zip_file, root_dir, warcinfos):
    """Write the raw warcinfo record(s): WARC headers and warc-fields body, wire bytes preserved."""
    zip_file.writestr(
        f"{root_dir}/warcinfo.warc",
        "\n\n".join("\n".join(f"{n}: {v}" for n, v in headers) for headers, _body, _o, _l in warcinfos),
    )
    zip_file.writestr(
        f"{root_dir}/warcinfo.warc-fields",
        "\n\n".join(body for _headers, body, _o, _l in warcinfos),
    )


def format_record_type_summary(counts):
    """Aligned per-type table of every record read, extracted types first.

    Types outside EXTRACTED_RECORD_TYPES were read and discarded, and are flagged as such:
    a `resource` record with no metadata pointing at it leaves no other trace in the output.
    Zero-count types are omitted.
    """
    ordered = [t for t in EXTRACTED_RECORD_TYPES if counts.get(t)]
    ordered += sorted(t for t in counts if t not in EXTRACTED_RECORD_TYPES and counts[t])
    if not ordered:
        return "Record types: none"
    name_width = max(len(t) for t in ordered)
    count_width = max(len(str(counts[t])) for t in ordered)
    lines = ["Record types:"]
    for t in ordered:
        line = f"  {t:<{name_width}}  {counts[t]:>{count_width}}"
        if t not in EXTRACTED_RECORD_TYPES:
            line += "  (not extracted)"
        lines.append(line)
    return "\n".join(lines)


def get_file_size(input_file):
    """Get file size, handling both local paths and remote URIs."""
    try:
        return Path(input_file).stat().st_size
    except (OSError, ValueError):
        return None


def new_run_id():
    """4-char hex that makes one run's outputs unique: shared by the zip name and the root dir."""
    return secrets.token_hex(2)


def build_root_dir_name(crawl_name, partial=False, run_id=None):
    """Build a unique root directory name from a crawl name.

    Format: {crawl_name}_{YYYYMMDDTHHMMSS}_{4-char hex suffix}[_partial]
    The hex suffix doesn't affect sort order since it comes after the timestamp. `partial` is
    set iff --limit was given. `run_id` is the hex; main() passes the same one it gave
    default_output_path(), so the zip on disk and the directory inside it carry the same tag.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    suffix = run_id or new_run_id()
    if partial:
        suffix += "_partial"

    return f"{crawl_name}_{timestamp}_{suffix}"


def input_basename(input_file):
    """Basename of the input, whatever shape it comes in.

    The README's inputs are local paths, `s3://bucket/key`, `https://host/path`, the same with a
    query string (`https://huggingface.co/.../X.warc.gz?download=true`), and `-` for stdin. A
    plain posixpath.basename() keeps the query string, which would put `?download=true` in the
    zip name and the root directory. URIs are parsed and only the path's last segment kept;
    stdin has no name and is labelled "stdin".
    """
    if input_file == "-":
        return "stdin"
    parsed = urlparse(input_file)
    if len(parsed.scheme) > 1 and parsed.fragment.startswith("/"):
        return posixpath.basename(parsed.fragment)
    if parsed.scheme and parsed.netloc:
        return posixpath.basename(parsed.path.rstrip("/"))
    # A local path: os.path, so a Windows `C:\dir\x.warc.gz` (scheme "c", no netloc) splits on `\`.
    return os.path.basename(input_file.rstrip("/\\"))


def default_output_path(input_file, partial=False, run_id=None):
    """Default zip path when --output is not given: {input_basename}_{hex}[_partial].zip.

    The .warc.gz / .warc / .arc.gz / .arc / .wacz suffix is stripped and .zip appended. The hex is the
    run id (see new_run_id) — without it Common Crawl's `warc/`, `crawldiagnostics/` and
    `robotstxt/` files, which share a basename and differ only by directory, overwrite each
    other's zip. `_partial` follows the same rule as the root directory inside the zip (set iff
    --limit was given). Written to the current directory.
    """
    basename = input_basename(input_file)
    label = extract_crawl_name(basename) if basename else "unknown"
    suffix = run_id or new_run_id()
    if partial:
        suffix += "_partial"
    return Path(f"{label}_{suffix}.zip")


def extract_crawl_name(warc_filename):
    """Extract a clean crawl name from a WARC-Filename header value.

    Strips path and extensions like .warc.gz to get a usable directory name. Longest suffix
    first, so .warc.gz is not left holding a stray ".warc".
    """
    name = posixpath.basename(warc_filename)
    for ext in (".warc.gz", ".warc", ".arc.gz", ".arc", ".wacz"):
        if name.lower().endswith(ext):
            return name[: -len(ext)]
    return name


def build_group_metadata(group, warc_filename="", source_uri=""):
    """Build CSV rows and JSONL entry for a RecordGroup whose payload is already in the zip."""
    payload_filename = group.payload_filename

    # Response WARC headers, led by the record's location in the source WARC
    response_warc_pairs = record_location_pairs(group.response_offset, group.response_length)
    response_warc_pairs += group.response_warc_headers
    response_warc_rows = [(payload_filename, str.lower(n), v) for n, v in response_warc_pairs]
    response_warc_multi = (payload_filename, response_warc_pairs)

    # Response HTTP headers, led by a synthetic status_code row so the status is greppable.
    # Deliberately not the status line: CC's WARCs claim HTTP/1.1 even for h2 captures. The true
    # protocol is already in response_warc_headers.csv as warc_protocol rows.
    status_pairs = [("status_code", group.http_status_code)] if group.http_status_code else []
    response_http_pairs = status_pairs + group.response_http_headers
    # A capture with no HTTP layer at all still gets one blank row, so both response_http views
    # carry every payload file and a consumer filtering manifest.csv down to a subset can join on
    # `filename` without hitting a gap. ARC's dns:/whois:/ntp: records are the real case: they are
    # complete captures that simply never had an HTTP transaction, so "no headers" is the answer,
    # not a missing record. The multiline CSV already emitted a blank row here; this keeps the
    # denormalized one from disagreeing about which files exist.
    response_http_rows = (
        [(payload_filename, str.lower(n), v) for n, v in response_http_pairs]
        if response_http_pairs
        else [(payload_filename, "", "")]
    )
    response_http_multi = (payload_filename, response_http_pairs)

    # Request WARC and HTTP headers (all requests use the response's payload_filename).
    # The HTTP side used to reach sidecar files only, so flat format lost it entirely.
    request_warc_rows = []
    request_warc_multi_entries = []
    request_http_rows = []
    request_http_multi_entries = []
    for i, req_pairs in enumerate(group.requests):
        offset = group.request_offsets[i] if i < len(group.request_offsets) else None
        length = group.request_lengths[i] if i < len(group.request_lengths) else None
        req_pairs = record_location_pairs(offset, length) + req_pairs
        for n, v in req_pairs:
            request_warc_rows.append((payload_filename, str.lower(n.replace("-", "_")), v))
        request_warc_multi_entries.append((payload_filename, req_pairs))

        http_pairs = group.request_http_headers[i] if i < len(group.request_http_headers) else []
        request_line = group.request_http_lines[i] if i < len(group.request_http_lines) else ""
        http_pairs = request_line_pairs(request_line) + http_pairs
        if http_pairs:
            for n, v in http_pairs:
                request_http_rows.append((payload_filename, str.lower(n.replace("-", "_")), v))
            request_http_multi_entries.append((payload_filename, http_pairs))

    # Metadata entries (all use the response's payload_filename). The denormalized CSV gets the
    # warc-fields body shallow-flattened so each field can be grepped; the multiline CSV keeps the
    # raw block, so flat-format output still reproduces the wire bytes despite having no
    # .metadata.warc-fields sidecar.
    metadata_rows = []
    metadata_multi_entries = []
    for meta_pairs, body_text, offset, length in group.metadata_entries:
        meta_pairs = record_location_pairs(offset, length) + meta_pairs
        for n, v in meta_pairs:
            metadata_rows.append((payload_filename, str.lower(n.replace("-", "_")), v))
        metadata_rows.extend((payload_filename, n, v) for n, v in flatten_body_rows(body_text))
        all_pairs = meta_pairs + [("_body", body_text)]
        metadata_multi_entries.append((payload_filename, all_pairs))

    # JSONL manifest entry
    jsonl_entry = {
        "filename": payload_filename,
        "warc_type": group.warc_type,
        # Blank rather than a per-run random UUID when the source was an ARC: the field does not
        # exist in ARC/1.1. warc_record_offset/length still make the row re-fetchable on its own.
        "warc_record_id": "" if group.response_record_id_synthetic else (group.response_record_id or ""),
        "warc_target_uri": group.response_target_uri,
        "warc_date": group.response_date,
        "http_status_code": group.http_status_code,
        "detected_mime_type": group.response_mime_type or "application/octet-stream",
        "content_type_header": group.content_type_header,
        "payload_size": group.payload_size,
        "warc_refers_to_target_uri": group.refers_to_target_uri,
        "warc_refers_to_date": group.refers_to_date,
        "warc_filename": warc_filename,
        "source_uri": source_uri,
        "warc_record_offset": "" if group.response_offset is None else group.response_offset,
        "warc_record_length": "" if group.response_length is None else group.response_length,
    }

    return {
        "response_warc_rows": response_warc_rows,
        "response_warc_multi": response_warc_multi,
        "response_http_rows": response_http_rows,
        "response_http_multi": response_http_multi,
        "request_warc_rows": request_warc_rows,
        "request_warc_multi": request_warc_multi_entries,
        "request_http_rows": request_http_rows,
        "request_http_multi": request_http_multi_entries,
        "metadata_rows": metadata_rows,
        "metadata_multi": metadata_multi_entries,
        "jsonl_entry": jsonl_entry,
    }


def write_sidecar_files(zip_file, root_dir, group):
    """Write per-file sidecar metadata for a single capture (sidecar format only)."""
    base = f"{root_dir}/{group.response_domain}/{group.payload_filename}"

    # Response WARC headers
    zip_file.writestr(
        f"{base}.response.warc",
        "\n".join(f"{n}: {v}" for n, v in group.response_warc_headers),
    )

    # Response HTTP headers (with status line)
    if group.response_http_headers:
        lines = []
        if group.http_status_line:
            lines.append(group.http_status_line)
        lines.extend(f"{n}: {v}" for n, v in group.response_http_headers)
        zip_file.writestr(f"{base}.response.http", "\n".join(lines))

    # Request sidecars (merged if multiple request records)
    if group.requests:
        warc_parts = []
        http_parts = []
        body_parts = []
        for i, warc_hdrs in enumerate(group.requests):
            warc_parts.append("\n".join(f"{n}: {v}" for n, v in warc_hdrs))
            if i < len(group.request_http_headers):
                http_lines = []
                if i < len(group.request_http_lines) and group.request_http_lines[i]:
                    http_lines.append(group.request_http_lines[i])
                http_lines.extend(f"{n}: {v}" for n, v in group.request_http_headers[i])
                http_parts.append("\n".join(http_lines))
            if i < len(group.request_bodies):
                body_parts.append(group.request_bodies[i])
        zip_file.writestr(f"{base}.request.warc", "\n\n".join(warc_parts))
        if http_parts:
            zip_file.writestr(f"{base}.request.http", "\n\n".join(http_parts))
        if any(body_parts):
            zip_file.writestr(f"{base}.request.json", b"\n\n".join(body_parts))

    # Metadata sidecars (merged if multiple metadata records)
    if group.metadata_entries:
        warc_parts = []
        body_parts = []
        for meta_headers, body_text, _offset, _length in group.metadata_entries:
            warc_parts.append("\n".join(f"{n}: {v}" for n, v in meta_headers))
            body_parts.append(body_text)
        zip_file.writestr(f"{base}.metadata.warc", "\n\n".join(warc_parts))
        zip_file.writestr(f"{base}.metadata.warc-fields", "\n\n".join(body_parts))


def wacz_member_source(input_file, member):
    """Use an ordinary package/member path, keeping URL query parameters on the URL."""
    parsed = urlparse(input_file)
    if parsed.scheme and len(parsed.scheme) > 1:
        # Check the path itself: a query such as ?filename=x.wacz does not make it a .wacz path.
        if parsed.query or parsed.fragment or not parsed.path.lower().endswith(".wacz"):
            return input_file.partition("#")[0] + "#/" + quote(member, safe="/")
        return parsed._replace(path=parsed.path.rstrip("/") + "/" + quote(member, safe="/")).geturl()
    return input_file.rstrip("/\\") + "/" + member


def wacz_input_paths(input_file, *, include_file=False):
    """Possible package/member boundaries, without changing URL query parameters."""
    parsed = urlparse(input_file)
    is_uri = bool(parsed.scheme and len(parsed.scheme) > 1)
    # An explicit fragment identifies the member without probing a URL inside the package.
    if is_uri and parsed.fragment.startswith("/"):
        yield input_file.partition("#")[0], unquote(parsed.fragment[1:])
        return
    path = parsed.path if is_uri else input_file
    for match in re.finditer(r"(?i)\.wacz[/\\]", path):
        package, member = path[:match.end() - 1], path[match.end():]
        if member:
            if is_uri:
                package = parsed._replace(path=package).geturl()
                member = unquote(member)
            yield package, member.replace("\\", "/")
    if include_file:
        yield input_file, None


def output_overwrites_input(input_file, outputs):
    """Check actual local output paths before creating any ZIPs."""
    parsed = urlparse(input_file)
    if input_file == "-" or (len(parsed.scheme) > 1 and parsed.scheme != "file"):
        return False
    source = input_file
    if parsed.scheme == "file":
        source = url2pathname(("//" + parsed.netloc if parsed.netloc else "") + parsed.path)
    if any(Path(output).resolve() == Path(source).resolve() for output in outputs):
        print(f"error: Output would overwrite input: {input_file}", file=sys.stderr)
        return True
    return False


def main(input_file, output_path=None, dry_run=False, limit=None, output_format="flat", metadata_only=False,
         select=None, profile=None):
    """Read WARC/ARC input or pass embedded WARC streams from a WACZ to the same converter."""
    # Prefer a real file for ambiguous .wacz/ paths. An explicit #/ needs no fallback.
    candidates = reversed(list(wacz_input_paths(input_file, include_file=True)))
    with ExitStack() as stack:
        original_error = None
        for path, warc_member in candidates:
            open_kwargs = {"profile": profile} if profile and urlparse(path).scheme == "s3" else {}
            try:
                raw_stream = stack.enter_context(fsspec_open(path, "rb", default_fh=sys.stdin.buffer, **open_kwargs))
            except (FileNotFoundError, NotADirectoryError, IsADirectoryError, FileExistsError, PermissionError) as exc:
                # Missing objects can return access denied, e.g. S3 without list permission.
                original_error = original_error or exc
                continue
            input_file = path
            break
        else:
            raise original_error
        file_size = getattr(raw_stream, "size", None) or get_file_size(input_file)
        # Keep retry handling active during detection and ZIP random-access reads.
        reader = CountingStream(raw_stream, label=input_file)
        # Read the signature fully even when the source returns short chunks.
        prefix = bytearray()
        while len(prefix) < 4:
            chunk = reader.read(4 - len(prefix))
            if not chunk:
                break
            prefix.extend(chunk)
        is_wacz = (warc_member is not None or input_basename(input_file).lower().endswith(".wacz")
                   or bytes(prefix) in (b"PK\x03\x04", b"PK\x05\x06"))
        options = dict(dry_run=dry_run, limit=limit, output_format=output_format,
                       metadata_only=metadata_only, select=select)
        seekable = reader.seekable()
        if seekable:
            reader.seek(0)
        # WARC and nonseekable ZIP inputs receive the exact same bytes as the source.
        with io.BufferedReader(PrefixedStream(bytes(prefix), reader)) if not seekable else nullcontext(
            reader
        ) as stream:
            if not is_wacz:
                if not dry_run and output_path and output_overwrites_input(input_file, [output_path]):
                    return 1
                return convert_archive(input_file, output_path, _stream=stream, _file_size=file_size, **options)
            # ZIP needs random access. Use seekable sources in place, spool only pipes.
            with nullcontext(stream) if seekable else tempfile.TemporaryFile() as container:
                if not seekable:
                    shutil.copyfileobj(stream, container)
                    if file_size is not None and container.tell() != file_size:
                        print(f"warning: Incomplete WACZ download: {input_file}", file=sys.stderr)
                        return 1
                    container.seek(0)
                try:
                    with zipfile.ZipFile(container) as archive:
                        return convert_wacz(archive, input_file, output_path, warc_member=warc_member, **options)
                except zipfile.BadZipFile as exc:
                    print(f"warning: Invalid or incomplete WACZ {input_file}: {exc}", file=sys.stderr)
                    return 1


def suffixed_output_path(output_path, suffix):
    """Give each WARC and the supporting WACZ files a separate output ZIP."""
    path = Path(output_path)
    return path.with_name(f"{path.stem}_{suffix}{path.suffix}")


def convert_wacz(archive, input_file, output_path=None, *, dry_run=False, limit=None,
                 output_format="flat", metadata_only=False, select=None, warc_member=None):
    """Convert each embedded WARC and preserve the remaining package files."""
    run_id = new_run_id()
    output_path = output_path or default_output_path(input_file, partial=limit is not None, run_id=run_id)
    # Read a selection once, since its CSV may itself come from stdin.
    rows, failures = read_select_rows(select) if select and not dry_run else ([], 0)
    members = [member for member in archive.infolist()
               if not member.is_dir() and member.filename.lower().endswith((".warc", ".warc.gz"))]
    if not members:
        print(f"warning: No WARC files in {input_file}", file=sys.stderr)
        return 1
    member_paths = {member.filename for member in members}
    if warc_member is not None:
        members = [member for member in members if member.filename == warc_member]
        if not members:
            print(f"error: WARC member not found in {input_file}: {warc_member}", file=sys.stderr)
            return 1
    warc_count = len(members)
    outputs = [suffixed_output_path(output_path, f"{i:03d}") if warc_count > 1 else output_path
               for i in range(warc_count)]
    other_path = suffixed_output_path(output_path, "wacz")
    if not dry_run and output_overwrites_input(input_file, [*outputs, other_path]):
        return 1
    # Resolve each row to a member before comparing offsets, which are only unique
    # within a WARC. A package can move between local storage and a remote service.
    declared_names = None
    unique_rows = {}
    foreign = Counter()
    for row in rows:
        foreign_name = row.warc_filename or input_basename(row.source_uri) or "?"
        member_name = None
        package_paths = list(wacz_input_paths(row.source_uri))
        if package_paths:
            matches = [name for package, name in package_paths
                       if row_names_input(replace(row, source_uri=package, warc_filename=""), input_file, "")]
            if not matches:
                foreign[input_basename(package_paths[-1][0])] += 1
                continue  # Another package, just as standalone WARC selection ignores other files.
            member_name = next((name for name in matches if name in member_paths), matches[-1])
        if member_name is None and row.source_uri:
            parsed_source = urlparse(row.source_uri)
            is_uri = len(parsed_source.scheme) > 1
            source_path = parsed_source.path if is_uri else row.source_uri
            source_path = source_path.replace("\\", "/")
            member_path = unquote(source_path) if is_uri else source_path
            matches = [name for name in member_paths if member_path.endswith("/" + name)]
            if matches:
                # Extensionless packages and stdin also produce package/member source paths.
                package = member_path.removesuffix("/" + max(matches, key=len))
                matches = [name for name in matches
                           if row.source_uri.startswith("-/") or row_names_input(
                               replace(row, source_uri=source_path.rsplit(
                                   "/" + (quote(name, safe="/") if is_uri else name), 1)[0], warc_filename=""),
                               input_file, "")]
                if not matches:
                    foreign[input_basename(package)] += 1
                    continue
            member_name = matches[0] if len(matches) == 1 else None
        if member_name is None and (row.source_uri or row.warc_filename):
            if declared_names is None:
                declared_names = {}
                for member in members:
                    with archive.open(member) as stream:
                        first = next(open_archive_iterator(stream), None)
                        name = (first.rec_headers.get_header("WARC-Filename")
                                if first is not None and first.rec_type == "warcinfo" else "")
                    declared_names[member.filename] = name or input_basename(member.filename)
            # Match either name, exactly as standalone WARC selection does.
            matches = [name for name, declared_name in declared_names.items()
                       if row_names_input(row, name, declared_name)]
            if len(matches) > 1:
                print(f"error: {select} line {row.line}: selection names multiple WARCs. "
                      "Keep source_uri or specify package.wacz/path/to/file.warc.gz as input", file=sys.stderr)
                return 2
            if not matches:
                foreign[foreign_name] += 1
                continue
            member_name = matches[0]
        if member_name is None:
            if warc_count > 1:
                print(f"error: {select} line {row.line}: an offset alone is ambiguous in a multi-WARC package. "
                      "Keep source_uri or warc_filename, or specify package.wacz/path/to/file.warc.gz as input",
                      file=sys.stderr)
                return 2
            member_name = members[0].filename
        if warc_member is not None and member_name != warc_member:
            foreign[member_name] += 1
            continue
        # Names have been resolved. Use the normal WARC matcher inside the converter.
        unique_rows.setdefault((member_name, row.offset), replace(
            row, source_uri=wacz_member_source(input_file, member_name)))
    report_foreign_rows(foreign, "WARC or WACZ")
    selection = list(unique_rows.values())
    handled_lines = set()
    warc_index = 0
    other_members = [member for member in archive.infolist()
                     if member.is_dir() or not member.filename.lower().endswith((".warc", ".warc.gz"))]
    for member in members:
        source_uri = wacz_member_source(input_file, member.filename)
        member_rows = [row for (name, _), row in unique_rows.items() if name == member.filename]
        print(f"WACZ member {warc_index:03d}: {member.filename}")
        with archive.open(member) as stream:
            failures += convert_archive(
                source_uri, outputs[warc_index],
                dry_run=dry_run, limit=limit, output_format=output_format,
                metadata_only=metadata_only, select=select if not dry_run else None, _stream=stream,
                _file_size=member.file_size, _selection=(member_rows, 0),
                _allow_empty_select=True,
                _handled_lines=handled_lines,
                _run_id=run_id,
            ) or 0
        warc_index += 1
    if dry_run:
        print(f"[dry-run] WACZ: {warc_index} WARC file(s), {len(other_members)} non-WARC entry/entries")
    else:
        with zipfile.ZipFile(other_path, "w") as output:
            output.comment = archive.comment
            for member in other_members:
                # Keep paths, ZIP metadata, directories, duplicate names and binary contents.
                # Never extract member names onto the local filesystem.
                info = copy.copy(member)
                # ZIP64 sizes/offsets describe the source archive. Let zipfile regenerate them.
                info.extra = b""
                extra = member.extra
                while len(extra) >= 4:
                    size = int.from_bytes(extra[2:4], "little") + 4
                    if extra[:2] != b"\x01\x00":
                        info.extra += extra[:size]
                    extra = extra[size:]
                with archive.open(member) as source, output.open(info, "w", force_zip64=True) as target:
                    shutil.copyfileobj(source, target)
        print(f"Created {other_path}: {len(other_members)} non-WARC entry/entries")
    if select and not dry_run:
        # A member may select nothing. Report missing rows across the whole WACZ instead.
        target = wacz_member_source(input_file, warc_member) if warc_member else input_file
        unmatched = sum(row.line not in handled_lines for row in selection)
        if unmatched:
            print(f"warning: {unmatched} row(s) of {select} match no capture in {target}", file=sys.stderr)
            failures += unmatched
        elif not handled_lines and not failures:
            print(f"warning: {select} selected nothing from {target}", file=sys.stderr)
            failures = 1
    return failures


def convert_archive(input_file, output_path=None, dry_run=False, limit=None, output_format="flat",
                    metadata_only=False, select=None, *, _stream=None, _file_size=None,
                    _selection=None, _allow_empty_select=False, _handled_lines=None, _run_id=None):
    # Internal arguments let WACZ reuse this converter with an already open member,
    # a shared selection, and one run ID. Direct WARC/ARC calls use the defaults.
    # Supplied streams already have source-level retries. The progress wrapper must not retry again.
    file_size = _file_size if _stream is not None else get_file_size(input_file)
    partial = limit is not None

    if dry_run:
        capped = limit is None or limit > DRY_RUN_MAX
        if capped:
            limit = DRY_RUN_MAX
            print(
                f"Warning: --dry-run scans at most {DRY_RUN_MAX} capture records.",
                file=sys.stderr,
            )

        record_types = Counter()
        sample_uris = []
        sample_mimes = set()
        limit_reached = False

        # The caller owns a WACZ member stream, so this scope must not close it.
        with nullcontext(_stream) if _stream is not None else fsspec_open(
            input_file, "rb", default_fh=sys.stdin.buffer
        ) as stream:
            stream = CountingStream(stream, label=input_file, retries=0 if _stream is not None else FETCH_DEFAULT_RETRIES)
            with tqdm(total=file_size, unit="B", unit_scale=True, desc="Scanning") as pbar:
                for record in open_archive_iterator(stream):
                    if limit_reached and record.rec_type in ("response", "revisit"):
                        break
                    record_types[record.rec_type] += 1
                    record.content_stream().read()
                    if record.rec_type in ("response", "revisit"):
                        uri = record.rec_headers.get_header("WARC-Target-URI") or "unknown"
                        mime = detect_mime_type(record)
                        if len(sample_uris) < 5:
                            sample_uris.append(uri)
                        sample_mimes.add(mime)
                        if limit is not None and record_types["response"] + record_types["revisit"] >= limit:
                            limit_reached = True
                    pbar.update(stream.tell() - pbar.n)

        if not limit_reached:
            limit_note = ""
        elif capped:
            limit_note = f" (stopped at the --dry-run cap of {limit})"
        else:
            limit_note = f" (stopped at --limit {limit})"
        print(
            f"[dry-run] {record_types['response']} responses, {record_types['request']} requests, "
            f"{record_types['metadata']} metadata records{limit_note}"
        )
        print(f"[dry-run] Sample URIs: {sample_uris}")
        print(f"[dry-run] Detected mime-types: {sorted(sample_mimes)}")
        return

    groups = {}  # response WARC-Record-ID -> RecordGroup
    pending_requests = {}  # request WARC-Record-ID -> list of header tuples
    order_counter = 0
    counter = 1_000_000
    root_dir = None  # resolved from first warcinfo record
    warcinfos = []  # list[(warc_header_pairs, body_text, offset, length)] - crawl-level provenance
    warc_filename = ""  # WARC-Filename from the warcinfo record; every manifest row repeats it

    # Fallback crawl name from input filename (same label default_output_path uses)
    basename = input_basename(input_file)
    fallback_crawl_name = extract_crawl_name(basename) if basename else "unknown"

    record_types = Counter()  # every record read, by WARC-Type — extracted or not
    limit_reached = False
    download_size_mismatch = False

    # One run id for the zip name and the root directory, so the two can be matched on disk.
    # An explicit --output is used verbatim; the default shares the root directory's hex and
    # _partial rule.
    run_id = _run_id or new_run_id()
    if output_path is None:
        output_path = str(default_output_path(input_file, partial, run_id))

    # --select (`select` is a manifest.csv path): the WARC is still read end to end, and a capture
    # whose response/revisit offset is not in the CSV is dropped whole — its request and metadata
    # records too, wherever they sit relative to it. `wanted` is resolved at the first capture,
    # once the warcinfo record has said what the input calls itself.
    select_rows, select_skipped = _selection if _selection is not None else (
        read_select_rows(select) if select else ([], 0)
    )
    wanted = None  # {offset: SelectRow} still to be seen
    dropped_ids = set()  # record ids of dropped captures, and of the requests they name
    previous_request = None
    adjacent_requests = {}
    explicit_request_ids = set()

    # response -> Record id  <-> metadata -
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as outer_zip:
        # Pass 1: Read WARC, write payloads immediately, buffer only headers
        with nullcontext(_stream) if _stream is not None else fsspec_open(
            input_file, "rb", default_fh=sys.stdin.buffer
        ) as raw_stream:
            # fsspec HTTP/S3 handles expose the response size when the server provides one.
            # Count reads ourselves so an early EOF is not mistaken for a complete archive.
            # if we ever decide to add partial-range downloads, this needs to account for that
            expected_size = getattr(raw_stream, "size", None) or file_size
            stream = CountingStream(raw_stream, label=input_file, retries=0 if _stream is not None else FETCH_DEFAULT_RETRIES)
            pbar = tqdm(total=file_size, unit="B", unit_scale=True, desc="Reading WARC")
            # Held by name rather than iterated anonymously: get_record_offset() /
            # get_record_length() hang off the iterator, not the record.
            record_iter = open_archive_iterator(stream)
            for record in record_iter:
                rec_type = record.rec_type

                adjacent_request = previous_request
                previous_request = None
                if limit_reached:
                    if rec_type in ("response", "revisit"):
                        break
                    # An unlinked request after the last adjacent pair belongs to the next
                    # capture. Keep draining explicitly linked requests and metadata.
                    if (rec_type == "request" and adjacent_requests
                            and not record.rec_headers.get_header("WARC-Concurrent-To")
                            and not any(record.rec_headers.get_header("WARC-Record-ID") in
                                        (g.concurrent_to, g.refers_to_record_id) for g in groups.values())):
                        break
                # Counted after the --limit break so the unconsumed next capture stays out,
                # and before the warcinfo `continue` so every record read is in the table.
                record_types[rec_type] += 1

                if rec_type == "warcinfo":
                    body_text = record.content_stream().read().decode("utf-8", errors="replace")
                    warcinfos.append(
                        (
                            archive_header_pairs(record),
                            body_text,
                            record_iter.get_record_offset(),
                            record_iter.get_record_length(),
                        )
                    )
                    if root_dir is None:
                        warc_filename = record.rec_headers.get_header("WARC-Filename") or ""
                        crawl_name = extract_crawl_name(warc_filename) if warc_filename else fallback_crawl_name
                        root_dir = build_root_dir_name(crawl_name, partial, run_id)
                    pbar.update(stream.tell() - pbar.n)
                    continue

                # Resolve root_dir before first payload write if no warcinfo appeared
                if root_dir is None:
                    root_dir = build_root_dir_name(fallback_crawl_name, partial, run_id)

                if rec_type in ("response", "revisit"):
                    # Number every capture in source order, including those not selected.
                    # This keeps filenames stable between full and subset conversions.
                    capture_number = counter
                    counter += 1
                    payload = record.content_stream().read()
                    record_id = record.rec_headers.get_header("WARC-Record-ID")
                    explicit_request_ids.add(record.rec_headers.get_header("WARC-Concurrent-To"))
                    if rec_type == "revisit":
                        explicit_request_ids.add(record.rec_headers.get_header("WARC-Refers-To"))
                    # Some writers omit record links but store a request directly before
                    # its response. Require the same URL and no explicit links.
                    if (rec_type == "response" and adjacent_request
                            and not record.rec_headers.get_header("WARC-Concurrent-To")):
                        request_id, request_uri, capture_ids = adjacent_request
                        target_uri = record.rec_headers.get_header("WARC-Target-URI")
                        if not capture_ids and request_id and target_uri and target_uri == request_uri:
                            adjacent_requests[record_id] = request_id
                    if select:
                        if wanted is None:
                            wanted = selected_offsets(select_rows, input_file, warc_filename)
                        row = wanted.pop(record_iter.get_record_offset(), None)
                        if row is not None and _handled_lines is not None:
                            _handled_lines.add(row.line)
                        if row and row.record_id and row.record_id != record_id:
                            print(f"warning: {select} line {row.line}: the record at offset {row.offset} is "
                                  f"{record_id}, not {row.record_id}; skipped", file=sys.stderr)
                            select_skipped += 1
                            row = None
                        if row is None:
                            record_types[rec_type] -= 1
                            dropped_ids.add(record_id)
                            for request_id in (record.rec_headers.get_header("WARC-Concurrent-To"),
                                               record.rec_headers.get_header("WARC-Refers-To")):
                                if request_id:
                                    dropped_ids.add(request_id)
                                    record_types["request"] -= len(pending_requests.pop(request_id, []))
                            # Metadata that arrived before its response.
                            record_types["metadata"] -= len(groups.pop(record_id, RecordGroup()).metadata_entries)
                            continue
                    target_uri = record.rec_headers.get_header("WARC-Target-URI")
                    # ARC has no record IDs; warcio mints one per record so the grouping dict
                    # below still gets a unique key. Flagged so it never reaches a CSV.
                    is_arc = is_arc_record(record)

                    group = groups.setdefault(record_id, RecordGroup())
                    group.warc_type = rec_type
                    group.concurrent_to = record.rec_headers.get_header("WARC-Concurrent-To") or ""
                    if rec_type == "revisit":
                        # CC's revisit names its request in WARC-Refers-To and carries no
                        # WARC-Concurrent-To. A spec-conformant Refers-To names the original
                        # capture instead — an id that is never in pending_requests — so using
                        # it as a join candidate cannot mislink.
                        group.refers_to_record_id = record.rec_headers.get_header("WARC-Refers-To") or ""
                        group.refers_to_target_uri = record.rec_headers.get_header("WARC-Refers-To-Target-URI") or ""
                        group.refers_to_date = record.rec_headers.get_header("WARC-Refers-To-Date") or ""
                    group.response_mime_type = detect_mime_type(record)
                    if rec_type == "revisit":
                        # Synthetic key for the CSVs; no such file is ever written to the zip,
                        # and the name itself says why (a revisit has no body of its own).
                        payload_filename = f"{capture_number}.revisit"
                    else:
                        ext = choose_extension(group.response_mime_type, target_uri or "")
                        payload_filename = f"{capture_number}{ext}"

                    # Extract domain for sidecar format directory grouping
                    domain = urlparse(target_uri).netloc if target_uri else "unknown"
                    group.response_domain = domain or "unknown"

                    if output_format == "sidecar":
                        zip_path = f"{root_dir}/{group.response_domain}/{payload_filename}"
                    else:
                        zip_path = f"{root_dir}/{payload_filename}"
                    if not metadata_only and rec_type == "response":
                        outer_zip.writestr(zip_path, payload)

                    group.payload_filename = payload_filename
                    group.payload_size = len(payload)
                    group.response_record_id = record_id
                    group.response_record_id_synthetic = is_arc
                    group.response_target_uri = target_uri or ""
                    group.response_date = record.rec_headers.get_header("WARC-Date") or ""
                    group.response_warc_headers = archive_header_pairs(record)
                    if record.http_headers:
                        group.response_http_headers = list(record.http_headers.headers)
                        group.content_type_header = record.http_headers.get_header("Content-Type") or ""
                        group.http_status_code = str(record.http_headers.get_statuscode() or "")
                        group.http_status_line = f"{record.http_headers.protocol} {record.http_headers.statusline}"
                    group.response_offset = record_iter.get_record_offset()
                    group.response_length = record_iter.get_record_length()
                    group.response_order = order_counter
                    order_counter += 1
                    if limit is not None and record_types["response"] + record_types["revisit"] >= limit:
                        limit_reached = True

                elif rec_type == "request":
                    body = record.content_stream().read()
                    request_record_id = record.rec_headers.get_header("WARC-Record-ID")
                    capture_ids = tuple(
                        value for name, value in record.rec_headers.headers if name.lower() == "warc-concurrent-to"
                    )
                    if capture_ids:
                        explicit_request_ids.add(request_record_id)
                    if request_record_id in dropped_ids or (
                        capture_ids and all(record_id in dropped_ids for record_id in capture_ids)
                    ):  # its capture was not selected
                        record_types[rec_type] -= 1
                        continue
                    req_entry = {
                        "capture_ids": capture_ids,
                        "warc_headers": archive_header_pairs(record),
                        "http_headers": list(record.http_headers.headers) if record.http_headers else [],
                        # warcio's parser splits a request line as protocol="GET",
                        # statusline="/path HTTP/1.1" — recompose it to get "GET /path HTTP/1.1".
                        "http_request_line": f"{record.http_headers.protocol} {record.http_headers.statusline}"
                        if record.http_headers
                        else "",
                        "body": body,
                        "offset": record_iter.get_record_offset(),
                        "length": record_iter.get_record_length(),
                    }
                    pending_requests.setdefault(request_record_id, []).append(req_entry)
                    previous_request = (
                        request_record_id, record.rec_headers.get_header("WARC-Target-URI"),
                        capture_ids,
                    )

                elif rec_type == "metadata":
                    body = record.content_stream().read()
                    concurrent_to = record.rec_headers.get_header("WARC-Concurrent-To")
                    if concurrent_to in dropped_ids:  # its capture was not selected
                        record_types[rec_type] -= 1
                        continue

                    group = groups.setdefault(concurrent_to, RecordGroup())
                    body_text = body.decode("utf-8", errors="replace")
                    group.metadata_entries.append(
                        (
                            archive_header_pairs(record),
                            body_text,
                            record_iter.get_record_offset(),
                            record_iter.get_record_length(),
                        )
                    )

                else:
                    record.content_stream().read()

                pbar.update(stream.tell() - pbar.n)
            pbar.close()

            if limit is None and expected_size is not None and stream.tell() != expected_size:
                download_size_mismatch = True
                print(
                    f"Warning: read {stream.tell()} bytes; expected {expected_size} bytes",
                    file=sys.stderr,
                )

        # Archives can put WARC-Concurrent-To on either the request or the response.
        # Build the reverse lookup after reading so record order does not matter.
        requests_by_capture = {}
        for request_id, entries in list(pending_requests.items()):
            retained = []
            for req in entries:
                capture_ids = req["capture_ids"]
                if capture_ids and all(record_id in dropped_ids for record_id in capture_ids):
                    record_types["request"] -= 1
                    continue
                retained.append(req)
                for capture_id in capture_ids:
                    requests_by_capture.setdefault(capture_id, []).append(request_id)
            pending_requests[request_id] = retained

        # Explicit links take priority even when their response appears later. Remove
        # inferred requests for unselected captures only after all links are known.
        for capture_id, request_id in adjacent_requests.items():
            if capture_id in dropped_ids and request_id not in explicit_request_ids:
                record_types["request"] -= len(pending_requests.pop(request_id, []))

        linked_request_ids = set()
        for capture_id, group in groups.items():
            if not group.payload_filename:
                continue
            adjacent_request_id = adjacent_requests.get(capture_id)
            if adjacent_request_id in explicit_request_ids:
                adjacent_request_id = None
            # CC revisits can name their request through WARC-Refers-To.
            # Only IDs belonging to actual request records are candidates.
            candidates = (
                group.concurrent_to, group.refers_to_record_id, *requests_by_capture.get(capture_id, ()),
                adjacent_request_id,
            )
            for request_id in dict.fromkeys(candidates):
                if request_id not in pending_requests:
                    continue
                linked_request_ids.add(request_id)
                for req in pending_requests[request_id]:
                    group.requests.append(req["warc_headers"])
                    group.request_http_headers.append(req["http_headers"])
                    group.request_http_lines.append(req["http_request_line"])
                    group.request_bodies.append(req["body"])
                    group.request_offsets.append(req["offset"])
                    group.request_lengths.append(req["length"])

        # Two audits feed one warning, because they see different things. A group is only ever
        # created by a response/revisit or a metadata record, so orphan groups are
        # metadata-anchored captures whose anchor record is missing (truncated input) or of a
        # type that is not extracted (e.g. resource). Requests are joined by their record IDs
        # and never create a group, so a request whose capture record never appeared is
        # invisible to the first audit and only the second sees it. The two record counts are
        # exact and run in parallel with the capture count (each dropped capture loses its
        # request AND its metadata record) — they are not a partition of it, which is why the
        # message says "along with their". The capture count is the best available figure, since
        # nothing links an unclaimed request to an orphan group. Either way the whole capture is
        # dropped from every output file, not just the payload: pass 2 below iterates only
        # groups with a payload_filename.
        orphan_groups = [g for g in groups.values() if not g.payload_filename]
        dropped_metadata = sum(len(g.metadata_entries) for g in orphan_groups)
        unlinked_requests = sum(len(v) for k, v in pending_requests.items() if k not in linked_request_ids)
        if orphan_groups or unlinked_requests:
            print(
                f"Warning: skipped {max(len(orphan_groups), unlinked_requests)} capture(s) that have no "
                f"response record, along with their {unlinked_requests} request and "
                f"{dropped_metadata} metadata records",
                file=sys.stderr,
            )

        # A WARC without a warcinfo record, or without WARC-Filename on it, still needs a name
        # in the manifest: fall back to what the input was called.
        warc_filename = warc_filename or basename

        # Pass 2: Build metadata from buffered headers (payloads already in zip)
        sorted_groups = sorted(
            (g for g in groups.values() if g.payload_filename),
            key=lambda g: g.response_order,
        )

        response_warc_rows = []
        response_warc_multi = []
        response_http_rows = []
        response_http_multi = []
        request_warc_rows = []
        request_warc_multi = []
        request_http_rows = []
        request_http_multi = []
        metadata_rows = []
        metadata_multi = []
        jsonl_entries = []

        for group in sorted_groups:
            if output_format == "sidecar":
                write_sidecar_files(outer_zip, root_dir, group)

            result = build_group_metadata(group, warc_filename, input_file)

            response_warc_rows.extend(result["response_warc_rows"])
            response_warc_multi.append(result["response_warc_multi"])
            response_http_rows.extend(result["response_http_rows"])
            response_http_multi.append(result["response_http_multi"])
            request_warc_rows.extend(result["request_warc_rows"])
            request_warc_multi.extend(result["request_warc_multi"])
            request_http_rows.extend(result["request_http_rows"])
            request_http_multi.extend(result["request_http_multi"])
            metadata_rows.extend(result["metadata_rows"])
            metadata_multi.extend(result["metadata_multi"])
            jsonl_entries.append(result["jsonl_entry"])

        # Write the warcinfo record(s): raw wire bytes plus greppable CSVs
        # Built unconditionally: warcinfo.csv records the source URI even for a WARC that
        # carries no warcinfo record, so the provenance is never lost.
        warcinfo_rows, warcinfo_multi = build_warcinfo_rows(warcinfos, input_file)
        if warcinfos:
            write_warcinfo_files(outer_zip, root_dir, warcinfos)

        # Write manifest.jsonl and its wide CSV mirror, both from the same entries
        jsonl_content = "\n".join(json.dumps(entry) for entry in jsonl_entries)
        outer_zip.writestr(f"{root_dir}/manifest.jsonl", jsonl_content)
        manifest_content, skipped = write_manifest_csv(jsonl_entries)
        outer_zip.writestr(f"{root_dir}/manifest.csv", manifest_content)

        # Write denormalized CSVs
        for name, rows in (
            ("response_warc_headers", response_warc_rows),
            ("response_http_headers", response_http_rows),
            ("request_warc_headers", request_warc_rows),
            ("request_http_headers", request_http_rows),
            ("metadata", metadata_rows),
            ("warcinfo", warcinfo_rows),
        ):
            content, n = write_denormalized_csv(rows, label=f"{name}.csv")
            outer_zip.writestr(f"{root_dir}/{name}.csv", content)
            skipped += n

        # Write multiline CSVs
        for name, rows in (
            ("response_warc_headers_multi", response_warc_multi),
            ("response_http_headers_multi", response_http_multi),
            ("request_warc_headers_multi", request_warc_multi),
            ("request_http_headers_multi", request_http_multi),
            ("metadata_multi", metadata_multi),
            ("warcinfo_multi", warcinfo_multi),
        ):
            content, n = write_multiline_csv(rows, label=f"{name}.csv")
            outer_zip.writestr(f"{root_dir}/{name}.csv", content)
            skipped += n

    revisit_part = f", {record_types['revisit']} revisits" if record_types["revisit"] else ""
    print(
        f"Created {output_path}: {record_types['response']} responses{revisit_part}, "
        f"{record_types['request']} requests, {record_types['metadata']} metadata records"
        + (" (metadata only, no payloads written)" if metadata_only else "")
    )
    print(format_record_type_summary(record_types))
    if skipped:
        print(f"warning: {skipped} CSV row(s) could not be written (see warnings above)", file=sys.stderr)

    select_failures = 0
    if select:
        captures = record_types["response"] + record_types["revisit"]
        print(f"Selected {captures} of {len(select_rows) + select_skipped} row(s) from {select}")
        if wanted is None and _allow_empty_select:
            wanted = selected_offsets(select_rows, input_file, warc_filename)
        if limit_reached and _handled_lines is not None:
            # Like standalone WARC, do not report rows beyond an actual limit stop.
            _handled_lines.update(row.line for row in wanted.values())
        unmatched = len(select_rows) if wanted is None else len(wanted)
        if unmatched and not limit_reached and _handled_lines is None:
            print(f"warning: {unmatched} row(s) of {select} match no capture in {input_file}", file=sys.stderr)
            select_skipped += unmatched
        if select_skipped:
            print(f"warning: {select_skipped} row(s) could not be selected (see warnings above)", file=sys.stderr)
        elif not captures and not _allow_empty_select:
            print(f"warning: {select} selected nothing from {input_file}", file=sys.stderr)
        select_failures = select_skipped or int(not captures and not _allow_empty_select)

    return skipped + int(download_size_mismatch) + select_failures


# ---------------------------------------------------------------------------
# --select: convert only the captures a (filtered) manifest.csv names
# ---------------------------------------------------------------------------


@dataclass
class SelectRow:
    offset: int  # the response/revisit record's warc_record_offset: the key a capture is selected by
    record_id: str  # blank for ARC rows (the id was minted, so the manifest leaves it out)
    source_uri: str
    warc_filename: str
    line: int  # CSV line number, for warnings


def read_select_rows(csv_path):
    """Parse a manifest.csv (filtered or not) into SelectRows.

    A CSV without a warc_record_offset column is a usage error (exit 2). A row with a blank or
    non-numeric offset (main() writes "" when the offset was unknown) is warned about and
    counted, never fatal. Returns (rows, skipped).
    """
    if csv_path == "-":
        return _read_select_rows(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", newline=""), "stdin")
    with open(csv_path, newline="", encoding="utf-8") as fh:
        return _read_select_rows(fh, csv_path)


def _read_select_rows(fh, label):
    reader = csv.DictReader(fh)
    if "warc_record_offset" not in (reader.fieldnames or []):
        print(f"error: {label}: not a manifest.csv, missing column: warc_record_offset", file=sys.stderr)
        raise SystemExit(2)

    rows, skipped = [], 0
    for row in reader:
        try:
            offset = int(row.get("warc_record_offset") or "")
        except ValueError:
            offset = -1
        if offset < 0:
            print(f"warning: {label} line {reader.line_num}: no usable warc_record_offset, skipped", file=sys.stderr)
            skipped += 1
            continue
        rows.append(
            SelectRow(
                offset=offset,
                record_id=(row.get("warc_record_id") or "").strip(),
                source_uri=(row.get("source_uri") or "").strip(),
                warc_filename=(row.get("warc_filename") or "").strip(),
                line=reader.line_num,
            )
        )
    return rows, skipped


def row_names_input(row, input_file, input_warc_filename):
    """True when `row` describes a record of `input_file`, so its offset can be looked up in it.

    The workflow is one WARC end to end: convert it with --metadata-only, edit manifest.csv,
    select from the same WARC. The same file may be spelled differently the second time (the
    manifest came from s3://commoncrawl/..., the file is now local), so full URIs cannot be
    compared. `input_warc_filename` is the WARC-Filename of the input's own warcinfo record, or
    "" when it has none. A row this rejects is reported once, by name.

    A row matches when either name it carries (its source_uri's basename, its warc_filename)
    is either name the input goes by (its own basename, its warcinfo's WARC-Filename). Both
    sides are needed: a derived WARC keeps the original's warcinfo, and a renamed copy keeps
    only the warcinfo. A row naming no file at all (a CSV cut down to the offset column) has
    nothing to compare and is accepted; the offset lookup and the record id check still guard it.
    """
    claimed = {input_basename(row.source_uri), row.warc_filename} - {""}
    if not claimed:
        return True
    return bool(claimed & ({input_basename(input_file), input_warc_filename} - {""}))


def selected_offsets(rows, input_file, input_warc_filename):
    """{offset: row} for the rows that name this input; one note for the rows that do not.

    Offsets are the key because they are the one identifier every manifest row has — ARC rows
    leave warc_record_id blank, since warcio mints a different one on every run.
    """
    wanted, foreign = {}, Counter()
    for row in rows:
        if row_names_input(row, input_file, input_warc_filename):
            wanted.setdefault(row.offset, row)
        else:
            foreign[row.warc_filename or input_basename(row.source_uri) or "?"] += 1
    report_foreign_rows(foreign)
    return wanted


def report_foreign_rows(foreign, kind="WARC"):
    """Use the same selection note for standalone WARCs and WACZ packages."""
    if foreign:
        names = ", ".join(f"{name}: {n}" for name, n in foreign.most_common())
        print(f"note: {sum(foreign.values())} row(s) name another {kind} and were not selected ({names})",
              file=sys.stderr)


def is_windows_arm64():
    """Mirrors the environment marker on botocore[crt] in pyproject.toml."""
    return sys.platform == "win32" and platform.machine() == "ARM64"


# Profile keys whose credential providers botocore consults before the `aws login` one: a
# profile carrying any of them never reaches the login provider, so it does not need awscrt.
CREDENTIAL_KEYS_BEFORE_LOGIN = frozenset({"aws_access_key_id", "web_identity_token_file", "sso_session", "sso_start_url"})


def login_profile_without_crt(input_file, profile):
    """The `aws login` profile an s3:// run would use while awscrt is unavailable, else None.

    Lets cli() stop with an explicit error before any output is written, instead of botocore
    failing on the first S3 read. It follows botocore's credential chain only as far as needed to
    avoid false alarms: environment keys win when no --profile is given, and web identity, SSO or
    static keys in the profile are tried before the login provider. Anything this misses still
    reaches the MissingDependencyException handler in cli().
    """
    if urlparse(input_file).scheme != "s3":
        return None
    try:
        import botocore.session
        from botocore.compat import EC  # exactly what the login provider checks for awscrt
        from botocore.exceptions import BotoCoreError
    except ImportError:
        return None
    if EC is not None:
        return None
    if profile is None and (
        (os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"))
        or os.environ.get("AWS_WEB_IDENTITY_TOKEN_FILE")
    ):
        return None

    session = botocore.session.Session(profile=profile)
    try:
        config = session.get_scoped_config()
    except BotoCoreError:  # unknown profile or unreadable config: the real run reports it
        return None
    if "login_session" not in config or CREDENTIAL_KEYS_BEFORE_LOGIN & config.keys():
        return None
    return profile or session.get_config_variable("profile") or "default"


def format_login_provider_error(input_file, profile, error=None):
    """Explain that awscrt is missing: botocore's MissingDependencyException, or the pre-flight check.

    `aws login` is a standard AWS credential provider, but Boto3/botocore is the one SDK that
    requires CRT for it (it signs the token refresh with an elliptic-curve key from awscrt).
    warc2zip depends on botocore[crt] except on Windows ARM64, so elsewhere reaching this means
    the environment is incomplete -- typically an install into the wrong virtualenv, or one
    predating that dependency.

    `error` is None when login_profile_without_crt() caught the problem before the run started.
    botocore raises MissingDependencyException from several places besides the login provider
    (checksums, sigv4a, endpoint rules), so only claim the login provider when the underlying
    message actually says so. Every case still points at the same fix: install botocore[crt].
    """
    is_login_failure = error is None or "login" in str(error).lower()
    profile_name = profile or os.environ.get("AWS_PROFILE") or "default"

    if is_login_failure:
        opening = (
            f"Error: AWS profile '{profile_name}' uses the `aws login` credential provider, "
            "which requires awscrt."
        )
    else:
        opening = "Error: this AWS operation requires awscrt."

    if is_windows_arm64():
        # pyproject.toml skips botocore[crt] here: awscrt publishes no win_arm64 wheel
        lines = [
            opening,
            "",
            "warc2zip does not install awscrt on Windows ARM64, where it has no prebuilt wheel.",
            "Building it needs a C toolchain and CMake: `pip install \"botocore[crt]\"`.",
        ]
    else:
        lines = [
            opening,
            "",
            "warc2zip depends on botocore[crt], so awscrt should already be present. This environment",
            "is missing it. Check that warc2zip is installed into the virtualenv you are running,",
            "then reinstall it (or `pip install \"botocore[crt]\"` directly).",
        ]

    # Switching credential sources only helps when it was the login provider that needed CRT
    if is_login_failure:
        lines += [
            "",
            "Alternatively, use a credential source that does not need CRT:",
            "",
            "  * a profile with SSO or access key / secret:  warc2zip <input> --profile <name>",
            "  * environment credentials:                    export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...",
        ]

        # data.commoncrawl.org mirrors s3://commoncrawl over HTTPS, with no credentials at all
        parsed = urlparse(input_file)
        if parsed.scheme == "s3" and parsed.netloc == "commoncrawl":
            lines.append(f"  * fetch over HTTPS instead:                   https://data.commoncrawl.org{parsed.path}")

    if error is not None:
        lines += ["", f"Underlying error: {error}"]
    return "\n".join(lines)


def cli():
    parser = argparse.ArgumentParser(description="Convert WARC, ARC, and WACZ files into ZIP archives.")
    parser.add_argument(
        "input_file",
        help="Path or URI of a WARC (.warc or .warc.gz), ARC (.arc or .arc.gz), or WACZ (.wacz) file. "
        "Use '-' for stdin",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output zip path (default: {basename}_{hex}.zip in the current directory, with the same hex as the "
        "root directory inside and _partial appended when --limit is set). WACZ with multiple WARCs adds "
        "_000, _001, etc. before the extension. Supporting WACZ files go into an additional _wacz ZIP.",
    )

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                        help=f"Print a summary without writing output. Scans at most {DRY_RUN_MAX} capture records "
                        "per WARC or ARC.")
    mode.add_argument(
        "--metadata-only",
        action="store_true",
        help="Write every CSV, manifest and sidecar but no payload files. The WARC is still "
        "streamed in full unless you set --limit. Supporting WACZ files are kept in full.",
    )
    parser.add_argument(
        "--select",
        metavar="CSV",
        default=None,
        help="Convert only the captures listed in this manifest.csv (from an earlier run on the same archive, "
        "filtered however you like), each with its request and metadata records. Use '-' for stdin. "
        "Each WARC is still read in full. For multiple WARCs in a WACZ, keep source_uri in the CSV.",
    )
    parser.add_argument(
        "--limit",
        help="Limit to N capture records per WARC or ARC, with their associated request/metadata records",
        type=int,
        default=None,
    )
    parser.add_argument(
        "--format",
        choices=["flat", "sidecar"],
        default=None,
        help="Output format: 'flat' (counter-named files + global CSVs) or 'sidecar' (domain dirs + per-file "
        "metadata). Default: flat",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="AWS profile to use for S3 access (only valid for s3:// inputs)",
    )
    args = parser.parse_args()

    if args.profile and urlparse(args.input_file).scheme != "s3":
        parser.error("--profile is only valid for s3:// inputs")

    # Flags that would be silently ignored are refused instead.
    if args.select:
        if args.dry_run:
            parser.error("--dry-run does not apply to --select")
        if args.select == "-" and args.input_file == "-":
            parser.error("the input archive and the --select CSV cannot both be stdin")

    # An `aws login` profile without awscrt (always the case on Windows ARM64) fails here, before
    # main() creates any output, rather than on the first S3 read.
    login_profile = login_profile_without_crt(args.input_file, args.profile)
    if login_profile:
        print(format_login_provider_error(args.input_file, login_profile), file=sys.stderr)
        return 1

    # Default output naming lives in main() (see default_output_path).
    try:
        skipped = main(
            args.input_file,
            args.output,
            dry_run=args.dry_run,
            limit=args.limit,
            output_format=args.format or "flat",
            metadata_only=args.metadata_only,
            select=args.select,
            profile=args.profile,
        )
    except PermissionError as exc:
        # archive.org's 401/403 (see InternetArchiveFileSystem); other inputs keep the traceback.
        if urlparse(args.input_file).scheme != "ia":
            raise
        print(format_ia_permission_error(args.input_file), file=sys.stderr)
        print(f"Underlying error: {exc!r}", file=sys.stderr)
        return 1
    except MissingDependencyException as e:
        print(format_login_provider_error(args.input_file, args.profile, e), file=sys.stderr)
        sys.exit(1)
    except LoginTokenLoadError as e:
        # Expired or absent `aws login` session; botocore's message already says to reauthenticate
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    return 1 if skipped else 0


if __name__ == "__main__":
    sys.exit(cli())
