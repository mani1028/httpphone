import asyncio
import unittest
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import test_gateway as gateway

from httpphone.call_audio import CallAudio, read_frame


def frame(kind, payload=b""):
    return bytes([kind]) + len(payload).to_bytes(2, "big") + payload


class CallAudioTests(unittest.IsolatedAsyncioTestCase):
    async def test_relay_copies_both_sides_and_passes_control_frames(self):
        call = uuid4()
        from_caller = frame(0x10, b"\x01\x02")
        from_agent = frame(0x10, b"\x03\x04")
        dtmf = frame(0x03, b"2")
        hangup = frame(0x00)
        runtime_done = asyncio.get_running_loop().create_future()

        async def runtime(reader, writer):
            try:
                observed = [b"".join(await read_frame(reader)) for _ in range(3)]
                writer.write(from_agent)
                await writer.drain()
                observed.append(b"".join(await read_frame(reader)))
                runtime_done.set_result(observed)
            except Exception as error:
                runtime_done.set_exception(error)
            finally:
                writer.close()

        upstream = await asyncio.start_server(runtime, "127.0.0.1", 0)
        relay = CallAudio(upstream.sockets[0].getsockname()[1])
        self.addAsyncCleanup(relay.close)
        server = await asyncio.start_server(relay.relay, "127.0.0.1", 0)
        async with upstream, server:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
            async with asyncio.timeout(3):
                try:
                    handshake = frame(0x01, call.bytes)
                    writer.write(handshake)
                    while call.hex not in relay.calls:
                        await asyncio.sleep(0)
                    subscription = relay.listen(call.hex)
                    async with _listen_to(subscription) as audio:
                        writer.write(from_caller + dtmf)
                        self.assertEqual(await audio, from_caller)
                        self.assertEqual(b"".join(await read_frame(reader)), from_agent)
                        self.assertEqual(await anext(subscription), frame(0x90, b"\x03\x04"))
                    writer.write(hangup)
                    self.assertEqual(await runtime_done, [handshake, from_caller, dtmf, hangup])
                finally:
                    writer.close()
                    await writer.wait_closed()


class CallMonitorTests(unittest.TestCase):
    def test_stream_requires_admin_and_matching_workspace(self):
        fixture = gateway.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)

        def mock(request):
            return httpx.Response(403)

        with fixture.client(mock, bluetooth_ai_port=8000, bluetooth_ai_secret="test-secret-012345678901234567890") as client:
            fixture.allow(client, "voice")
            queued = fixture.queue(client, "/v1/calls", {"recipient": gateway.PHONE, "provider": "bluetooth"}, "audio")
            self.assertEqual(queued.status_code, 202, queued.text)
            job = queued.json()["id"]
            path = f"/v1/calls/{job}/audio"
            relay = CallAudio(0)
            client.app.state.call_audio = relay
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.get(path, headers=gateway.B).status_code, 404)
            response = client.post("/v1/api-keys", headers=gateway.A, json={"name": "Reader", "scope": "read"})
            key = response.json()["token"]
            self.assertEqual(client.get(path, headers={"Authorization": f"Bearer {key}"}).status_code, 403)
            self.assertEqual(client.get(path, headers=gateway.A).status_code, 409)

            packet = frame(0x10, b"\x01\x02")

            async def sample_audio(job_id):
                self.assertEqual(job_id, job)
                yield packet

            relay.calls[job] = set()
            relay.listen = sample_audio
            response = client.get(path, headers=gateway.A)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, packet)
            self.assertEqual(response.headers["X-Accel-Buffering"], "no")
            self.assertEqual(response.headers["Cache-Control"], "no-store")


@asynccontextmanager
async def _listen_to(subscription):
    pending = asyncio.create_task(anext(subscription))
    await asyncio.sleep(0)
    try:
        yield pending
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await subscription.aclose()
