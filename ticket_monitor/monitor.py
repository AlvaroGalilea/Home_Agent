"""Lógica de comprobación periódica y transiciones de estado."""

import logging
import threading
import time
from typing import Callable, Optional

from .checker import Checker
from .storage import (
    STATUS_AVAILABLE,
    STATUS_ERROR,
    STATUS_UNAVAILABLE,
    Event,
    Storage,
)

log = logging.getLogger(__name__)


class Monitor:
    def __init__(
        self,
        storage: Storage,
        checker: Checker,
        notify: Callable[[str], None],
        renotify_minutes: int = 0,
        error_alert_threshold: int = 5,
    ):
        self.storage = storage
        self.checker = checker
        self.last_results = {}  # id de evento -> último CheckResult (para explicar /check)
        self.notify = notify
        self.renotify_seconds = renotify_minutes * 60
        self.error_alert_threshold = error_alert_threshold
        self._stop = threading.Event()
        self._wake = threading.Event()

    def _alert(self, text: str) -> None:
        try:
            self.notify(text)
        except Exception as exc:  # noqa: BLE001
            log.error("No se pudo enviar a Telegram: %s", exc)

    def process_event(self, event: Event, now: Optional[float] = None) -> Event:
        """Comprueba un evento, actualiza su estado y envía avisos si procede."""
        now = time.time() if now is None else now
        try:
            result = self.checker.check(event.url, event.mode, event.pattern, event.fingerprint)
        except Exception as exc:  # noqa: BLE001
            errors = event.error_count + 1
            msg = f"{type(exc).__name__}: {exc}"[:300]
            log.warning("[%s] error (%d): %s", event.name, errors, msg)
            self.storage.update_event(
                event.id, last_checked=now, last_error=msg, error_count=errors,
                status=STATUS_ERROR if errors >= self.error_alert_threshold else event.status,
            )
            if errors == self.error_alert_threshold:
                self._alert(f"⚠️ {event.name}: {errors} errores seguidos al comprobar.\n{msg}\n{event.url}")
            return self.storage.get_event(event.id)

        if event.error_count >= self.error_alert_threshold:
            self._alert(f"✅ {event.name}: la comprobación vuelve a funcionar.")

        self.last_results[event.id] = result
        new_status = STATUS_AVAILABLE if result.available else STATUS_UNAVAILABLE
        fields = dict(last_checked=now, last_error=None, error_count=0, status=new_status)
        if result.fingerprint is not None:
            fields["fingerprint"] = result.fingerprint

        became_available = result.available and (event.status != STATUS_AVAILABLE or result.news)
        renotify = (
            result.available and not became_available and self.renotify_seconds > 0
            and now - event.last_notified >= self.renotify_seconds
        )
        if event.mode == "changed":
            # Cada cambio es un aviso; el siguiente cambio se compara con el nuevo contenido.
            became_available, renotify = result.available, False

        if became_available or renotify:
            prefix = "🔔 ¡CAMBIO DETECTADO!" if event.mode == "changed" else "🎟️ ¡ENTRADAS DISPONIBLES!"
            if result.news and event.status == STATUS_AVAILABLE and event.mode != "changed":
                prefix = "🆕 ¡NUEVAS SESIONES A LA VENTA!"
            if renotify:
                prefix = "🔁 Siguen disponibles"
            self._alert(f"{prefix}\n{event.name}\n{result.detail}\n{event.url}")
            fields["last_notified"] = now
        elif not result.available and event.status == STATUS_AVAILABLE and event.mode != "changed":
            self._alert(f"❌ {event.name}: ya no aparecen disponibles ({result.detail}).")

        log.info("[%s] %s - %s", event.name, new_status, result.detail)
        self.storage.update_event(event.id, **fields)
        return self.storage.get_event(event.id)

    def run_once(self, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        processed = 0
        for event in self.storage.list_events():
            if self._stop.is_set():
                break
            if event.is_due(now):
                self.process_event(event)
                processed += 1
        return processed

    def check_now(self) -> None:
        """Fuerza la comprobación de todos los eventos activos en el próximo ciclo."""
        for event in self.storage.list_events():
            if event.enabled:
                self.storage.update_event(event.id, last_checked=0)
        self._wake.set()

    def check_now_event(self, event_id: int) -> None:
        self.storage.update_event(event_id, last_checked=0)
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def run_forever(self, tick: float = 5.0) -> None:
        log.info("Monitor iniciado")
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:  # noqa: BLE001
                log.exception("Error inesperado en el ciclo de monitorización")
            self._wake.wait(tick)
            self._wake.clear()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
