"""Look up technical data only on registered manufacturer sites.

The product supplies search terms, never a trusted host. Sitemap matching finds
candidate pages; only the product parser can accept a page and return facts.
"""
import asyncio
from collections import OrderedDict
import html
import json
import logging
import os
import re
import time
import unicodedata
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from official_parser import parse_official_page
from samsung_specs import lookup_samsung

# The value is an official web host with an optional country-specific sitemap.
# Additional brands can be registered by the deployer without trusting CSV URLs.
_SITES = {
    "samsung": "www.samsung.com/it/im-sitemap.xml", "brondi": "www.brondi.it",
    "lavazza": "www.lavazza.it", "logitech": "www.logitech.com/it-it/sitemap.xml",
    "ariete": "www.ariete.net", "tplink": "www.tp-link.com/it/sitemap.xml",
    "rowenta": "www.rowenta.it/sitemapcontent/Product-it-EUR.xml",
    "moulinex": "www.moulinex.it/sitemapcontent/Product-it-EUR.xml",
    "tefal": "www.tefal.it", "krups": "www.krups.it", "delonghi": "www.delonghi.com",
    "sandisk": "www.sandisk.com", "westerndigital": "www.westerndigital.com",
    "wd": "www.westerndigital.com", "seagate": "www.seagate.com", "kingston": "www.kingston.com",
    "verbatim": "www.verbatim-europe.com", "lexar": "www.lexar.com", "adata": "www.adata.com",
    "apple": "www.apple.com/it/sitemap.xml", "honor": "www.honor.com", "xiaomi": "www.mi.com",
    "redmi": "www.mi.com", "motorola": "www.motorola.it", "oppo": "www.oppo.com",
    "vivo": "www.vivo.com", "huawei": "consumer.huawei.com", "google": "store.google.com",
    "blackview": "www.blackview.hk", "nokia": "www.hmd.com", "hmd": "www.hmd.com",
    "lg": "www.lg.com", "sony": "www.sony.it", "panasonic": "www.panasonic.com",
    "philips": "www.philips.it", "jbl": "www.jbl.com", "bose": "www.bose.it",
    "epson": "www.epson.it", "canon": "www.canon.it", "brother": "www.brother.it",
    "hp": "www.hp.com", "acer": "www.acer.com", "asus": "www.asus.com",
    "lenovo": "www.lenovo.com", "msi": "www.msi.com", "dell": "www.dell.com",
    "dlink": "www.dlink.com", "netgear": "www.netgear.com", "trust": "www.trust.com",
    "tcl": "www.tcl.com", "hisense": "www.hisense.it", "beko": "www.beko.com",
    "bosch": "www.bosch-home.com", "electrolux": "www.electrolux.it",
    "braun": "www.braun.it", "remington": "it.remington-europe.com",
    "gaggia": "www.gaggia.com", "nespresso": "www.nespresso.com",
    "whirlpool": "www.whirlpool.it", "candy": "www.candy-home.com",
    "smeg": "www.smeg.com", "varta": "www.varta-ag.com", "duracell": "www.duracell.it",
    "energizer": "www.energizer.com", "melchioni": "www.melchioni.it",
    "techmade": "www.techmade.eu", "baseus": "www.baseus.com", "anker": "www.anker.com",
    "belkin": "www.belkin.com", "cellularline": "www.cellularline.com",
    "garmin": "www.garmin.com", "hama": "www.hama.com", "tenda": "www.tendacn.com",
}
_LOG = logging.getLogger(__name__)
_AGENT = "AdtechCatalog"
_CACHE = OrderedDict()
_PENDING = {}
_MAX_HTML = 8 * 1024 * 1024
_LIMITS = {}


def _slug(value):
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]", "", ascii_value.lower())


def _sites():
    result = dict(_SITES)
    try:
        extra = json.loads(os.getenv("MANUFACTURER_SITES", "{}"))
        if isinstance(extra, dict):
            for brand, site in extra.items():
                if isinstance(site, str) and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[a-zA-Z0-9/_.-]+)?", site):
                    result[_slug(brand)] = site
    except ValueError:
        _LOG.warning("Invalid MANUFACTURER_SITES configuration")
    return result


SITES = _sites()


