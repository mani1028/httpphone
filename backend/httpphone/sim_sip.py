"""Outbound SIM-to-agent calls through a private HTTPPhone Voice Engine and Android SIP endpoint."""

import asyncio
import logging
import re
from importlib.metadata import entry_points
import time
from array import array
from uuid import UUID

import httpx

from .call_audio import CallListeners, read_frame
from . import handset
from .voiceagents import CallContext, Line, samples
from .webcall import Session

LOG = logging.getLogger("httpphone.voice")
PCM_8K = 0x10
FRAME = 320  # PCM16, 8 kHz, 20 ms
LIMIT = 600


def configured_agents(builtins, names):
    available = dict(builtins)
    for name in names:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", name) or name in available:
            raise ValueError(f"Invalid or duplicate HTTPPHONE_SIM_AGENTS name: {name}")
        matches = list(entry_points(group="httpphone.sim_agents", name=name))
        if len(matches) != 1:
            raise ValueError(f"Expected one installed httpphone.sim_agents entry point named {name}")
        agent = matches[0].load()()
        if not callable(getattr(agent, "converse", None)):
            raise ValueError(f"SIM agent {name} must implement converse(line, context)")
        available[name] = agent
    return available


class SimLine(Line):
    def __init__(self):
        super().__init__()
        self.generation = 0

    async def interrupt(self):
        self.generation += 1
        await super().interrupt()


