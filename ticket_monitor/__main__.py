"""Punto de entrada: python -m ticket_monitor [--config config.json]"""

import argparse
import logging
import os
import signal
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__
from .bot import Bot
from .checker import MODES, Checker
from .config import load_config
from .http_status import start_status_server
from .monitor import Monitor
from .storage import Storage
from .telegram_api import TelegramAPI

log = logging.getLogger("ticket_monitor")


def setup_logging(log_file: str, verbose: bool) -> None:
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def seed_events(storage: Storage, events: list, default_interval: int) -> None:
    for e in events:
        if not e.get("name") or not e.get("url"):
            log.warning("Evento de config.json ignorado (falta name/url): %s", e)
            continue
        mode = e.get("mode", "not_contains")
        if mode not in MODES:
            log.warning("Evento '%s' ignorado: modo '%s' no válido", e["name"], mode)
            continue
        if not storage.find_event(e["name"], e["url"]):
            storage.add_event(
                e["name"], e["url"], mode,
                e.get("pattern", "Agotado" if mode == "not_contains" else ""),
                int(e.get("interval", default_interval)),
            )
            log.info("Evento añadido desde config.json: %s", e["name"])


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":  # os.kill(pid, 0) en Windows envía Ctrl+C; solo se usa en Linux/Android
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def take_over_previous_instance(pid_file: Path) -> None:
    """Cierra una copia anterior que siga viva (si no, contestaría con la configuración vieja)."""
    try:
        old = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        old = 0
    if old and old != os.getpid() and _pid_alive(old):
        cmdline = Path(f"/proc/{old}/cmdline")
        # Evita matar un proceso ajeno que haya reutilizado el PID.
        if not cmdline.exists() or b"python" in cmdline.read_bytes():
            log.warning("Cerrando la instancia anterior del bot (PID %s)", old)
            try:
                os.kill(old, signal.SIGTERM)
                for _ in range(50):
                    if not _pid_alive(old):
                        break
                    time.sleep(0.2)
                else:
                    os.kill(old, getattr(signal, "SIGKILL", signal.SIGTERM))
            except OSError as exc:
                log.warning("No se pudo cerrar el PID %s: %s", old, exc)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Monitor de entradas con avisos por Telegram")
    parser.add_argument("--config", default="config.json", help="Ruta al fichero de configuración")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--test-telegram", action="store_true",
                        help="Envía un mensaje de prueba a los chats autorizados y termina")
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except (ValueError, OSError) as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        return 2

    setup_logging(cfg.log_file, args.verbose)
    api = TelegramAPI(cfg.telegram_token)
    try:
        me = api.get_me()
        log.info("Conectado a Telegram como @%s", me.get("username"))
    except Exception as exc:  # noqa: BLE001
        log.error("No se pudo conectar con Telegram (¿token correcto? ¿hay internet?): %s", exc)
        return 1

    if cfg.allowed_chat_ids:
        log.info("Chats autorizados: %s", cfg.allowed_chat_ids)
    else:
        log.warning("No hay chats autorizados: escribe /id al bot y pon tu chat ID en TELEGRAM_CHAT_IDS")

    storage = Storage(cfg.db_path)
    log.info("Datos en %s", cfg.data_dir)
    seed_events(storage, cfg.events, cfg.default_interval)

    bot_ref = {}

    def notify(text: str) -> None:
        bot_ref["bot"].broadcast(text)

    monitor = Monitor(
        storage,
        Checker(cfg.user_agent, cfg.request_timeout),
        notify,
        renotify_minutes=cfg.renotify_minutes,
        error_alert_threshold=cfg.error_alert_threshold,
    )
    bot = Bot(api, storage, monitor, cfg.allowed_chat_ids, cfg.default_interval, cfg.min_interval)
    bot_ref["bot"] = bot

    if args.test_telegram:
        bot.broadcast("✅ Mensaje de prueba del monitor de entradas")
        log.info("Mensaje de prueba enviado a %s", cfg.allowed_chat_ids)
        return 0

    def shutdown(*_):
        log.info("Deteniendo...")
        monitor.stop()
        bot.stop()

    take_over_previous_instance(Path(cfg.data_dir) / "monitor.pid")
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    monitor_thread = threading.Thread(target=monitor.run_forever, name="monitor", daemon=True)
    monitor_thread.start()
    status_server = None
    if cfg.http_port:
        try:
            status_server = start_status_server(storage, cfg.http_host, cfg.http_port)
        except OSError as exc:
            log.error("No se pudo abrir el puerto %s: %s", cfg.http_port, exc)
    bot.broadcast(f"🟢 Monitor de entradas v{__version__} iniciado. {len(storage.list_events())} evento(s). /help")
    try:
        bot.run_forever()
    finally:
        monitor.stop()
        monitor_thread.join(timeout=10)
        if status_server:
            status_server.shutdown()
        storage.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
