"""Webs de venta de entradas de Clorian (p.ej. tickets.guggenheim-bilbao.eus).

Son aplicaciones JavaScript: el HTML llega vacío y las sesiones se piden a la API pública
del frontend (api-front.clorian.com), que es lo que se consulta aquí.
"""

import base64
import json
import re
import time
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from .checker import CheckResult, filter_matches

API = "https://api-front.clorian.com/v1"
WEEKDAYS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MAX_LINES = 8


def parse_url(url: str) -> Tuple[str, int, int]:
    """Devuelve (origin, salesGroupId, productId) de una URL de producto de Clorian."""
    p = urlparse(url)
    m = re.search(r"/(\d+)-[^/]+/(\d+)-[^/]+", p.path)
    if not p.scheme or not p.netloc or not m:
        raise ValueError("URL de Clorian no reconocida: debe ser la página de la actividad, "
                         "tipo https://.../es/396-visitas/1795-baby-art/info")
    return f"{p.scheme}://{p.netloc}", int(m.group(1)), int(m.group(2))


def on_sale(s: dict) -> bool:
    """A la venta: sin aviso tipo 'Próximamente', con plazas y no agotada."""
    return (not s.get("eventNoticeLabel") and not s.get("sold")
            and (s.get("status") or "enabled") == "enabled" and (s.get("totalAvailability") or 0) > 0)


def describe(s: dict) -> str:
    when = s.get("startDatetime", "")[:16]
    try:
        y, mo, d = int(when[:4]), int(when[5:7]), int(when[8:10])
        when = f"{WEEKDAYS[date(y, mo, d).weekday()]} {d:02d}/{mo:02d} {when[11:16]}"
    except (ValueError, IndexError):
        pass
    return f"{when} · {' '.join((s.get('name') or '').split()).rstrip('.')} · {s.get('totalAvailability', 0)} plazas"


def matches(s: dict, pattern: str) -> bool:
    """Filtro opcional por texto (varias opciones separadas por ';'), sin importar espacios."""
    return filter_matches(f"{s.get('name', '')} {describe(s)}", pattern)


def evaluate_sessions(sessions: List[dict], pattern: str = "",
                      previous_fingerprint: Optional[str] = None) -> CheckResult:
    """Función pura: decide a partir de la lista de sesiones de la API."""
    wanted = sorted((s for s in sessions if matches(s, pattern)), key=lambda s: s.get("startDatetime", ""))
    selling = [s for s in wanted if on_sale(s)]
    ids = sorted(str(s.get("eventId")) for s in selling)
    previous = set(filter(None, (previous_fingerprint or "").split(",")))
    news = previous_fingerprint is not None and bool(set(ids) - previous)

    soon = sum(1 for s in wanted if s.get("eventNoticeLabel"))
    if selling:
        lines = [f"• {describe(s)}" for s in selling[:MAX_LINES]]
        if len(selling) > MAX_LINES:
            lines.append(f"… y {len(selling) - MAX_LINES} más")
        detail = f"{len(selling)} sesión(es) a la venta:\n" + "\n".join(lines)
    else:
        detail = f"0 de {len(wanted)} sesiones a la venta ({soon} próximamente)"
    return CheckResult(bool(selling), detail, ",".join(ids), news=news, source="Clorian (sesiones)")


def _jwt_payload(token: str) -> dict:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


class ClorianClient:
    def __init__(self, session: requests.Session, timeout: int = 20):
        self.session = session
        self.timeout = timeout
        self._auth: Dict[str, dict] = {}

    def _login(self, origin: str, page_url: str, html: Optional[str] = None) -> dict:
        if html is None:
            html = self.session.get(page_url, timeout=self.timeout).text
        m = re.search(r"__CLIENT_ID__\s*=\s*['\"]([^'\"]+)", html)
        if not m:
            raise ValueError("La página no parece de Clorian (no se encontró __CLIENT_ID__)")
        key = f"the{m.group(1).lower()}frontendoftomorrow"
        resp = self.session.post(f"{API}/user/api/oauth/token", params={"secretKey": key},
                                 headers=self._headers(origin), timeout=self.timeout)
        resp.raise_for_status()
        token = resp.json()["access_token"]
        payload = _jwt_payload(token)
        pos = (payload.get("posAllowed") or [""])[0]
        auth = {"token": token, "pos": str(pos), "exp": payload.get("exp", time.time() + 600)}
        self._auth[origin] = auth
        return auth

    @staticmethod
    def _headers(origin: str, auth: Optional[dict] = None) -> dict:
        h = {"Accept": "application/json", "Content-Type": "application/json", "Origin": origin,
             "Referer": origin + "/", "Accept-Language": "es"}
        if auth:
            h.update({"Authorization": "Bearer " + auth["token"], "pos": auth["pos"]})
        return h

    def sessions(self, url: str, html: Optional[str] = None) -> List[dict]:
        origin, group, product = parse_url(url)
        today = date.today()
        params = {"hideSold": "false", "productId": product, "salesGroupId": group,
                  "startDateFrom": today.isoformat(),
                  "startDateTo": (today + timedelta(days=400)).isoformat() + " 23:59"}
        for attempt in range(2):
            auth = self._auth.get(origin)
            if not auth or auth["exp"] - 60 < time.time():
                auth = self._login(origin, url, html)
            resp = self.session.get(f"{API}/catalog/events/views/available", params=params,
                                    headers=self._headers(origin, auth), timeout=self.timeout)
            if resp.status_code in (401, 403) and attempt == 0:
                self._auth.pop(origin, None)
                continue
            resp.raise_for_status()
            return resp.json()
        return []

    def check(self, url: str, pattern: str, previous_fingerprint: Optional[str] = None,
              html: Optional[str] = None) -> CheckResult:
        return evaluate_sessions(self.sessions(url, html), pattern, previous_fingerprint)
