"""Finding a place from what is typed under Google location. Only Google's own addresses are ever contacted,
and only the location typed is sent."""

from __future__ import annotations

import http.client
import re
import socket
import urllib.error
import urllib.request
from typing import NamedTuple
from urllib.parse import parse_qs, quote, unquote_plus, urljoin, urlsplit

from .fields import coords_from_maps

SHORT_HOSTS = ("maps.app.goo.gl", "goo.gl", "g.co")
TIMEOUT = 5
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


class Place(NamedTuple):
    query: str                                  # what Google Maps is asked to show
    coords: tuple[float, float] | None          # None when it is known only by name


class Offline(Exception):
    """Google can't be reached."""


class NotFound(Exception):
    """The link doesn't lead to a place on Google Maps."""


def link_in(text: str) -> str:
    """The web link in the text: phones share a name and then the link."""
    m = re.search(r"https?://\S+", text or "")
    if m:
        return m[0]
    m = re.search(r"(?:^|\s)((?:maps\.app\.goo\.gl|goo\.gl/maps)/\S+)", text or "")
    return "https://" + m[1] if m else ""


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def is_google(url: str) -> bool:
    host = _host(url)
    return urlsplit(url).scheme == "https" and (
        host in SHORT_HOSTS or re.fullmatch(r"(?:[a-z0-9-]+\.)*google\.(?:com|co\.[a-z]{2}|[a-z]{2})", host) is not None)


def is_short(text: str) -> bool:
    return _host(link_in(text)) in SHORT_HOSTS


def _read(url: str) -> Place | None:
    """The place a full Google Maps link names, from the link alone."""
    coords = coords_from_maps(url)
    if coords:
        return Place(f"{coords[0]},{coords[1]}", coords)
    parts = urlsplit(url)
    asked = parse_qs(parts.query)
    for key in ("q", "query", "destination"):
        if asked.get(key, [""])[0].strip():
            return Place(asked[key][0].strip(), coords_from_maps(asked[key][0]))
    m = re.search(r"/maps/(?:place|search)/([^/@?]+)", parts.path)
    return Place(unquote_plus(m[1]), None) if m else None


def _connect(address, timeout=TIMEOUT, source_address=None):
    """Connect by IPv4 first: on some connections IPv6 is offered but never answers, and each try costs seconds."""
    error: OSError = OSError("no address")
    found = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    for family, kind, proto, _, where in sorted(found, key=lambda a: a[0] != socket.AF_INET)[:3]:
        s = socket.socket(family, kind, proto)
        s.settimeout(timeout)
        try:
            s.connect(where)
            return s
        except OSError as e:
            s.close()
            error = e
    raise error


class _Connection(http.client.HTTPSConnection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._create_connection = _connect


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Connection, req, context=self._context)


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None                             # each step is looked at before it is taken


def _ask(url: str) -> str:
    """The address this one leads on to, or "" when it is the last."""
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.build_opener(_Stay, _Https).open(req, timeout=TIMEOUT):
            return ""
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return urljoin(url, e.headers.get("Location", ""))
        raise NotFound from e
    except (OSError, ValueError) as e:
        raise Offline from e


def follow(url: str) -> Place:
    """Where a short link leads, stopping as soon as an address names the place."""
    for _ in range(6):
        if not is_google(url):
            raise NotFound
        if _host(url).startswith("consent."):
            url = parse_qs(urlsplit(url).query).get("continue", [""])[0]
            continue
        place = _read(url) if _host(url) not in SHORT_HOSTS else None
        if place:
            return place
        url = _ask(url)
        if not url:
            break
    raise NotFound


def find(text: str, coords: tuple[float, float] | None) -> Place:
    """The place to show. Coordinates win; otherwise a link is read, and anything else is looked up by name.
    Only a short link has to be asked about; the rest is known at once."""
    if coords:
        return Place(f"{coords[0]},{coords[1]}", coords)
    if is_short(text):
        return follow(link_in(text))
    if link_in(text):
        url = link_in(text)
        place = _read(url) if is_google(url) else None
        if place is None:
            raise NotFound
        return place
    return Place(text.strip(), None)


def check_online():
    """Raises Offline when Google can't be reached."""
    _ask("https://www.google.com/generate_204")


def page(place: Place) -> str:
    """A page holding Google's small map: satellite with street names, and a pin."""
    src = f"https://www.google.com/maps?q={quote(place.query, safe='')}&z=17&t=h&hl=en&output=embed"
    return ("<!doctype html><meta charset='utf-8'><style>html,body,iframe{margin:0;border:0;width:100%;height:100%;"
            f"overflow:hidden;display:block}}</style><iframe title='Google Maps' src='{src}'></iframe>")
