"""Voice agents for web calls.

An agent talks to the caller through a `Line`: it reads caller audio and writes agent audio, both mono signed
16-bit little-endian PCM at 24 kHz (the format real-time speech models accept natively). The gateway owns the
transport, limits and call state; an agent only converses and may be cancelled at any moment.

* `echo`      needs no account or key. It plays a chirp when the call connects, then repeats back what the caller
              says. It proves two-way audio, interruption handling and round-trip latency, but it is not an AI.
* `assistant` a real-time speech-to-speech model (OpenAI Realtime). The key stays on the server and the model is
              given no tools, so nothing the caller says can make it act on the caller's behalf.
"""

import array
import asyncio
import base64
import json
import logging
import math
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

LOG = logging.getLogger("httpphone.voice")

SAMPLE_RATE = 24000
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * 2 * FRAME_MS // 1000  # 960
MAX_QUEUED_CHUNKS = 400  # about 8 s of caller audio if the agent stalls; older audio is dropped, not buffered forever

DEFAULT_INSTRUCTIONS = (
    "You are a friendly voice assistant on a phone call. Speak briefly and clearly, one idea at a time. "
    "Greet the person, ask how you can help, and say so honestly if you cannot do something. "
    "You cannot take actions outside this conversation."
)


@dataclass(frozen=True)
class CallContext:
    job_id: str
    workspace: str
    agent: str
    seconds_limit: int


class Line:
    """The agent's view of one call. Audio is bytes of 24 kHz mono PCM16; `None` from `listen` means hung up."""

    def __init__(self):
        self.inbound: asyncio.Queue[bytes | None] = asyncio.Queue(MAX_QUEUED_CHUNKS)
        self.outbound: asyncio.Queue[tuple[str, object] | None] = asyncio.Queue(MAX_QUEUED_CHUNKS * 4)
        self.closed = False

    def caller_audio(self, pcm: bytes) -> None:
        if self.closed:
            return
        if self.inbound.full():
            self.inbound.get_nowait()
        self.inbound.put_nowait(pcm)

    async def listen(self) -> bytes | None:
        return await self.inbound.get()

    async def say(self, pcm: bytes) -> None:
        if not self.closed and pcm:
            await self.outbound.put(("audio", pcm))

    async def interrupt(self) -> None:
        """Drop agent audio not yet sent and tell the caller's player to drop what it has queued."""
        while not self.outbound.empty():
            self.outbound.get_nowait()
        await self.outbound.put(("clear", None))

    async def note(self, who: str, text: str) -> None:
        if not self.closed:
            await self.outbound.put(("note", {"who": who, "text": text[:300]}))

    def hang_up(self) -> None:
        self.closed = True
        for queue in (self.inbound, self.outbound):
            while queue.full():
                queue.get_nowait()
            queue.put_nowait(None)


def samples(pcm: bytes) -> array.array:
    data = array.array("h")
    data.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if sys.byteorder == "big":
        data.byteswap()
    return data


def rms(pcm: bytes) -> float:
    data = samples(pcm)
    return math.sqrt(sum(value * value for value in data) / len(data)) if data else 0.0