def _allowed(url, hosts):
    try:
        parsed = urlsplit(url)
        return bool(len(url) < 1500 and parsed.scheme == "https" and parsed.netloc in hosts
                    and not parsed.fragment and not re.search(r"[\s\\\x00-\x1f]", url))
    except ValueError:
        return False


async def _cached(key, seconds, factory):
    """Deduplicate simultaneous previews. Keep only facts and parsed indexes across requests."""
    now = time.monotonic()
    if key in _CACHE and _CACHE[key][0] > now:
        _CACHE.move_to_end(key)
        return _CACHE[key][1]
    pending_key = (asyncio.get_running_loop(), key)
    if pending_key in _PENDING:
        shared = _PENDING[pending_key]
        try:
            return await asyncio.shield(shared)
        except asyncio.CancelledError:
            if shared.cancelled() and not asyncio.current_task().cancelling():
                # Another item timed out while loading a shared index. Keep
                # the rest of this batch and allow its CSV-only drafts.
                raise asyncio.TimeoutError from None
            raise
    job = _PENDING[pending_key] = asyncio.create_task(factory())
    try:
        value = await job
        if value:
            _CACHE[key] = (time.monotonic() + seconds, value)
            if key[0] in {"index", "phone_index"}:
                indices = [k for k in _CACHE if k[0] in {"index", "phone_index"}]
                if len(indices) > 12:
                    del _CACHE[indices[0]]
            while len(_CACHE) > 400:
                _CACHE.popitem(last=False)
        return value
    finally:
        _PENDING.pop(pending_key, None)


