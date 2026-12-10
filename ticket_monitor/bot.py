"""Bot de Telegram: recibe comandos para gestionar los eventos vigilados."""

import logging
import os
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

from . import __version__
from .checker import MODES, CheckResult
from .monitor import Monitor
from .storage import STATUS_AVAILABLE, STATUS_ERROR, STATUS_UNAVAILABLE, Event, Storage
from .telegram_api import TelegramAPI

log = logging.getLogger(__name__)

COMMANDS = [
    ("help", "Ayuda y ejemplos"),
    ("list", "Lista de eventos vigilados"),
    ("add", "Añadir evento: Nombre | URL | modo | patrón | segundos"),
    ("remove", "Eliminar evento: /remove ID"),
    ("pause", "Pausar evento: /pause ID"),
    ("resume", "Reanudar evento: /resume ID"),
    ("interval", "Cambiar intervalo: /interval ID segundos"),
    ("check", "Comprobar ya: /check [ID]"),
    ("modes", "Modos de detección disponibles"),
    ("status", "Estado del servidor"),
    ("id", "Ver tu chat ID"),
]

HELP = """🎟️ Monitor de entradas v{version}

Añadir un evento (campos separados por | ):
/add Nombre | URL
/add Nombre | URL | filtro | segundos

El bot detecta solo el tipo de web (Clorian, datos de la ticketera, botón de compra…)
y te dice qué ha encontrado. El filtro es opcional: solo avisa de sesiones que lo contengan
(p.ej. "12-24 meses", "euskera", "17/01"; varias con ';'). Por defecto, cada {interval}s.

Ejemplos:
/add Baby Art | https://tickets.guggenheim-bilbao.eus/es/396-visitas-guiadas-actividades/1795-baby-art/info
/add Baby Art 12-24 | https://tickets.guggenheim-bilbao.eus/es/396-visitas-guiadas-actividades/1795-baby-art/info | 12-24 meses | 120

Avanzado (forzar un modo, ver /modes):
/add Concierto | https://web.com/evento | not_contains | Agotado
/add Web club | https://club.com/entradas | changed

Otros comandos:
/list, /remove ID, /pause ID, /resume ID, /interval ID seg, /check [ID], /modes, /status, /id"""

STATUS_ICON = {STATUS_AVAILABLE: "🟢", STATUS_UNAVAILABLE: "🔴", STATUS_ERROR: "⚠️"}


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M:%S") if ts else "nunca"


def format_event(e: Event) -> str:
    icon = "⏸️" if not e.enabled else STATUS_ICON.get(e.status, "⚪")
    pattern = f" «{e.pattern}»" if e.pattern else ""
    lines = [
        f"{icon} #{e.id} {e.name}",
        f"   {e.mode}{pattern} · cada {e.interval}s · última: {_fmt_time(e.last_checked)}",
        f"   {e.url}",
    ]
    if e.last_error:
        lines.append(f"   error: {e.last_error[:120]}")
    return "\n".join(lines)


