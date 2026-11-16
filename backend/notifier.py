"""Out-of-stock email alerts via Emergent managed email (Resend proxy)."""
import ipaddress
import logging
import os
import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

EMAIL_BASE_URL = "https://integrations.emergentagent.com"
_SHORTENERS = ("bit.ly", "tinyurl.com", "t.co", "is.gd", "cutt.ly", "goo.gl", "rebrand.ly")
_CRED_ASK = ("reply with your password", "reply with the code", "send your password", "cvv",
             "send us your password", "enter your password below", "confirm your card number",
             "your full card number", "seed phrase", "recovery phrase", "verify your card",
             "social security number", "confirm your bank details")
_HOSTISH = re.compile(r"\b(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})", re.I)


class EmailError(Exception):
    pass


def _host_ok(host: str) -> bool:
    if not host or "xn--" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return not any(host == s or host.endswith("." + s) for s in _SHORTENERS)


def _same_site(shown: str, real: str) -> bool:
    return shown == real or real.endswith("." + shown) or shown.endswith("." + real)


class _EmailScan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.urls, self.anchors = set(), [], []
        self._href, self._text = None, []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag.lower())
        self.urls += [v for k, v in attrs if k.lower() in ("href", "src") and v]
        if tag.lower() == "a":
            self._href = dict((k.lower(), v) for k, v in attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            self.anchors.append((self._href, "".join(self._text)))
            self._href, self._text = None, []


def _assert_safe_email(subject: str, html: str) -> None:
    scan = _EmailScan()
    scan.feed(html)
    if scan.tags & {"form", "input", "textarea", "select"}:
        raise ValueError("No forms or input fields in email (G2)")
    body = f"{subject}\n{html}".lower()
    for p in _CRED_ASK:
        if p in body:
            raise ValueError(f"Email asks the recipient for credentials: {p!r} (G2)")
    for url in scan.urls:
        low = url.strip().lower()
        if low.startswith(("mailto:", "tel:", "cid:", "#")):
            continue
        if not low.startswith("https://"):
            raise ValueError(f"Email links/assets must be absolute https: {url!r} (G3)")
        host = urlparse(low).hostname or ""
        if not _host_ok(host) or urlparse(low).username is not None:
            raise ValueError(f"Shortened, numeric-host or credential-bearing URL: {url!r} (G3)")
    for href, text in scan.anchors:
        real = urlparse(href.strip().lower()).hostname or ""
        if not real:
            continue
        for m in _HOSTISH.finditer(text):
            if not _same_site(m.group(1).lower(), real):
                raise ValueError(f"Anchor text {m.group(1)!r} != real link host {real!r} (G3)")


async def send_email(*, to: str, subject: str, html: str) -> str:
    _assert_safe_email(subject, html)
    payload = {"to": [to], "subject": subject, "html": html, "from_name": os.environ["EMAIL_FROM_NAME"]}
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{EMAIL_BASE_URL}/api/v1/email/send",
            headers={"X-Email-Key": os.environ["EMERGENT_EMAIL_KEY"]},
            json=payload,
        )
    if resp.status_code >= 400:
        try:
            body = resp.json()
        except ValueError:
            body = {}
        code = body.get("code", "")
        if code in ("insufficient_credits", "integration_disabled", "daily_limit_reached"):
            logger.warning("Email paused: %s (%s): %s", code, resp.status_code, body.get("message", ""))
            raise EmailError(f"Invio email sospeso ({code}): {body.get('message', '')}")
        logger.error("Email send failed: %s %s", resp.status_code, resp.text[:300])
        raise EmailError(f"Invio email fallito ({resp.status_code})")
    return resp.json().get("id", "")


def _layout(title: str, inner: str, app_url: str) -> str:
    brand = escape(os.environ["EMAIL_FROM_NAME"])
    link = (f'<p style="margin:24px 0 0"><a href="{escape(app_url)}/listings" '
            f'style="background:#0053A0;color:#ffffff;padding:10px 18px;border-radius:6px;text-decoration:none;'
            f'font-weight:bold">Apri le inserzioni</a></p>') if app_url.startswith("https://") else ""
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#F9FAFB">'
        '<tr><td style="padding:24px;font-family:Arial,sans-serif;color:#111827">'
        '<table role="presentation" width="100%" style="max-width:600px;background:#ffffff;border:1px solid #E5E7EB;'
        'border-radius:8px"><tr><td style="padding:24px">'
        f'<h2 style="margin:0 0 12px;font-size:20px">{escape(title)}</h2>{inner}{link}'
        f'<p style="font-size:12px;color:#6B7280;margin-top:24px">Inviato da {brand}. '
        'Non ti chiederemo mai password o dati di pagamento via email.</p>'
        '</td></tr></table></td></tr></table>'
    )


async def send_out_of_stock_alert(to: str, items: list[dict], app_url: str) -> str:
    rows = "".join(
        f'<tr><td style="padding:8px;border-bottom:1px solid #F3F4F6;font-family:monospace;font-size:12px">{escape(i["sku"])}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #F3F4F6">{escape(i["title"])}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #F3F4F6;color:#6B7280">{escape(i["source"])}</td></tr>'
        for i in items[:100]
    )
    more = f'<p style="color:#6B7280">…e altri {len(items) - 100} prodotti.</p>' if len(items) > 100 else ""
    inner = (
        f'<p>Questi {len(items)} prodotti pubblicati su eBay sono andati a zero nel CSV del fornitore. '
        'Le inserzioni risultano esaurite finché il fornitore non li riassortisce.</p>'
        '<table role="presentation" width="100%" style="border-collapse:collapse;font-size:14px">'
        '<tr><th align="left" style="padding:8px;border-bottom:2px solid #E5E7EB">SKU</th>'
        '<th align="left" style="padding:8px;border-bottom:2px solid #E5E7EB">Prodotto</th>'
        f'<th align="left" style="padding:8px;border-bottom:2px solid #E5E7EB">Fornitore</th></tr>{rows}</table>{more}'
    )
    subject = f"{len(items)} prodotti esauriti su eBay" if len(items) != 1 else f"Prodotto esaurito su eBay: {items[0]['sku']}"
    return await send_email(to=to, subject=subject, html=_layout("Prodotti esauriti", inner, app_url))


async def send_test_alert(to: str, app_url: str) -> str:
    inner = "<p>Gli avvisi per i prodotti esauriti sono attivi: riceverai un'email quando un prodotto pubblicato va a zero nel CSV del fornitore.</p>"
    return await send_email(to=to, subject="Email di prova: avvisi esauriti attivi", html=_layout("Avvisi attivi", inner, app_url))
