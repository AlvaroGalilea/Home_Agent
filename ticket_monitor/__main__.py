"""Punto de entrada: python -m ticket_monitor [--config config.json]"""

import argparse
import logging
import signal
import sys
import threading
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
