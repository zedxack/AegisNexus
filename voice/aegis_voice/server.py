"""HTTP face of the two models. Reachable only by the backend (compose network `assistant`, no route
outside), which checks the user, the CSRF token and the size. Nothing is stored; no text or audio
is logged. One request at a time (the laptop has four threads); the next one waits a little."""

import asyncio
import contextlib
import os
import time
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

import anyio
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.types import Receive, Scope, Send

from aegis_voice import tts, wav
from aegis_voice.stt import SpeechToText
from aegis_voice.tts import TextToSpeech

WAIT_SECONDS = 5.0


class Speech(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=tts.MAX_CHARS)


class Heard(BaseModel):
    text: str
    audio_s: float
    took_s: float


class Models:
    def __init__(self, folder: Path) -> None:
        # speaking is many tiny steps: on two cores four threads are twice as slow as two (measured)
        self.hear = SpeechToText(folder / "stt", int(os.environ.get("VOICE_THREADS", "4")))
        self.say = TextToSpeech(folder / "tts", int(os.environ.get("VOICE_SPEAK_THREADS", "2")))
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[float]:
        try:
            await asyncio.wait_for(self.lock.acquire(), WAIT_SECONDS)
        except TimeoutError:
            raise HTTPException(503, "busy", headers={"Retry-After": "2"}) from None
        try:
            yield time.monotonic()
        finally:
            self.lock.release()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.models = Models(Path(os.environ.get("VOICE_MODELS", "/models")))
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > wav.MAX_BYTES:
            raise HTTPException(413, f"at most {wav.MAX_SECONDS} seconds")
    return bytes(data)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/stt")
async def stt(request: Request) -> Heard:
    try:
        audio = wav.read(await body(request))
    except wav.BadAudio as e:
        raise HTTPException(422, str(e)) from None
    models: Models = request.app.state.models
    async with models.turn() as start:
        text = await run_in_threadpool(models.hear, audio)
        took = time.monotonic() - start
    return Heard(text=text, audio_s=round(len(audio) / wav.RATE_IN, 2), took_s=round(took, 2))


class Speaking(StreamingResponse):
    """Closes the generator when the listener goes away: the model stops and the lock is free."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await cast(AsyncGenerator[bytes], self.body_iterator).aclose()


@app.post("/tts")
async def speak(speech: Speech, request: Request) -> Response:
    """Raw samples (see `wav.pcm`), sent while the rest is still being made."""
    models: Models = request.app.state.models

    async def chunks() -> AsyncGenerator[bytes]:
        # the model never waits for a slow listener: the next request would wait with it
        made: asyncio.Queue[bytes | None] = asyncio.Queue()

        async def make() -> None:
            async with models.turn():
                async for audio in iterate_in_threadpool(models.say(speech.text)):
                    made.put_nowait(wav.pcm(audio))

        task = asyncio.create_task(make())
        task.add_done_callback(lambda _: made.put_nowait(None))
        try:
            while (piece := await made.get()) is not None:
                yield piece
            await task  # "busy" and a failure of the model are raised here
        finally:
            task.cancel()
            await asyncio.wait([task])

    out = chunks()
    try:
        first = await anext(out)  # "busy" and "nothing to say" are still a status code
    except StopAsyncIteration:
        raise HTTPException(422, "nothing to pronounce") from None

    async def body() -> AsyncGenerator[bytes]:
        async with contextlib.aclosing(out):
            yield first
            async for chunk in out:
                yield chunk

    return Speaking(body(), media_type=f"audio/pcm;rate={models.say.rate}")
