"""Descarga páginas y decide si las entradas de un evento están disponibles."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

import requests
from bs4 import BeautifulSoup

MODES = {
    "auto": "(por defecto) Detecta solo el tipo de web: Clorian, datos estructurados o botón de compra. "
            "Patrón opcional para filtrar sesiones (varias con ';')",
    "not_contains": "Disponible cuando el texto DESAPARECE (p.ej. 'Agotado', 'Sold out')",
    "contains": "Disponible cuando el texto APARECE (p.ej. 'Comprar entradas')",
    "regex": "Disponible cuando la expresión regular encuentra coincidencia",
    "selector": "Disponible cuando existe el selector CSS (opcional: 'selector :: texto')",
    "changed": "Avisa cuando cambia el contenido de la página (o del selector CSS indicado)",
    "clorian": "Webs de Clorian (p.ej. Guggenheim): avisa cuando alguna sesión pasa a estar a la venta. "
               "Patrón opcional para filtrar sesiones (varias con ';')",
}

SELECTOR_TEXT_SEP = "::"


@dataclass
class CheckResult:
    available: bool
    detail: str
    fingerprint: Optional[str] = None
    news: bool = False  # hay elementos nuevos disponibles respecto a la comprobación anterior
    source: str = ""  # cómo se ha comprobado (modo auto)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return re.sub(r"\s+", "", "".join(c for c in text if not unicodedata.combining(c))).casefold()


def filter_matches(text: str, pattern: str) -> bool:
    """Filtro opcional (varias opciones con ';'), sin distinguir mayúsculas, tildes ni espacios."""
    options = [_norm(o) for o in (pattern or "").split(";") if o.strip()]
    return not options or any(o in _norm(text) for o in options)


def page_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text(" ").split())


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def evaluate(html: str, mode: str, pattern: str, previous_fingerprint: Optional[str] = None) -> CheckResult:
    """Evalúa el HTML según el modo. Función pura, sin red."""
    if mode not in MODES:
        raise ValueError(f"Modo desconocido: {mode}")
    if mode == "clorian":
        raise ValueError("El modo 'clorian' consulta la API de Clorian, no el HTML")
    if mode == "auto":
        from .auto import evaluate_auto
        return evaluate_auto(html, pattern, previous_fingerprint)

    if mode in ("contains", "not_contains"):
        if not pattern:
            raise ValueError(f"El modo '{mode}' necesita un texto")
        found = pattern.casefold() in page_text(html).casefold()
        available = found if mode == "contains" else not found
        return CheckResult(available, f"'{pattern}' {'encontrado' if found else 'no encontrado'}")

    if mode == "regex":
        if not pattern:
            raise ValueError("El modo 'regex' necesita una expresión regular")
        match = re.search(pattern, page_text(html), re.IGNORECASE)
        return CheckResult(bool(match), f"coincidencia: '{match.group(0)[:80]}'" if match else "sin coincidencias")

    if mode == "selector":
        selector, _, text = (s.strip() for s in pattern.partition(SELECTOR_TEXT_SEP))
        if not selector:
            raise ValueError("El modo 'selector' necesita un selector CSS")
        soup = BeautifulSoup(html, "html.parser")
        elements = soup.select(selector)
        if text:
            elements = [e for e in elements if text.casefold() in e.get_text(" ").casefold()]
        return CheckResult(bool(elements), f"{len(elements)} elemento(s) para '{pattern}'")

    # mode == "changed"
    if pattern:
        soup = BeautifulSoup(html, "html.parser")
        content = " ".join(" ".join(e.get_text(" ") for e in soup.select(pattern)).split())
    else:
        content = page_text(html)
    fp = _fingerprint(content)
    if previous_fingerprint is None:
        return CheckResult(False, "contenido de referencia guardado", fp)
    changed = fp != previous_fingerprint
    return CheckResult(changed, "la página ha cambiado" if changed else "sin cambios", fp)


class Checker:
    def __init__(self, user_agent: str, timeout: int = 20, session: Optional[requests.Session] = None):
        self.timeout = timeout
        self._clorian = None
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        })

    def fetch(self, url: str) -> str:
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        return resp.text

    def _clorian_client(self):
        if self._clorian is None:
            from .clorian import ClorianClient
            self._clorian = ClorianClient(self.session, self.timeout)
        return self._clorian

    def check(self, url: str, mode: str, pattern: str, previous_fingerprint: Optional[str] = None) -> CheckResult:
        if mode == "clorian":
            return self._clorian_client().check(url, pattern, previous_fingerprint)
        html = self.fetch(url)
        if mode == "auto":
            from .auto import is_clorian
            if is_clorian(html):
                return self._clorian_client().check(url, pattern, previous_fingerprint, html=html)
        return evaluate(html, mode, pattern, previous_fingerprint)
