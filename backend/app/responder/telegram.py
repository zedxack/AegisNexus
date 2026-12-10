"""Minimal Telegram Bot API client for the responder (approvals and the assistant, ADR 0011 T4):
sendMessage with an inline keyboard,
editMessageText, answerCallbackQuery, getUpdates (long polling; no public URL needed).

The bot token is part of every URL, so exception text is redacted before it is raised/logged."""

from typing import Any

import httpx

from app.core.config import Settings


class TelegramError(Exception):
    pass


def _keyboard(buttons: list[tuple[str, str]]) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]}


class TelegramApi:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        assert settings.telegram_bot_token is not None and settings.telegram_chat_id is not None
        self._token = settings.telegram_bot_token.get_secret_value()
        self._base = settings.telegram_api_base
        self.chat_id = settings.telegram_chat_id
        self._client = client
        self._username: str | None = None

    def _redact(self, msg: str) -> str:
        return msg.replace(self._token, "<token>")

    async def _call(
        self, method: str, payload: dict[str, Any], poll_timeout: float | None = None
    ) -> Any:
        url = f"{self._base}/bot{self._token}/{method}"
        try:
            resp = await self._client.post(url, json=payload, timeout=poll_timeout)
        except httpx.HTTPError as e:
            raise TelegramError(self._redact(f"{method}: {type(e).__name__}: {e}")) from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code != 200 or body.get("ok") is not True:
            raise TelegramError(
                self._redact(f"{method}: HTTP {resp.status_code}: {resp.text[:200]}")
            )
        return body.get("result")

    async def send_message(
        self,
        text: str,
        buttons: list[tuple[str, str]] | None = None,
        *,
        chat_id: str | None = None,
        reply_to: int | None = None,
    ) -> int:
        """Returns message_id. `buttons` = [(label, callback_data)], shown in one row.
        `chat_id` defaults to the configured chat. No parse_mode: text is never markup."""
        payload: dict[str, Any] = {
            "chat_id": chat_id or self.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_to is not None:
            payload["reply_to_message_id"] = reply_to
            payload["allow_sending_without_reply"] = True
        if buttons:
            payload["reply_markup"] = _keyboard(buttons)
        result = await self._call("sendMessage", payload)
        return int(result["message_id"])

    async def edit_message(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        buttons: list[tuple[str, str]] | None = None,
    ) -> None:
        """Replace the text; the keyboard becomes `buttons` (none => removed)."""
        await self._call(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "disable_web_page_preview": True,
                "reply_markup": _keyboard(buttons) if buttons else {"inline_keyboard": []},
            },
        )

    async def bot_username(self) -> str | None:
        """The bot's own @name, to tell /cmd@ourbot from /cmd@otherbot. None when unknown."""
        if self._username is None:
            me = await self._call("getMe", {})
            self._username = str(me.get("username") or "") or None
        return self._username

    async def answer_callback(self, callback_id: str, text: str, alert: bool = False) -> None:
        await self._call(
            "answerCallbackQuery",
            {"callback_query_id": callback_id, "text": text[:200], "show_alert": alert},
        )

    async def get_updates(self, offset: int | None, long_poll_seconds: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": long_poll_seconds,
            "allowed_updates": ["callback_query", "message"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload, poll_timeout=long_poll_seconds + 15)
        return list(result or [])
