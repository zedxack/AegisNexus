"""HTTP face of the two models. Reachable only by the backend (compose network `assistant`, no route
outside), which checks the user, the CSRF token and the size. Nothing is stored; no text or audio
is logged. One request at a time (the laptop has four threads); the next one waits a little."""

import asyncio
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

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
    def __init__(self, folder: Path, threads: int) -> None:
        self.hear = SpeechToText(folder / "stt", threads)
        self.say = TextToSpeech(folder / "tts", threads)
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
    folder = Path(os.environ.get("VOICE_MODELS", "/models"))
    app.state.models = Models(folder, int(os.environ.get("VOICE_THREADS", "4")))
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


@app.post("/tts")
async def speak(speech: Speech, request: Request) -> Response:
    models: Models = request.app.state.models
    async with models.turn():
        audio = await run_in_threadpool(models.say, speech.text)
    if not len(audio):
        raise HTTPException(422, "nothing to pronounce")
    return Response(wav.write(audio, models.say.rate), media_type="audio/wav")
