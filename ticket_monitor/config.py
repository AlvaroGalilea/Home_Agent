import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 12; M2102J20SG) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
)

# Fuera de la carpeta del proyecto: Homedroid la limpia (git clean -fdx) en cada redespliegue.
DEFAULT_DATA_DIR = "~/.local/share/ticket-monitor"

# Variable de entorno -> (campo de Config, tipo)
ENV_OVERRIDES = {
    "CHECK_INTERVAL": ("default_interval", int),
    "MIN_INTERVAL": ("min_interval", int),
    "REQUEST_TIMEOUT": ("request_timeout", int),
    "RENOTIFY_MINUTES": ("renotify_minutes", int),
    "ERROR_ALERT_THRESHOLD": ("error_alert_threshold", int),
    "USER_AGENT": ("user_agent", str),
    "DATA_DIR": ("data_dir", str),
    "PORT": ("http_port", int),
    "HOST": ("http_host", str),
}


@dataclass
class Config:
    telegram_token: str
    allowed_chat_ids: List[int] = field(default_factory=list)
    data_dir: str = DEFAULT_DATA_DIR
    default_interval: int = 300
    min_interval: int = 30
    request_timeout: int = 20
    renotify_minutes: int = 0
    error_alert_threshold: int = 5
    user_agent: str = DEFAULT_USER_AGENT
    http_port: Optional[int] = None
    http_host: str = "0.0.0.0"
    events: List[dict] = field(default_factory=list)

    @property
    def db_path(self) -> str:
        return os.path.join(self.data_dir, "events.db")

    @property
    def log_file(self) -> str:
        return os.path.join(self.data_dir, "monitor.log")


def _parse_chat_ids(value) -> List[int]:
    if isinstance(value, str):
        value = value.replace(";", ",").replace(" ", ",").split(",")
    ids = []
    for v in value or []:
        s = str(v).strip().strip("\"'").strip()
        if not s:
            continue
        try:
            ids.append(int(s))
        except ValueError:
            raise ValueError(f"Chat ID no válido en TELEGRAM_CHAT_IDS: {v!r} (debe ser un número)")
    return ids


def load_config(path: Optional[str] = None) -> Config:
    """Configuración desde config.json (opcional) y variables de entorno, que tienen prioridad.

    En Homedroid todo se define con variables de entorno en los ajustes del despliegue.
    """
    data = {}
    p = Path(path) if path else None
    if p and p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))

    token = os.environ.get("TELEGRAM_TOKEN") or data.get("telegram_token", "")
    if not token or token.startswith("PON_AQUI"):
        raise ValueError(
            "Falta el token del bot: define la variable de entorno TELEGRAM_TOKEN "
            "(o telegram_token en config.json)."
        )

    chat_ids = os.environ.get("TELEGRAM_CHAT_IDS") or data.get("allowed_chat_ids", [])

    known = set(Config.__dataclass_fields__) - {"telegram_token", "allowed_chat_ids"}
    values = {k: v for k, v in data.items() if k in known}
    for env, (name, cast) in ENV_OVERRIDES.items():
        raw = os.environ.get(env)
        if raw:
            try:
                values[name] = cast(raw)
            except ValueError:
                raise ValueError(f"Valor no válido en {env}: {raw!r}")

    cfg = Config(telegram_token=token, allowed_chat_ids=_parse_chat_ids(chat_ids), **values)
    data_dir = Path(os.path.expanduser(cfg.data_dir))
    if not data_dir.is_absolute():
        data_dir = (p.resolve().parent if p else Path.cwd()) / data_dir
    cfg.data_dir = str(data_dir)
    return cfg
