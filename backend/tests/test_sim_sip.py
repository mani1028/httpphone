import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import httpx
import test_gateway as gateway

from httpphone.config import digest
from httpphone.providers import Providers
from httpphone.sim_sip import SimLine, SimSIP
from httpphone.webcall import Session
from httpphone.store import Store


def packet(kind, payload=b""):
    return bytes([kind]) + len(payload).to_bytes(2, "big") + payload


class LoopbackAgent:
    async def converse(self, line, context):
        while (data := await line.listen()) is not None:
            await line.say(data)


def seed_online_sim_bridge(store, workspace="studio"):
    """SimSIP.submit waits for handset bridge readiness before ARI originate."""
    now = time.time()
    with store.connection(True) as db:
        db.execute(
            """INSERT OR REPLACE INTO handsets
               (id, workspace, token_hash, name, last_seen, paired,
                channel_sms, channel_voice, channel_whatsapp,
                bridge_cellular_ready, bridge_detail)
               VALUES (?,?,?,?,?,1,1,1,1,1,?)""",
            ("sim-media-phone", workspace, digest("sim-media-token"), "SIM", now, "ready"),
        )


class MediaWriter:
    def __init__(self):
        self.output = asyncio.Queue()

    def write(self, data):
        self.output.put_nowait(data)

    async def drain(self):
        pass

    def close(self):
        pass


class SimSipMediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_large_caller_packet_and_short_agent_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            providers = Providers(Store(gateway.settings(str(Path(directory) / "audio.db"))))
            self.addAsyncCleanup(providers.close)
            bridge = SimSIP(providers, {})
            session = Session("test")
            session.line = SimLine()
            reader = asyncio.StreamReader()
            caller = b"\x34\x12" * 160 * 6
            reader.feed_data(packet(0x10, caller) + packet(0))
            await bridge.receive_audio(reader, session)
            self.assertEqual(session.line.inbound.qsize(), 6)
            self.assertEqual(await session.line.listen(), b"\x34\x12" * 480)
            writer = MediaWriter()
            sender = asyncio.create_task(bridge.send_audio(writer, session))
            try:
                await session.line.say(b"\x01\x01" * 240)
                audio = await asyncio.wait_for(writer.output.get(), 1)
                self.assertEqual(audio, packet(0x10, b"\x01\x01" * 80 + bytes(160)))
            finally:
                session.line.hang_up()
                await sender

    async def test_outbound_phone_media_and_agent_reply_use_the_same_call(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = gateway.settings(str(Path(directory) / "tests.db"), sim_sip_ari_port=8088,
                                        sim_sip_numbers=(gateway.PHONE,))
            store = Store(settings)
            store.initialize()
            store.consent("studio", gateway.PHONE, "voice", "test")
            seed_online_sim_bridge(store)
            calls = asyncio.Queue()

            def mock(request):
                if "/ari/endpoints/" in request.url.path:
                    return httpx.Response(200, json={"state": "online", "channel_ids": []})
                calls.put_nowait(request)
                return httpx.Response(204 if request.method == "DELETE" else 200)

            providers = Providers(store, transport=httpx.MockTransport(mock))
            sim = SimSIP(providers, {"echo": LoopbackAgent()})
            self.addAsyncCleanup(providers.close)
            self.addAsyncCleanup(sim.close)
            store.submit("studio", "voice", {"recipient": gateway.PHONE, "provider": "sim_sip", "agent": "echo", "ttl": 60}, "media-test")
            job = store.claim("voice")
            job_id = job["id"]
            await sim.submit(job)
            async with asyncio.timeout(3):
                originate = await calls.get()
                self.assertEqual(originate.method, "POST")
                self.assertEqual(originate.url.params["endpoint"], f"PJSIP/{gateway.PHONE}@httpphone-sim")
                self.assertEqual(json.loads(originate.content)["variables"]["HP_AUDIO_ID"], str(UUID(hex=job_id)))
                reader = asyncio.StreamReader()
                writer = MediaWriter()
                reader.feed_data(packet(1, UUID(hex=job_id).bytes))
                media_task = asyncio.create_task(sim.serve_audio(reader, writer))
                while job_id not in sim.calls:
                    await asyncio.sleep(0)
                monitor = sim.listen(job_id)
                first = asyncio.create_task(anext(monitor))
                await asyncio.sleep(0)
                pcm = b"\x0a\x03" * 160
                reader.feed_data(packet(0x10, pcm))
                self.assertEqual(await first, packet(0x10, pcm))
                self.assertEqual(await writer.output.get(), packet(0x10, pcm))
                self.assertEqual(await anext(monitor), packet(0x90, pcm))
                await monitor.aclose()
                reader.feed_data(packet(0))
                await media_task
                await sim.task
                self.assertEqual((await calls.get()).method, "DELETE")
                self.assertEqual(store.get(job_id)["status"], "completed")


class SimSipApiTests(unittest.TestCase):
    def test_custom_agent_is_available_only_on_the_authorized_sim_route(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        entry = Mock()
        entry.load.return_value = LoopbackAgent
        server = AsyncMock()
        server.close = lambda: None
        with patch("httpphone.sim_sip.entry_points", return_value=[entry]) as discover, patch(
            "httpphone.main.asyncio.start_server", return_value=server
        ), fixture.client(lambda _: httpx.Response(404), sim_sip_audio_port=9094, sim_sip_ari_port=8088,
                          sim_sip_numbers=(gateway.PHONE,), sim_agent_names=("local-agent",)) as client:
            discover.assert_called_once_with(group="httpphone.sim_agents", name="local-agent")
            status = client.get("/v1/status", headers=gateway.A).json()
            self.assertIn("local-agent", status["sim_agents"])
            self.assertNotIn("local-agent", status["web_agents"])
            self.assertNotIn("sim_agents", client.get("/v1/status", headers=gateway.B).json())
            fixture.allow(client, "voice")
            body = {"provider": "sim_sip", "recipient": gateway.PHONE, "agent": "local-agent"}
            self.assertEqual(fixture.queue(client, "/v1/calls", body, "agent-ok").status_code, 202)
            self.assertEqual(fixture.queue(client, "/v1/calls", {**body, "agent": "missing"}, "agent-bad").status_code, 422)

    def test_allowlist_idempotency_and_consent_precede_ari(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        requests = []

        def mock(request):
            requests.append(request)
            return httpx.Response(404)

        server = AsyncMock()
        server.close = lambda: None
        sim_env = dict(
            sim_sip_audio_port=9094,
            sim_sip_ari_port=8088,
            sim_sip_numbers=(gateway.PHONE,),
            sim_sip_pbx_host="127.0.0.1",
            sim_sip_sip_password="sim-test-sip-password",
        )
        with patch("httpphone.main.asyncio.start_server", return_value=server), fixture.client(
            mock, **sim_env,
        ) as client:
            self.assertEqual(client.get("/v1/sim-bridge", headers=gateway.B).status_code, 403)
            self.assertFalse(requests)
            check = client.get("/v1/sim-bridge", headers=gateway.A)
            self.assertEqual(check.status_code, 200)
            self.assertFalse(check.json()["available"])
            self.assertIn("httpphone-sim PJSIP", check.json()["message"])
            self.assertEqual([r.method for r in requests], ["GET"])
            requests.clear()
            body = {"provider": "sim_sip", "recipient": gateway.PHONE}
            disabled = fixture.queue(client, "/v1/calls", body, "other", gateway.B)
            self.assertEqual(disabled.status_code, 409)
            self.assertIn("SIM audio bridge is disabled", disabled.json()["detail"])
            self.assertEqual(fixture.queue(client, "/v1/calls", {**body, "recipient": "+12025550124"}, "deny").status_code, 403)
            refused = fixture.queue(client, "/v1/calls", body, "no-consent").json()
            fixture.wait(client, "voice", refused["id"], "cancelled")
            self.assertFalse(requests)
            fixture.allow(client, "voice")
            approved = fixture.queue(client, "/v1/calls", body, "approved").json()
            self.assertEqual(fixture.queue(client, "/v1/calls", body, "approved").json()["id"], approved["id"])
            fixture.wait(client, "voice", approved["id"], "failed")
            self.assertEqual([(r.method, r.url.path) for r in requests], [("GET", "/ari/endpoints/PJSIP/httpphone-sim")])
