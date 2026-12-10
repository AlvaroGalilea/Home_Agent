"""Detección automática: elige la mejor forma de saber si hay entradas en una página.

Orden:
1. Webs de Clorian (Guggenheim, etc.): API de sesiones.
2. Datos estructurados schema.org (JSON-LD, los usan muchas ticketeras para Google):
   disponibilidad de cada evento (InStock, SoldOut, PreOrder...).
3. Heurística: botón de compra activo, o textos como "Agotado" / "Próximamente".
"""

import json
import re
from typing import Iterable, List, Optional

from bs4 import BeautifulSoup

from .checker import CheckResult, filter_matches, page_text

ON_SALE_AVAILABILITY = {"instock", "limitedavailability", "onlineonly"}
OFF_SALE_AVAILABILITY = {"soldout", "outofstock", "preorder", "presale", "discontinued",
                         "instoreonly", "backorder", "reserved"}

BUY_WORDS = ["comprar", "compra ya", "buy", "get tickets", "reservar", "book now", "añadir al carrito",
             "add to cart", "erosi", "seleccionar entradas", "ver entradas", "select tickets"]
UNAVAILABLE_WORDS = ["agotado", "agotada", "agotadas", "agotados", "sold out", "soldout", "próximamente",
                     "coming soon", "no disponible", "not available", "aforo completo", "completo",
                     "agortuta", "laster", "fuera de venta", "venta no iniciada"]


def is_clorian(html: str) -> bool:
    return "__CLIENT_ID__" in html and "clorian" in html.lower()


# ---- schema.org JSON-LD ----
def _walk(node) -> Iterable[dict]:
    if isinstance(node, list):
        for n in node:
            yield from _walk(n)
    elif isinstance(node, dict):
        yield node
        for v in node.values():
            if isinstance(v, (list, dict)):
                yield from _walk(v)


def _is_event(d: dict) -> bool:
    t = d.get("@type", "")
    return any("Event" in x for x in (t if isinstance(t, list) else [t]) if isinstance(x, str))


def _availabilities(offers) -> List[str]:
    out = []
    for o in _walk(offers):
        a = o.get("availability")
        if isinstance(a, str) and a:
            out.append(a.rstrip("/").rsplit("/", 1)[-1].casefold())
    return out


def structured_events(html: str) -> List[dict]:
    """Eventos con disponibilidad conocida: [{'name', 'date', 'on_sale'}]."""
    soup = BeautifulSoup(html, "html.parser")
    events, seen = [], set()
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (ValueError, TypeError):
            continue
        for d in _walk(data):
            if not _is_event(d) or "offers" not in d:
                continue
            avail = [a for a in _availabilities(d["offers"])
                     if a in ON_SALE_AVAILABILITY or a in OFF_SALE_AVAILABILITY]
            if not avail:
                continue
            name = " ".join(str(d.get("name", "Evento")).split())
            when = str(d.get("startDate", ""))[:16].replace("T", " ")
            key = (name, when)
            if key in seen:
                continue
            seen.add(key)
            events.append({"name": name, "date": when, "on_sale": any(a in ON_SALE_AVAILABILITY for a in avail)})
    return events


def evaluate_structured(events: List[dict], pattern: str, previous_fingerprint: Optional[str]) -> CheckResult:
    wanted = [e for e in events if filter_matches(f"{e['name']} {e['date']}", pattern)]
    selling = [e for e in wanted if e["on_sale"]]
    keys = sorted(f"{e['date']} {e['name']}" for e in selling)
    previous = set(filter(None, (previous_fingerprint or "").split("\n")))
    news = previous_fingerprint is not None and bool(set(keys) - previous)
    if selling:
        lines = [f"• {k}" for k in keys[:8]] + ([f"… y {len(keys) - 8} más"] if len(keys) > 8 else [])
        detail = f"{len(selling)} de {len(wanted)} a la venta:\n" + "\n".join(lines)
    else:
        detail = f"0 de {len(wanted)} a la venta"
    return CheckResult(bool(selling), detail, "\n".join(keys), news=news, source="datos estructurados")


# ---- heurística por botones y textos ----
def _clickable(soup: BeautifulSoup):
    for el in soup.find_all(["button", "a", "input"]):
        cls = " ".join(el.get("class", [])).lower()
        if el.name == "a" and not (el.get("role") == "button" or re.search(r"btn|button|buy|cta|ticket", cls)):
            continue
        text = (el.get("value") if el.name == "input" else el.get_text(" ")) or ""
        disabled = (el.has_attr("disabled") or el.get("aria-disabled") == "true"
                    or re.search(r"disabled|inactive|soldout|sold-out", cls))
        yield " ".join(text.split()), bool(disabled)


def _find(words: List[str], text: str) -> Optional[str]:
    low = text.casefold()
    for w in words:
        if re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", low):
            return w
    return None


def evaluate_heuristic(html: str) -> CheckResult:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    buttons = list(_clickable(soup))
    active = [t for t, disabled in buttons if not disabled and t and _find(BUY_WORDS, t)]
    if active:
        return CheckResult(True, f"botón de compra activo: «{active[0][:60]}»", source="botón de compra")
    blocked = next((w for t, _ in buttons if t for w in [_find(UNAVAILABLE_WORDS, t)] if w), None)
    text = page_text(html)
    word = blocked or _find(UNAVAILABLE_WORDS, text)
    if word:
        return CheckResult(False, f"la página indica «{word}»", source="textos de la página")
    if len(text) < 200:
        return CheckResult(False, "la página apenas tiene texto (se carga con JavaScript); "
                                  "no se puede saber automáticamente", source="sin datos")
    return CheckResult(False, "no hay botón de compra activo", source="botón de compra")


def evaluate_auto(html: str, pattern: str = "", previous_fingerprint: Optional[str] = None) -> CheckResult:
    """Sin red: datos estructurados o heurística (Clorian se resuelve en Checker)."""
    events = structured_events(html)
    if events:
        return evaluate_structured(events, pattern, previous_fingerprint)
    return evaluate_heuristic(html)
