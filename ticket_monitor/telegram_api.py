"""Cliente mínimo de la Bot API de Telegram (sin dependencias pesadas)."""

import logging
from typing import List, Optional

import requests

log = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 4000


class TelegramError(Exception):
    pass


class TelegramAPI:
    def __init__(self, token: str, session: Optional[requests.Session] = None):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.session = session or requests.Session()

    def _call(self, method: str, params: Optional[dict] = None, http_timeout: int = 30):
        resp = self.session.post(self.base + method, json=params or {}, timeout=http_timeout)
        try:
            data = resp.json()
        except ValueError:
            raise TelegramError(f"{method}: respuesta no JSON (HTTP {resp.status_code})")
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', 'error desconocido')}")
        return data["result"]

    def get_me(self) -> dict:
        return self._call("getMe")

    def get_updates(self, offset: Optional[int] = None, timeout: int = 30) -> List[dict]:
        params = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        return self._call("getUpdates", params, http_timeout=timeout + 10)

    def send_message(self, chat_id: int, text: str) -> None:
        for start in range(0, max(len(text), 1), MAX_MESSAGE_LEN):
            self._call("sendMessage", {
                "chat_id": chat_id,
                "text": text[start:start + MAX_MESSAGE_LEN],
                "disable_web_page_preview": True,
            })

    def set_commands(self, commands: List[tuple]) -> None:
        self._call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands]})