class SiteReader:
    def __init__(self, client, hosts):
        self.client, self.hosts, self.failed = client, hosts, False
        self.last_url = {}

    async def fetch(self, url, robots=False):
        start = url
        for _ in range(3):
            if not _allowed(url, self.hosts):
                return ""
            host = urlsplit(url).netloc
            if not robots:
                async def rules():
                    lines = await self.fetch(f"https://{host}/robots.txt", robots=True)
                    robot = RobotFileParser()
                    robot.parse(lines.splitlines())
                    return robot
                robot = await _cached(("rules", host), 3600, rules)
                if not robot.can_fetch(_AGENT, url):
                    self.failed = True
                    return ""
            gate = _LIMITS.setdefault(host, asyncio.Semaphore(2))
            async with gate, self.client.stream("GET", url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                if robots and response.status_code in (404, 410):
                    return ""
                if response.status_code != 200:
                    self.failed = True
                    if robots:
                        return "User-agent: *\nDisallow: /"
                    return ""
                if not any(t in response.headers.get("content-type", "").lower() for t in
                           ("text/", "xml", "html", "json", "octet-stream")):
                    return ""
                data = bytearray()
                limit = 512000 if robots else _MAX_HTML
                async for part in response.aiter_bytes(chunk_size=65536):
                    data.extend(part)
                    if len(data) > limit:
                        self.failed = True
                        return ""
                self.last_url[start] = url
                return data.decode("utf-8", errors="replace")
        return ""

    async def get_text(self, url):
        if url.startswith("https://www.samsung.com/it/") and url.endswith("-sitemap.xml"):
            return await _cached(("phone_index", url), 21600, lambda: self.fetch(url))
        return await self.fetch(url)


def _urls(xml, hosts):
    locations = re.findall(r"<loc\b[^>]*>\s*([^<]+?)\s*</loc>", xml, re.I)
    return [u for raw in locations[:50000] if _allowed(u := html.unescape(raw), hosts) and "?" not in u]


async def _index(url, reader):
    async def read():
        xml = await reader.fetch(url)
        links = _urls(xml, reader.hosts)
        if not re.search(r"<sitemapindex\b", xml, re.I):
            return links
        candidates = [s for s in links if re.search(r"product|prodott|[/_-]it[./_-]", s, re.I)]
        candidates.sort(key=lambda s: ("product" not in s.lower(), "it" not in s.lower()))
        for child in candidates[:2]:
            if child != url:
                pages = _urls(await reader.fetch(child), reader.hosts)
                if pages:
                    return pages
        return []
    return await _cached(("index", url), 21600, read)


def _candidates(product, urls):
    # A hit here is just a candidate URL. It never authenticates the model.
    brand = _slug(product.get("brand", ""))
    mpn = _slug(product.get("mpn", ""))
    ean = product.get("ean", "")
    words = set(re.findall(r"[a-z0-9]+", product["title"].lower())) - {
        brand, "nero", "bianco", "black", "white", "grey", "gray", "italia", "europa",
        "smartphone", "cellulare", "caffe", "macchina", "memory", "card", "telefono",
        "wireless", "mouse", "ottico", "della", "alla", "con", "per", "usb", "duos",
    }
    words = {w for w in words if len(w) >= 3}
    ranked = []
    for url in urls:
        path = unquote(urlsplit(url).path).lower().rstrip("/")
        leaf = re.sub(r"\.(?:html?|aspx?)$", "", path.split("/")[-1])
        segment = _slug(leaf)
        hits = words.intersection(re.findall(r"[a-z0-9]+", leaf))
        score = sum(6 if any(c.isdigit() for c in w) else 2 for w in hits)
        if ean and ean in segment:
            score += 100
        if len(mpn) >= 4 and mpn in segment:
            score += 30
        if score and not re.search(r"/(?:blog|news|ricambi|cart|checkout|login|account|terms|privacy)/", path):
            ranked.append((-score, len(path), url))
    return [url for _, _, url in sorted(ranked)[:2]]


async def _find(product, brand, site, reader):
    async def try_page(url):
        page = await reader.fetch(url)
        if page:
            facts = parse_official_page(page, product)
            if facts:
                return {"status": "found", "url": reader.last_url.get(url, url), "facts": facts}

    direct = product.get("manufacturer_url", "")
    if direct and "?" not in direct and _allowed(direct, reader.hosts):
        found = await try_page(direct)
        if found:
            return found
    if brand == "samsung":
        url, facts = await lookup_samsung(product, reader.get_text)
        if facts and _allowed(url, reader.hosts) and urlsplit(url).hostname == "www.samsung.com":
            return {"status": "found", "url": url, "facts": facts}
    else:
        # Some official sitemaps omit the model code. Use the site's own
        # public product search, with a part number only, when available.
        part = product.get("mpn", "") or product.get("ean", "")
        if brand == "ariete" and re.fullmatch(r"[a-zA-Z0-9-]{3,30}", part) and re.search(r"\d", part):
            page = await reader.fetch("https://www.ariete.net/search?q=" + quote(part))
            paths = set(re.findall(r'href="(/product/[a-zA-Z0-9_-]+)"', page))
            if len(paths) == 1:
                found = await try_page("https://www.ariete.net" + paths.pop())
                if found:
                    return found
        sitemap = "https://" + site + ("" if "/" in site else "/sitemap.xml")
        for url in _candidates(product, await _index(sitemap, reader)):
            if url != direct:
                found = await try_page(url)
                if found:
                    return found
    return None


async def lookup_official(product):
    """No seller, price, stock or CSV data is transmitted to the manufacturer."""
    maker = product.get("brand") or next(iter((product.get("aspects") or {}).get("Marca", [])), "")
    brand = _slug(maker)
    if maker and not product.get("brand"):
        product = {**product, "brand": maker}
    if not brand or brand not in SITES:
        return {"status": "unknown_brand", "url": ""}
    if not (product.get("mpn") or product.get("ean") or len(product.get("title", "").split()) >= 3):
        return {"status": "missing_id", "url": ""}
    site = SITES[brand]
    host = site.split("/")[0]
    hosts = {host}
    if host.startswith("www."):
        hosts.add(host[4:])
    key = ("verified", site, brand, product.get("mpn"), product.get("ean"), product.get("title"),
           product.get("manufacturer_url"), product.get("source_id"), product.get("sku"), product.get("csv_digest"))
    try:
        async with httpx.AsyncClient(headers={"User-Agent": _AGENT + "/1.0", "Accept-Language": "it-IT,it;q=0.9"},
                                     timeout=httpx.Timeout(4, connect=2.5), follow_redirects=False) as client:
            reader = SiteReader(client, hosts)
            found = await asyncio.wait_for(_cached(key, 21600, lambda: _find(product, brand, site, reader)), timeout=9)
            if found:
                return found
            return {"status": "unavailable" if reader.failed else "no_match", "url": ""}
    except (httpx.HTTPError, asyncio.TimeoutError):
        return {"status": "unavailable", "url": ""}
    except Exception:
        # A vendor page format change must not prevent a CSV-only draft.
        _LOG.warning("Could not read specifications from %s", host)
        return {"status": "unavailable", "url": ""}