class SimSIP(CallListeners):
    def __init__(self, providers, agents):
        super().__init__()
        self.providers = providers
        self.store = providers.store
        self.settings = providers.settings
        self.agents = configured_agents(agents, self.settings.sim_agent_names)
        self.session = None
        self.job = None
        self.task = None
        self.audio_tasks = set()
        self.uncertain = None

    async def ari(self, method, job_id, **kwargs):
        return await self.providers.client.request(
            method, f"http://127.0.0.1:{self.settings.sim_sip_ari_port}/ari/channels/{UUID(hex=job_id)}",
            auth=(self.settings.sim_sip_ari_user, self.settings.sim_sip_ari_password), **kwargs,
        )

    async def submit(self, job):
        if not await asyncio.to_thread(self.store.confirm_dispatch, job):
            return
        if job["recipient"] not in self.settings.sim_sip_numbers or job["agent"] not in self.agents:
            await self.providers.change(job, "failed", "SIM SIP recipient or agent is not approved")
            return
        if self.session or self.uncertain:
            await self.providers.change(job, "failed", "SIM SIP bridge is busy or a prior hangup is unconfirmed")
            return
        self.job = job
        self.session = Session(job["id"])
        self.session.line = SimLine()
        self.task = asyncio.create_task(self.run(job, self.session))

    async def recover(self):
        for job_id in await asyncio.to_thread(self.store.interrupted_sim_calls, self.settings.live_workspace):
            try:
                response = await self.ari("DELETE", job_id)
                if response.status_code in {204, 404}:
                    await asyncio.to_thread(self.store.transition, job_id, "failed", "SIM call interrupted before gateway restart")
                    continue
            except httpx.HTTPError:
                pass
            self.uncertain = job_id

    async def registration_issue(self):
        try:
            endpoint = await self.providers.client.get(
                f"http://127.0.0.1:{self.settings.sim_sip_ari_port}/ari/endpoints/PJSIP/httpphone-sim",
                auth=(self.settings.sim_sip_ari_user, self.settings.sim_sip_ari_password),
            )
            if endpoint.status_code in (401, 403):
                return "HTTPPhone Voice Engine refused access. Check the SIM bridge ARI account and permissions."
            if endpoint.status_code == 404:
                return "HTTPPhone Voice Engine could not find the SIM endpoint. Check the ARI route and httpphone-sim PJSIP configuration."
            endpoint.raise_for_status()
            registration = endpoint.json()
        except (httpx.HTTPError, ValueError):
            return "Cannot check the SIM bridge. Check the server connection to HTTPPhone Voice Engine."
        if not isinstance(registration, dict) or registration.get("state") != "online":
            return "Phone is offline. Open the SIP companion and check its registration."
        if registration.get("channel_ids"):
            return "The SIM bridge already has a call."
        phone_issue = await asyncio.to_thread(
            handset.sim_bridge_phone_issue, self.store, self.settings.live_workspace,
        )
        if phone_issue:
            return phone_issue
        return ""

    async def _wait_for_registration(self, deadline):
        while time.monotonic() < deadline:
            detail = await self.registration_issue()
            if not detail:
                return ""
            if not self._registration_retryable(detail):
                return detail
            await asyncio.sleep(1)
        return await self.registration_issue()

    @staticmethod
    def _registration_retryable(detail):
        markers = (
            "has not reported bridge status",
            "no voice-enabled phone online",
            "shizuku",
            "voice bridge helper",
            "takeover",
            "checking gateway",
            "sip bridge is not ready",
            "not ready (check shizuku",
        )
        lower = detail.lower()
        return any(marker in lower for marker in markers)

    async def run(self, job, session):
        attempted = False
        confirmed_end = False
        status, detail = "failed", "SIM SIP call could not start"
        try:
            wait_until = time.monotonic() + min(25, max(0, int(job["expires"] - time.time())))
            detail = await self._wait_for_registration(wait_until)
            if detail:
                return
            remaining = int(job["expires"] - time.time())
            if remaining <= 0:
                status, detail = "expired", "Dispatch deadline passed"
                return
            if session.stop.is_set():
                detail = session.reason
                return
            attempted = True
            response = await self.ari("POST", job["id"], params={
                "endpoint": f"PJSIP/{job['recipient']}@httpphone-sim",
                "context": "httpphone-sim-media", "extension": "s", "priority": 1,
                "timeout": min(30, remaining),
            }, json={"variables": {"HP_AUDIO_ID": str(UUID(hex=job["id"]))}})
            if response.status_code in {400, 401, 403, 404, 422}:
                attempted = False
                detail = "HTTPPhone Voice Engine refused the SIM SIP call. Check the phone registration and PBX settings."
                return
            response.raise_for_status()
            await self.providers.change(job, "provider_accepted", "HTTPPhone Voice Engine accepted the SIM SIP call")
            media_deadline = time.monotonic() + min(30, remaining) + 8
            deadline = time.monotonic() + LIMIT + min(30, remaining) + 10
            while not session.stop.is_set():
                try:
                    await asyncio.wait_for(session.stop.wait(), 1)
                    break
                except TimeoutError:
                    pass
                state = await self.ari("GET", job["id"])
                if state.status_code == 404:
                    confirmed_end = True
                    status, detail = ("completed", "SIM call ended") if job["id"] in self.calls else (
                        "failed", "The SIM call ended before agent audio connected",
                    )
                    return
                state.raise_for_status()
                if (time.monotonic() > deadline
                        or job["id"] not in self.calls and time.monotonic() > media_deadline):
                    session.end("SIM SIP media timed out", failed=True)
            status = "completed" if not session.failed and job["id"] in self.calls else "failed"
            detail = session.reason
        except httpx.HTTPError:
            if attempted:
                status, detail = "unknown", "HTTPPhone Voice Engine did not confirm the call outcome"
            else:
                detail = "Could not reach HTTPPhone Voice Engine to check the phone. No call was requested."
        finally:
            session.end(detail, failed=status != "completed")
            if attempted and not confirmed_end:
                try:
                    response = await self.ari("DELETE", job["id"])
                    confirmed_end = response.status_code in {204, 404}
                except httpx.HTTPError:
                    pass
                if not confirmed_end:
                    status, detail = "unknown", "Could not confirm SIM SIP hangup. Check HTTPPhone Voice Engine before calling again."
                    self.uncertain = job["id"]
            self.finish(job["id"])
            try:
                await self.providers.change(job, status, detail)
            finally:
                self.session = self.job = None

    async def serve_audio(self, reader, writer):
        task = asyncio.current_task()
        if len(self.audio_tasks) >= 4:
            writer.close()
            return
        self.audio_tasks.add(task)
        session = None
        try:
            header, payload = await asyncio.wait_for(read_frame(reader), timeout=3)
            if header[0] != 1 or len(payload) != 16:
                return
            job_id = UUID(bytes=payload).hex
            job = self.job
            if not job or job["id"] != job_id or job_id in self.calls or self.session.stop.is_set():
                return
            session = self.session
            self.calls[job_id] = set()
            await self.providers.change(job, "answered", "SIM media connected to the selected agent")
            tasks = [asyncio.create_task(work) for work in (
                self.receive_audio(reader, session), self.send_audio(writer, session), session.stop.wait(),
                self.agents[job["agent"]].converse(session.line, CallContext(job_id, job["workspace"], job["agent"], LIMIT)),
            )]
            try:
                done, _ = await asyncio.wait(tasks, timeout=LIMIT, return_when=asyncio.FIRST_COMPLETED)
                if tasks[0] in done:
                    tasks[0].result()
                    session.end("SIM call ended")
                elif not session.stop.is_set():
                    for completed in done:
                        completed.result()
                    session.end("Voice agent disconnected" if done else "Call duration limit reached", failed=bool(done))
            finally:
                for current in tasks:
                    current.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except Exception:
            if session:
                session.end("SIM audio connection failed", failed=True)
                LOG.warning("SIM audio ended unexpectedly for %s", session.job_id, exc_info=True)
        finally:
            writer.close()
            self.audio_tasks.discard(task)

    async def receive_audio(self, reader, session):
        while True:
            try:
                header, payload = await asyncio.wait_for(read_frame(reader), 20)
            except asyncio.IncompleteReadError as error:
                if not error.partial:
                    return
                raise
            if header[0] == 0:
                return
            if header[0] == 0xff:
                raise ValueError("HTTPPhone Voice Engine AudioSocket error")
            if header[0] == PCM_8K:
                if len(payload) % 2:
                    raise ValueError("Incomplete PCM16 sample")
                for start in range(0, len(payload), FRAME):
                    chunk = payload[start:start + FRAME]
                    self.publish(session.job_id, PCM_8K, chunk)
                    pcm = array("h", (sample for sample in samples(chunk) for _ in range(3)))
                    session.line.caller_audio(pcm.tobytes())

    async def send_audio(self, writer, session):
        pending = bytearray()
        remainder = array("h")
        while True:
            if pending or remainder:
                try:
                    event = await asyncio.wait_for(session.line.outbound.get(), .02)
                except TimeoutError:
                    # Finish the last packet even when the agent pauses between replies.
                    missing = (FRAME - len(pending)) // 2 * 3 - len(remainder)
                    event = ("audio", bytes(missing * 2))
            else:
                event = await session.line.outbound.get()
            if event is None:
                return
            kind, payload = event
            if kind == "clear":
                pending.clear()
                remainder = array("h")
            if kind != "audio":
                continue
            generation = session.line.generation
            pcm = remainder + samples(payload)
            whole = len(pcm) - len(pcm) % 3
            remainder = pcm[whole:]
            pending.extend(array("h", ((pcm[i] + pcm[i + 1] + pcm[i + 2]) // 3 for i in range(0, whole, 3))).tobytes())
            while len(pending) >= FRAME and generation == session.line.generation:
                packet = bytes(pending[:FRAME])
                del pending[:FRAME]
                started = time.monotonic()
                writer.write(b"\x10\x01\x40" + packet)
                await asyncio.wait_for(writer.drain(), 2)
                self.publish(session.job_id, PCM_8K | 0x80, packet)
                await asyncio.sleep(max(0, .02 - (time.monotonic() - started)))

    async def close(self):
        if self.session:
            self.session.end("Gateway stopped", failed=True)
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        tasks = tuple(self.audio_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