def tone(hertz: float, milliseconds: int, level: float = 0.3) -> bytes:
    count = SAMPLE_RATE * milliseconds // 1000
    fade = max(1, SAMPLE_RATE // 200)
    data = array.array("h")
    for index in range(count):
        edge = min(1.0, index / fade, (count - index) / fade)
        data.append(int(32767 * level * edge * math.sin(2 * math.pi * hertz * index / SAMPLE_RATE)))
    if sys.byteorder == "big":
        data.byteswap()
    return data.tobytes()


_WELCOME_WAV = Path(__file__).resolve().parent / "assets" / "welcome_portal_24k.wav"


def _load_welcome_pcm() -> bytes:
    if not _WELCOME_WAV.is_file():
        LOG.warning("Welcome WAV missing at %s; using short tone fallback", _WELCOME_WAV)
        return tone(440, 200) + tone(554, 200)
    with wave.open(str(_WELCOME_WAV), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError(f"Welcome audio must be mono PCM16: {_WELCOME_WAV}")
        if handle.getframerate() != SAMPLE_RATE:
            LOG.warning("Welcome WAV is %s Hz; expected %s", handle.getframerate(), SAMPLE_RATE)
        return handle.readframes(handle.getnframes())


class PortalWelcomeAgent:
    """Plays the HTTPPhone portal customer-support greeting, then keeps the line open."""

    async def converse(self, line: Line, context: CallContext) -> None:
        await line.say(_load_welcome_pcm())
        await line.note(
            "agent",
            "Hello. Welcome to HTTP Phone customer support. You are connected through the HTTP Phone portal app.",
        )
        while await line.listen() is not None:
            pass


class EchoAgent:
    """Repeats the caller's utterances back. Energy-based turn detection; no speech recognition."""

    LOUD = 450.0            # RMS (of 32768) counted as speech
    START_FRAMES = 3        # consecutive loud frames that open an utterance
    END_FRAMES = 25         # quiet frames (500 ms) that close it
    MIN_MS = 300
    MAX_SECONDS = 15

    async def converse(self, line: Line, context: CallContext) -> None:
        await line.say(tone(523, 120) + tone(784, 160))
        await line.note("agent", "Connected. Say something and I will play it back to you.")
        pending = bytearray()
        utterance = bytearray()
        loud = quiet = 0
        speaking = False
        deaf_until = 0.0
        while (chunk := await line.listen()) is not None:
            pending += chunk
            while len(pending) >= FRAME_BYTES:
                frame = bytes(pending[:FRAME_BYTES])
                del pending[:FRAME_BYTES]
                if time.monotonic() < deaf_until:
                    continue  # do not answer our own playback
                is_loud = rms(frame) > self.LOUD
                if not speaking:
                    loud = loud + 1 if is_loud else 0
                    utterance += frame
                    del utterance[: max(0, len(utterance) - FRAME_BYTES * (self.START_FRAMES + 5))]
                    if loud >= self.START_FRAMES:
                        speaking, quiet = True, 0
                    continue
                utterance += frame
                quiet = 0 if is_loud else quiet + 1
                if quiet >= self.END_FRAMES or len(utterance) >= SAMPLE_RATE * 2 * self.MAX_SECONDS:
                    body = bytes(utterance[: len(utterance) - FRAME_BYTES * quiet])
                    utterance.clear()
                    speaking, loud, quiet = False, 0, 0
                    milliseconds = len(body) * 1000 // (SAMPLE_RATE * 2)
                    if milliseconds >= self.MIN_MS:
                        await line.note("you", f"spoke for {milliseconds / 1000:.1f} s")
                        await line.say(body)
                        deaf_until = time.monotonic() + milliseconds / 1000 + 0.6


class RealtimeAgent:
    """Bridges the call to OpenAI's Realtime API over a server-side WebSocket."""

    def __init__(self, settings, url: str | None = None, headers: dict[str, str] | None = None):
        self.settings = settings
        self.url = url or f"wss://api.openai.com/v1/realtime?model={quote(settings.voice_model, safe='')}"
        self.headers = headers if headers is not None else {"Authorization": f"Bearer {settings.voice_ai_key}"}

    def session_update(self) -> dict:
        return {"type": "session.update", "session": {
            "type": "realtime",
            "model": self.settings.voice_model,
            "output_modalities": ["audio"],
            "instructions": self.settings.voice_instructions or DEFAULT_INSTRUCTIONS,
            "audio": {
                "input": {"format": {"type": "audio/pcm", "rate": SAMPLE_RATE}, "turn_detection": {"type": "semantic_vad"}},
                "output": {"format": {"type": "audio/pcm", "rate": SAMPLE_RATE}, "voice": self.settings.voice_voice},
            },
        }}

    async def converse(self, line: Line, context: CallContext) -> None:
        from websockets.asyncio.client import connect
        try:
            async with connect(self.url, additional_headers=self.headers, max_size=2 ** 22, open_timeout=10,
                               ping_interval=20, ping_timeout=20) as upstream:
                await upstream.send(json.dumps(self.session_update()))
                await upstream.send(json.dumps({"type": "response.create", "response": {
                    "instructions": "Greet the person briefly and ask how you can help."}}))
                await line.note("agent", "Connected to the voice model.")
                tasks = [asyncio.create_task(self.caller_to_model(line, upstream)),
                         asyncio.create_task(self.model_to_caller(line, upstream))]
                try:  # the call is over when the caller hangs up or the model closes the connection
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, TimeoutError) as error:
            LOG.warning("Voice model connection failed for call %s: %s", context.job_id, type(error).__name__)
            await line.note("agent", "The voice model could not be reached.")
        except Exception as error:  # noqa: BLE001  (the protocol library raises its own hierarchy)
            if type(error).__module__.startswith("websockets"):
                LOG.warning("Voice model connection ended for call %s: %s", context.job_id, type(error).__name__)
                await line.note("agent", "The voice model connection ended.")
            else:
                raise

    @staticmethod
    async def caller_to_model(line: Line, upstream) -> None:
        while (chunk := await line.listen()) is not None:
            chunk = chunk[: len(chunk) - len(chunk) % 2]
            if chunk:
                await upstream.send(json.dumps({"type": "input_audio_buffer.append",
                                                "audio": base64.b64encode(chunk).decode("ascii")}))

    @staticmethod
    async def model_to_caller(line: Line, upstream) -> None:
        item, sent_ms, started = "", 0.0, 0.0
        async for raw in upstream:
            try:
                event = json.loads(raw)
            except (TypeError, ValueError):
                continue
            kind = event.get("type") if isinstance(event, dict) else None
            if kind == "response.output_audio.delta":
                pcm = base64.b64decode(event.get("delta", ""), validate=True)
                if event.get("item_id") != item:
                    item, sent_ms, started = event.get("item_id") or "", 0.0, time.monotonic()
                sent_ms += len(pcm) * 1000 / (SAMPLE_RATE * 2)
                await line.say(pcm)
            elif kind == "input_audio_buffer.speech_started":
                await line.interrupt()
                if item:
                    heard = int(min(sent_ms, (time.monotonic() - started) * 1000))
                    await upstream.send(json.dumps({"type": "conversation.item.truncate", "item_id": item,
                                                    "content_index": 0, "audio_end_ms": max(0, heard)}))
                    item = ""
            elif kind == "error":
                LOG.warning("Voice model reported an error: %s", str((event.get("error") or {}).get("code", ""))[:80])
                await line.note("agent", "The voice model reported an error.")


def agents(settings) -> dict:
    """Agents a call may use on this gateway, by name."""
    available = {
        "echo": EchoAgent(),
        "welcome": PortalWelcomeAgent(),
        "portal_support": PortalWelcomeAgent(),
    }
    if settings.voice_ai_key:
        available["assistant"] = RealtimeAgent(settings)
    return available


def default_agent(settings) -> str:
    return "assistant" if settings.voice_ai_key else "echo"
