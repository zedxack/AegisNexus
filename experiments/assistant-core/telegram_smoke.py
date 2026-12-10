"""Telegram path with the REAL model, inside a one-off responder container (Stage 11b, thesis 11
s.11.2). The Bot API is a local stub in this process: nothing leaves the machine. A throwaway user
is deleted at the end. Needs the stack and the model up. From the repo root:

  TELEGRAM_BOT_TOKEN= TELEGRAM_CHAT_ID= docker compose \\
    --env-file .env -f deploy/docker-compose.yml \\
    run --rm --no-deps -T -e ASSISTANT_ENABLED=true -e TELEGRAM_BOT_TOKEN=dummy \\
    -e TELEGRAM_CHAT_ID=4242 -e TELEGRAM_API_BASE=http://127.0.0.1:8999 \\
    -e ASSISTANT_TELEGRAM_KEY=smoke-only-key -e PYTHONPATH=/app \\
    -v "$PWD/experiments/assistant-core:/smoke:ro" responder python /smoke/telegram_smoke.py
"""

import asyncio
import json
import secrets
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from app.assistant import telegram_link
from app.assistant.telegram_bot import AssistantBot
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine
from app.responder.telegram import TelegramApi
from sqlalchemy import text

calls = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        p = json.loads(self.rfile.read(int(self.headers["content-length"])))
        calls.append((self.path.rsplit("/", 1)[-1], p))
        raw = json.dumps({"ok": True, "result": {"message_id": len(calls)}}).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


async def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 8999), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    s, engine = get_settings(), get_engine()
    assert s.telegram_api_base == "http://127.0.0.1:8999"
    name = f"smoke-tg-{secrets.token_hex(4)}"
    async with engine.begin() as c:
        uid = await c.scalar(
            text(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES (:u, '!', 'viewer') RETURNING id"
            ),
            {"u": name},
        )
        code, _ = await telegram_link.create_code(
            c, s, datetime.now(UTC), uid, name, None
        )
    try:
        async with httpx.AsyncClient() as client:
            bot = AssistantBot(engine, s, TelegramApi(s, client))

            async def say(body):
                msg = {
                    "message_id": 1,
                    "date": int(time.time()),
                    "text": body,
                    "chat": {"id": 4242, "type": "private"},
                    "from": {"id": 4242, "username": "smoke"},
                }
                return await bot.handle_message(msg, datetime.now(UTC))

            print("link:", await say(f"/link {code}"))
            for q in (
                "web-01 serverida hozir qanday faol alertlar bor?",
                "Barcha serverlarning holati qanday?",
            ):
                t0 = time.monotonic()
                print("\nQ:", q, "->", await say(q))
                await asyncio.gather(*bot.tasks)
                method, p = calls[-1]
                print(
                    f"[{method}, {time.monotonic() - t0:.0f} s, "
                    f"parse_mode={'parse_mode' in p}, {len(p['text'])} chars]"
                )
                print(p["text"])
                row = p["reply_markup"]["inline_keyboard"]
                print("buttons:", [b["text"] for b in row[0]] if row else "none")
            if row:
                cb = {
                    "id": "c",
                    "data": row[0][0]["callback_data"],
                    "from": {"id": 4242},
                    "message": {"chat": {"id": 4242}},
                }
                print("feedback:", await bot.handle_feedback(cb, datetime.now(UTC)))
            print("unlink:", await say("/unlink"))
    finally:
        async with engine.begin() as c:
            await c.execute(text("DELETE FROM users WHERE username = :u"), {"u": name})
        await dispose_engine()
        srv.shutdown()


asyncio.run(main())