class Bot:
    def __init__(
        self,
        api: TelegramAPI,
        storage: Storage,
        monitor: Monitor,
        allowed_chat_ids: List[int],
        default_interval: int = 300,
        min_interval: int = 30,
    ):
        self.api = api
        self.storage = storage
        self.monitor = monitor
        self.allowed = set(allowed_chat_ids)
        self.default_interval = default_interval
        self.min_interval = min_interval
        self.started_at = time.time()
        self._stop = threading.Event()
        self._handlers: Dict[str, Callable[[str], str]] = {
            "start": self.cmd_help, "help": self.cmd_help, "list": self.cmd_list,
            "add": self.cmd_add, "remove": self.cmd_remove, "delete": self.cmd_remove,
            "pause": self.cmd_pause, "resume": self.cmd_resume, "interval": self.cmd_interval,
            "check": self.cmd_check, "modes": self.cmd_modes, "status": self.cmd_status,
        }

    # ---- envío ----
    def broadcast(self, text: str) -> None:
        for chat_id in self.allowed:
            try:
                self.api.send_message(chat_id, text)
            except Exception as exc:  # noqa: BLE001
                log.error("No se pudo enviar a %s: %s", chat_id, exc)

    # ---- procesamiento de mensajes ----
    def handle_message(self, chat_id: int, text: str) -> Optional[str]:
        text = (text or "").strip()
        if not text.startswith("/"):
            return None
        head, _, args = text.partition(" ")
        command = head[1:].split("@")[0].lower()
        if command == "id":
            return f"Tu chat ID es: {chat_id}"
        if chat_id not in self.allowed:
            log.warning("Mensaje de chat no autorizado %s: %s", chat_id, text[:50])
            return (f"⛔ Chat no autorizado. Tu chat ID es {chat_id}.\n"
                    "Ponlo en TELEGRAM_CHAT_IDS (variables del despliegue) y redespliega.\n"
                    f"(v{__version__} · PID {os.getpid()} · chats autorizados cargados: {len(self.allowed)})")
        handler = self._handlers.get(command)
        if not handler:
            return "Comando desconocido. Usa /help"
        try:
            return handler(args.strip())
        except ValueError as exc:
            return f"⚠️ {exc}"
        except Exception as exc:  # noqa: BLE001
            log.exception("Error procesando %s", command)
            return f"Error: {exc}"

    def _parse_id(self, args: str) -> Event:
        try:
            event_id = int(args.split()[0].lstrip("#"))
        except (IndexError, ValueError):
            raise ValueError("Indica el ID del evento (mira /list)")
        event = self.storage.get_event(event_id)
        if not event:
            raise ValueError(f"No existe el evento #{event_id}")
        return event

    def _validate_interval(self, value: str) -> int:
        try:
            seconds = int(value)
        except ValueError:
            raise ValueError("El intervalo debe ser un número de segundos")
        if seconds < self.min_interval:
            raise ValueError(f"El intervalo mínimo es {self.min_interval}s (evita bloqueos de la web)")
        return seconds

    # ---- comandos ----
    def cmd_help(self, _args: str) -> str:
        return HELP.format(version=__version__, interval=self.default_interval)

    def cmd_modes(self, _args: str) -> str:
        return "Modos de detección:\n" + "\n".join(f"• {k}: {v}" for k, v in MODES.items())

    def cmd_list(self, _args: str) -> str:
        events = self.storage.list_events()
        if not events:
            return "No hay eventos. Añade uno con /add (mira /help)"
        return "\n\n".join(format_event(e) for e in events)

    def cmd_add(self, args: str) -> str:
        parts = [p.strip() for p in args.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            return "Uso: /add Nombre | URL | filtro opcional | segundos\nMira /help"
        name, url = parts[0], parts[1]
        # Después de la URL, en cualquier orden: un modo conocido, un número (segundos) o un texto (patrón/filtro).
        mode, pattern, interval = "auto", "", self.default_interval
        for extra in parts[2:]:
            if not extra:
                continue
            if extra.lower() in MODES:
                mode = extra.lower()
            elif extra.isdigit():
                interval = self._validate_interval(extra)
            elif not pattern:
                pattern = extra

        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return "URL no válida (debe empezar por http:// o https://)"
        if mode == "not_contains" and not pattern:
            pattern = "Agotado"
        if mode in ("contains", "regex", "selector") and not pattern:
            return f"El modo '{mode}' necesita un patrón"
        if mode == "clorian":
            from .clorian import parse_url
            parse_url(url)

        event = self.storage.add_event(name, url, mode, pattern, interval)
        self.monitor.check_now_event(event.id)
        return "✅ Evento añadido:\n\n" + format_event(event) + self._preview(event)

    def _preview(self, event: Event) -> str:
        """Primera comprobación para contar qué se ha detectado (los avisos llegan aparte)."""
        try:
            result = self.monitor.checker.check(event.url, event.mode, event.pattern, None)
        except Exception as exc:  # noqa: BLE001
            return f"\n\n⚠️ Primera comprobación fallida: {str(exc)[:200]}"
        if not isinstance(result, CheckResult):
            return ""
        how = f"🔎 Detectado: {result.source}\n" if result.source else ""
        state = "🟢 Disponible" if result.available else "🔴 No disponible"
        return f"\n\n{how}{state} · {result.detail}"

    def cmd_remove(self, args: str) -> str:
        event = self._parse_id(args)
        self.storage.delete_event(event.id)
        return f"🗑️ Eliminado #{event.id} {event.name}"

    def cmd_pause(self, args: str) -> str:
        event = self._parse_id(args)
        self.storage.update_event(event.id, enabled=False)
        return f"⏸️ Pausado #{event.id} {event.name}"

    def cmd_resume(self, args: str) -> str:
        event = self._parse_id(args)
        self.storage.update_event(event.id, enabled=True, last_checked=0)
        self.monitor.wake()
        return f"▶️ Reanudado #{event.id} {event.name}"

    def cmd_interval(self, args: str) -> str:
        event = self._parse_id(args)
        parts = args.split()
        if len(parts) < 2:
            return "Uso: /interval ID segundos"
        seconds = self._validate_interval(parts[1])
        self.storage.update_event(event.id, interval=seconds)
        return f"⏱️ #{event.id} {event.name}: cada {seconds}s"

    def cmd_check(self, args: str) -> str:
        if args:
            event = self._parse_id(args)
            event = self.monitor.process_event(event)
            reply = "Resultado:\n\n" + format_event(event)
            result = getattr(self.monitor, "last_results", {}).get(event.id)
            if isinstance(result, CheckResult) and not event.last_error:
                how = f"🔎 {result.source} · " if result.source else "🔎 "
                reply += f"\n\n{how}{result.detail[:500]}"
            return reply
        self.monitor.check_now()
        return "🔄 Comprobando todos los eventos activos..."

    def cmd_status(self, _args: str) -> str:
        events = self.storage.list_events()
        uptime = int(time.time() - self.started_at)
        h, rem = divmod(uptime, 3600)
        counts = {s: sum(1 for e in events if e.enabled and e.status == s)
                  for s in (STATUS_AVAILABLE, STATUS_UNAVAILABLE, STATUS_ERROR)}
        return (f"🖥️ Servidor activo · v{__version__}\n"
                f"En marcha: {h}h {rem // 60}m\n"
                f"Eventos: {len(events)} ({sum(1 for e in events if e.enabled)} activos)\n"
                f"🟢 {counts[STATUS_AVAILABLE]} · 🔴 {counts[STATUS_UNAVAILABLE]} · ⚠️ {counts[STATUS_ERROR]}")

    # ---- bucle de long polling ----
    def run_forever(self) -> None:
        try:
            self.api.set_commands(COMMANDS)
        except Exception as exc:  # noqa: BLE001
            log.warning("No se pudieron registrar los comandos: %s", exc)

        offset_raw = self.storage.get_value("telegram_offset")
        offset = int(offset_raw) if offset_raw else None
        backoff = 1
        log.info("Bot de Telegram escuchando")
        while not self._stop.is_set():
            try:
                updates = self.api.get_updates(offset=offset, timeout=30)
                backoff = 1
            except Exception as exc:  # noqa: BLE001
                if "conflict" in str(exc).lower():
                    log.error("Otra copia del bot está usando el mismo token (Telegram 409 Conflict). "
                              "Detén la otra copia o reinicia el servidor de Homedroid.")
                log.warning("getUpdates falló: %s (reintento en %ss)", exc, backoff)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 60)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                self.storage.set_value("telegram_offset", str(offset))
                message = update.get("message") or {}
                chat_id = (message.get("chat") or {}).get("id")
                if chat_id is None:
                    continue
                reply = self.handle_message(chat_id, message.get("text", ""))
                if reply:
                    try:
                        self.api.send_message(chat_id, reply)
                    except Exception as exc:  # noqa: BLE001
                        log.error("No se pudo responder: %s", exc)

    def stop(self) -> None:
        self._stop.set()
