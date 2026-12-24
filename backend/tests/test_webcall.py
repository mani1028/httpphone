"""Web calls: single-use signed links, the audio WebSocket, limits, agents and the lifecycle of the job."""

import asyncio
import base64
import json
import pathlib
import sqlite3
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

from starlette.websockets import WebSocketDisconnect

import test_gateway as suite
from httpphone import voiceagents, webcall
from httpphone.voiceagents import FRAME_BYTES, SAMPLE_RATE, CallContext, EchoAgent, Line, RealtimeAgent, tone

NUMBER = "+919876543210"
ORIGIN = {"origin": "http://testserver"}
SILENCE = bytes(SAMPLE_RATE * 2 // 10)  # 100 ms


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class Base(unittest.TestCase):
    def setUp(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture
        self.addCleanup(fixture.doCleanups)
        patcher = mock.patch.object(webcall, "IDLE_SECONDS", 3)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self, **overrides):
        return self.fixture.client(**overrides)

    def place(self, client, key="web-1", auth=suite.A, **extra):
        body = {"recipient": NUMBER, "provider": "web", **extra}
        return client.post("/v1/calls", headers={**auth, "Idempotency-Key": key}, json=body)

    def ring(self, client, key="web-1", **extra):
        response = self.place(client, key, **extra)
        self.assertEqual(response.status_code, 202, response.text)
        job = response.json()
        self.fixture.wait(client, "voice", job["id"], "ringing")
        return job, job["join_url"].split("/call/")[1]

    def status(self, client, job_id):
        return client.get(f"/v1/activity/voice/{job_id}", headers=suite.A).json()

    def eventually(self, client, job_id, expected, seconds=5):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            current = self.status(client, job_id)
            if current["status"] == expected:
                return current
            time.sleep(.05)
        self.fail(f"call stayed {self.status(client, job_id)['status']}, expected {expected}")

    @staticmethod
    def drain(ws, until, limit=400):
        """Read the call until `until(audio_bytes, notes, events)` is true or the call ends."""
        audio, notes, events = 0, [], []
        for _ in range(limit):
            message = ws.receive()
            if message["type"] != "websocket.send":
                break
            if message.get("bytes") is not None:
                audio += len(message["bytes"])
            else:
                event = json.loads(message["text"])
                events.append(event)
                if event["type"] == "note":
                    notes.append(event)
            if until(audio, notes, events):
                break
        return audio, notes, events

    def join(self, client, token):
        return client.websocket_connect(f"/call/{token}/audio", headers=ORIGIN)

    def rows(self, sql, *args):
        with sqlite3.connect(self.fixture.db) as db:
            return db.execute(sql, args).fetchall()


class CallFlowTests(Base):
    def test_a_developer_places_a_call_joins_it_and_the_agent_answers_in_both_directions(self):
        with self.client() as client:
            response = self.place(client)
            self.assertEqual(response.status_code, 202)
            job = response.json()
            self.assertEqual(job["provider"], "web")
            self.assertTrue(job["join_url"].startswith("http://testserver/call/" + job["id"] + "."))
            self.fixture.wait(client, "voice", job["id"], "ringing")
            token = job["join_url"].split("/call/")[1]

            page = client.get(f"/call/{token}")
            self.assertEqual(page.status_code, 200)
            self.assertIn("microphone=(self)", page.headers["permissions-policy"])
            self.assertIn("script-src 'self'", page.headers["content-security-policy"])
            self.assertEqual(page.headers["cache-control"], "no-store")
            state = client.get(f"/call/{token}/state").json()
            self.assertEqual((state["state"], state["agent"], state["sample_rate"]), ("waiting", "echo", 24000))

            with self.join(client, token) as ws:
                ready = ws.receive_json()
                self.assertEqual((ready["type"], ready["agent"], ready["sample_rate"]), ("ready", "echo", 24000))
                self.assertEqual(self.status(client, job["id"])["status"], "answered")
                # Downlink: the agent speaks first (a chirp) without the caller sending anything.
                audio, _, _ = self.drain(ws, lambda a, n, e: a >= 13000)
                self.assertGreaterEqual(audio, 13000)
                # Uplink: 0.8 s of speech then silence; the agent repeats it back.
                speech = tone(300, 800, level=.5)
                for start in range(0, len(speech), 1920):
                    ws.send_bytes(speech[start:start + 1920])
                for _ in range(8):
                    ws.send_bytes(SILENCE)
                echoed, notes, _ = self.drain(ws, lambda a, n, e: any(x["who"] == "you" for x in n))
                more, _, _ = self.drain(ws, lambda a, n, e: a >= 36000)
                self.assertGreaterEqual(echoed + more, 36000, "the caller's 0.8 s should come back")
                self.assertTrue(any("spoke for" in note["text"] for note in notes))
                ws.send_text(json.dumps({"type": "hangup"}))
                self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
            done = self.eventually(client, job["id"], "completed")
            self.assertEqual(done["events"][-1]["detail"], "The caller hung up")
            self.assertNotIn("join_url", done)  # a finished call no longer exposes its link

    def test_the_link_works_exactly_once(self):
        with self.client() as client:
            job, token = self.ring(client)
            with self.join(client, token) as first:
                self.assertEqual(first.receive_json()["type"], "ready")
                with self.join(client, token) as second:
                    refused = second.receive_json()
                    self.assertEqual(refused["type"], "ended")
                    self.assertIn("already", refused["reason"])
                first.send_text(json.dumps({"type": "hangup"}))
            self.eventually(client, job["id"], "completed")
            with self.join(client, token) as third:  # replay after the call
                self.assertEqual(third.receive_json()["type"], "ended")
            self.assertEqual(client.get(f"/call/{token}/state").json()["state"], "ended")

    def test_simultaneous_joins_admit_only_one_caller(self):
        with self.client() as client:
            job, token = self.ring(client)
            outcomes = []

            def attempt():
                try:
                    with self.join(client, token) as ws:
                        outcomes.append(ws.receive_json()["type"])
                        time.sleep(.3)
                except WebSocketDisconnect:
                    outcomes.append("refused")

            threads = [threading.Thread(target=attempt) for _ in range(4)]
            [thread.start() for thread in threads]
            [thread.join(10) for thread in threads]
            self.assertEqual(outcomes.count("ready"), 1, outcomes)
            self.assertEqual(len(outcomes), 4)

    def test_hanging_up_through_the_api_ends_a_live_call(self):
        with self.client() as client:
            job, token = self.ring(client)
            with self.join(client, token) as ws:
                ws.receive_json()
                ended = client.post(f"/v1/calls/{job['id']}/end", headers=suite.A)
                self.assertEqual(ended.status_code, 202)
                _, _, events = self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
                self.assertEqual([e for e in events if e["type"] == "ended"][0]["reason"], "Ended by API")
            self.assertEqual(self.eventually(client, job["id"], "completed")["events"][-1]["detail"], "Ended by API")

    def test_ending_a_call_nobody_joined_fails_it_and_kills_the_link(self):
        with self.client() as client:
            job, token = self.ring(client)
            self.assertEqual(client.post(f"/v1/calls/{job['id']}/end", headers=suite.A).status_code, 202)
            self.assertEqual(self.status(client, job["id"])["status"], "failed")
            with self.join(client, token) as ws:
                self.assertEqual(ws.receive_json()["type"], "ended")
            self.assertEqual(client.post(f"/v1/calls/{job['id']}/end", headers=suite.A).status_code, 409)

    def test_an_expired_unopened_link_fails_the_call_and_cannot_be_joined(self):
        with self.client() as client:
            job, token = self.ring(client)
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("UPDATE jobs SET expires=? WHERE id=?", (time.time() - 1, job["id"]))
            with self.join(client, token) as ws:
                self.assertEqual(ws.receive_json()["type"], "ended")
            self.assertEqual(self.eventually(client, job["id"], "failed")["events"][-1]["detail"],
                             "Nobody joined before the call link expired")

    def test_a_call_whose_session_died_with_the_process_is_closed(self):
        with self.client() as client:
            job, token = self.ring(client)
            self.assertTrue(client.app.state.store.web_call_join(job["id"]))  # joined, but no live session exists
            with sqlite3.connect(self.fixture.db) as db:
                db.execute("UPDATE jobs SET updated=? WHERE id=?", (time.time() - 60, job["id"]))
            store = client.app.state.store
            live = client.app.state.web_calls.active
            live[job["id"]] = webcall.Session(job["id"])  # a live session in this process keeps its call open
            store.sweep_web_calls(set(live))
            time.sleep(.2)
            self.assertEqual(self.status(client, job["id"])["status"], "answered")
            del live[job["id"]]
            store.sweep_web_calls(set(live))
            current = self.status(client, job["id"])
            self.assertEqual(current["status"], "failed")
            self.assertIn("interrupted", current["events"][-1]["detail"])

    def test_the_call_ends_at_the_time_limit(self):
        with self.client(web_call_seconds=1) as client:
            job, token = self.ring(client)
            with self.join(client, token) as ws:
                ws.receive_json()
                started = time.monotonic()
                _, _, events = self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
                self.assertLess(time.monotonic() - started, 3)
                self.assertEqual([e for e in events if e["type"] == "ended"][0]["reason"], "Time limit reached")
            self.assertEqual(self.eventually(client, job["id"], "completed")["events"][-1]["detail"], "Time limit reached")

    def test_a_silent_connection_is_dropped(self):
        with self.client() as client:
            job, token = self.ring(client)
            with self.join(client, token) as ws:
                ws.receive_json()
                _, _, events = self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
                self.assertIn("went quiet", [e for e in events if e["type"] == "ended"][0]["reason"])
            self.eventually(client, job["id"], "completed")


class LinkSecurityTests(Base):
    def test_forged_malformed_and_foreign_tokens_are_refused_everywhere(self):
        with self.client() as client:
            job, token = self.ring(client)
            job_id = token.split(".")[0]
            for bad in (job_id + ".AAAA", job_id, "x." + token.split(".")[1], token[:-2] + "zz", "../" + token,
                        "0" * 32 + "." + token.split(".")[1]):
                self.assertEqual(client.get(f"/call/{bad}/state").status_code, 404, bad)
                self.assertEqual(client.get(f"/call/{bad}").status_code, 404, bad)
            for bad in ("nope", job_id + ".AAAA"):
                with self.assertRaises(WebSocketDisconnect):
                    with self.join(client, bad):
                        pass
            self.assertEqual(self.status(client, job["id"])["status"], "ringing", "forgeries must not consume the link")

    def test_repeated_bad_links_are_rate_limited(self):
        with self.client() as client:
            job, token = self.ring(client)
            codes = [client.get(f"/call/{token[:-1]}x/state").status_code for _ in range(24)]
            self.assertIn(429, codes)

    def test_a_websocket_from_another_site_is_refused(self):
        with self.client() as client:
            job, token = self.ring(client)
            for headers in ({}, {"origin": "https://evil.example"}, {"origin": "http://testserver.evil.example"}):
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect(f"/call/{token}/audio", headers=headers):
                        pass
            self.assertEqual(self.status(client, job["id"])["status"], "ringing")

    def test_https_is_required_when_the_gateway_requires_it(self):
        secure = {"X-Forwarded-Proto": "https"}
        with self.client(require_https=True, trust_proxy=1) as client:
            response = client.post("/v1/calls", headers={**suite.A, **secure, "Idempotency-Key": "tls-1"},
                                   json={"recipient": NUMBER, "provider": "web"})
            job = response.json()
            self.assertTrue(job["join_url"].startswith("https://"))
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if client.get(f"/v1/activity/voice/{job['id']}", headers={**suite.A, **secure}).json()["status"] == "ringing":
                    break
                time.sleep(.05)
            token = job["join_url"].split("/call/")[1]
            with self.assertRaises(WebSocketDisconnect):  # plain ws:// with no TLS in front
                with client.websocket_connect(f"/call/{token}/audio", headers=ORIGIN):
                    pass
            with client.websocket_connect(f"/call/{token}/audio", headers={**ORIGIN, **secure}) as ws:
                self.assertEqual(ws.receive_json()["type"], "ready")
                ws.send_text(json.dumps({"type": "hangup"}))

    def test_read_only_keys_never_see_the_join_link_but_dispatch_keys_do(self):
        with self.client() as client:
            read = client.post("/v1/api-keys", headers=suite.A, json={"name": "dash", "scope": "read"}).json()["token"]
            dispatch = client.post("/v1/api-keys", headers=suite.A, json={"name": "app", "scope": "dispatch"}).json()["token"]
            job, token = self.ring(client)
            self.assertIn("join_url", client.get(f"/v1/activity/voice/{job['id']}", headers=bearer(dispatch)).json())
            as_reader = client.get(f"/v1/activity/voice/{job['id']}", headers=bearer(read))
            self.assertEqual(as_reader.status_code, 200)
            self.assertNotIn("join_url", as_reader.json())
            self.assertNotIn(token, as_reader.text)
            listed = client.get("/v1/activity/voice", headers=bearer(read)).text
            self.assertNotIn(token, listed)
            self.assertEqual(client.post(f"/v1/calls/{job['id']}/end", headers=bearer(read)).status_code, 403)

    def test_another_workspace_cannot_see_or_end_the_call(self):
        with self.client() as client:
            job, token = self.ring(client)
            self.assertEqual(client.get(f"/v1/activity/voice/{job['id']}", headers=suite.B).status_code, 404)
            self.assertEqual(client.post(f"/v1/calls/{job['id']}/end", headers=suite.B).status_code, 404)
            self.assertEqual(self.status(client, job["id"])["status"], "ringing")

    def test_unauthenticated_callers_cannot_place_calls(self):
        with self.client() as client:
            self.assertEqual(client.post("/v1/calls", headers={"Idempotency-Key": "anon"},
                                         json={"recipient": NUMBER, "provider": "web"}).status_code, 401)

    def test_the_token_is_not_stored_and_survives_a_restart(self):
        with self.client() as client:
            job, token = self.ring(client)
            mac = token.split(".")[1]
        dump = b"".join(path.read_bytes() for path in pathlib.Path(self.fixture.db).parent.iterdir()
                        if path.name.startswith("gateway.sqlite3") and not path.name.endswith(".lock"))
        self.assertNotIn(mac.encode(), dump)
        with self.client() as again:  # same database, new process: the same link still resolves
            self.assertEqual(again.get(f"/call/{token}/state").status_code, 200)


class LimitTests(Base):
    def test_only_the_configured_number_of_calls_run_at_once(self):
        with self.client(web_call_max=1) as client:
            first, first_token = self.ring(client, "cap-1")
            second, second_token = self.ring(client, "cap-2")
            with self.join(client, first_token) as one:
                self.assertEqual(one.receive_json()["type"], "ready")
                with self.join(client, second_token) as two:
                    refused = two.receive_json()
                    self.assertEqual((refused["type"], refused["reason"]), ("ended", "busy"))
                self.assertEqual(self.status(client, second["id"])["status"], "ringing", "a full gateway must not burn the link")
                one.send_text(json.dumps({"type": "hangup"}))
            self.eventually(client, first["id"], "completed")
            with self.join(client, second_token) as retry:  # capacity is back, the same link now works
                self.assertEqual(retry.receive_json()["type"], "ready")
                retry.send_text(json.dumps({"type": "hangup"}))

    def test_an_oversized_frame_ends_the_call_as_a_failure(self):
        with self.client() as client:
            job, token = self.ring(client)
            with self.join(client, token) as ws:
                ws.receive_json()
                ws.send_bytes(bytes(webcall.MAX_FRAME_BYTES + 2))
                self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
            self.assertEqual(self.eventually(client, job["id"], "failed")["events"][-1]["detail"],
                             "An audio frame was too large")

    def test_audio_faster_than_twice_real_time_ends_the_call(self):
        with self.client() as client:
            job, token = self.ring(client)
            with self.join(client, token) as ws:
                ws.receive_json()
                for _ in range(60):  # 6 s of audio in an instant
                    ws.send_bytes(bytes(9600))
                self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
            self.eventually(client, job["id"], "failed")

    def test_a_crashing_agent_fails_that_call_only(self):
        class Broken:
            async def converse(self, line, context):
                raise RuntimeError("boom")

        with self.client() as client:
            client.app.state.web_calls.agents["echo"] = Broken()
            job, token = self.ring(client)
            with self.join(client, token) as ws:
                ws.receive_json()
                self.drain(ws, lambda a, n, e: any(x["type"] == "ended" for x in e))
            self.assertEqual(self.eventually(client, job["id"], "failed")["events"][-1]["detail"], "The voice agent failed")
            client.app.state.web_calls.agents["echo"] = EchoAgent()
            second, second_token = self.ring(client, "after-crash")  # the gateway is unaffected
            self.assertEqual(self.status(client, second["id"])["status"], "ringing")


class RequestValidationTests(Base):
    def test_agents_are_validated_and_text_is_not_allowed(self):
        with self.client() as client:
            self.assertEqual(self.place(client, "v1", text="hello").status_code, 422)
            self.assertEqual(self.place(client, "v2", agent="assistant").status_code, 422)  # no AI key configured
            self.assertEqual(self.place(client, "v3", agent="nobody").status_code, 422)
            self.assertEqual(self.place(client, "v4", agent="../etc").status_code, 422)
            self.assertEqual(client.post("/v1/calls", headers={**suite.A, "Idempotency-Key": "v5"},
                                         json={"recipient": NUMBER, "provider": "simulator", "invite": True}).status_code, 422)
            ok = self.place(client, "v6")
            self.assertEqual(ok.status_code, 202)
            self.assertEqual(self.rows("SELECT agent FROM jobs WHERE id=?", ok.json()["id"]), [("echo",)])

    def test_the_assistant_agent_exists_only_when_a_key_is_configured(self):
        with self.client(voice_ai_key="sk-test-not-real") as client:
            self.assertEqual(
                client.get("/v1/status", headers=suite.A).json()["web_agents"],
                ["echo", "welcome", "portal_support", "assistant"],
            )
            response = self.place(client, "ai")
            self.assertEqual(self.rows("SELECT agent FROM jobs WHERE id=?", response.json()["id"]), [("assistant",)])
        with self.client() as client:
            self.assertEqual(
                client.get("/v1/status", headers=suite.A).json()["web_agents"],
                ["echo", "welcome", "portal_support"],
            )
            self.assertNotIn("sk-test", client.get("/v1/status", headers=suite.A).text)

    def test_web_calls_can_be_switched_off(self):
        with self.client(web_calls=False) as client:
            self.assertEqual(self.place(client).status_code, 409)

    def test_a_paused_voice_service_blocks_web_calls(self):
        with self.client() as client:
            client.put("/v1/settings", headers=suite.A, json={"sms": True, "voice": False})
            self.assertEqual(self.place(client).status_code, 409)

    def test_replaying_a_request_returns_the_same_call_and_link(self):
        with self.client() as client:
            first = self.place(client, "same").json()
            second = self.place(client, "same").json()
            self.assertEqual((first["id"], first["join_url"]), (second["id"], second["join_url"]))
            self.assertEqual(self.place(client, "same", ttl=120).status_code, 409)


class InvitationTests(Base):
    def pair(self, client):
        code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
        return bearer(client.post("/v1/handset/pair", json={"code": code, "name": "Phone"}).json()["token"])

    def consent(self, client, number=NUMBER):
        for channel in ("sms", "voice"):
            client.put("/v1/consent", headers=suite.A, json={"recipient": number, "channel": channel, "evidence": "form"})

    def test_inviting_needs_a_paired_phone_and_a_public_address(self):
        with self.client(public_url="") as client:
            self.assertEqual(self.place(client, "i1", invite=True).status_code, 409)
        with self.client(public_url="https://gw.example.com") as client:
            self.assertEqual(self.place(client, "i2", invite=True).status_code, 409)  # no phone paired yet

    def test_an_invited_call_queues_one_sms_with_the_link_for_the_paired_phone(self):
        with self.client(public_url="https://gw.example.com") as client:
            phone = self.pair(client)
            self.consent(client)
            job, token = self.ring(client, "inv", invite=True)
            self.assertTrue(job["join_url"].startswith("https://gw.example.com/call/"))
            rows = self.rows("SELECT provider,channel,recipient,status FROM jobs WHERE idem=?", f"web-invite:{job['id']}")
            self.assertEqual(rows, [("handset", "sms", NUMBER, "queued")])
            pulled = client.post("/v1/handset/pull", headers=phone, json={"channels": ["sms"]}).json()
            text = json.dumps(pulled)
            self.assertIn(f"https://gw.example.com/call/{token}", text)
            self.assertEqual(self.rows("SELECT count(*) FROM jobs WHERE idem LIKE 'web-invite:%'"), [(1,)])

    def test_an_invitation_without_recorded_consent_is_not_sent(self):
        with self.client(public_url="https://gw.example.com") as client:
            self.pair(client)
            response = self.place(client, "noc", invite=True)
            self.assertEqual(response.status_code, 202)
            job = response.json()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and self.status(client, job["id"])["status"] != "cancelled":
                time.sleep(.05)
            current = self.status(client, job["id"])
            self.assertEqual(current["status"], "cancelled")
            self.assertEqual(current["events"][-1]["detail"], "Recipient consent is not recorded")
            self.assertEqual(self.rows("SELECT count(*) FROM jobs WHERE idem LIKE 'web-invite:%'"), [(0,)])

    def test_a_test_call_without_an_invitation_needs_no_consent(self):
        with self.client() as client:
            job, _ = self.ring(client)
            self.assertEqual(self.status(client, job["id"])["status"], "ringing")


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.context = CallContext("a" * 32, "studio", "echo", 60)

    async def test_the_echo_agent_repeats_speech_and_ignores_silence(self):
        line = Line()
        task = asyncio.create_task(EchoAgent().converse(line, self.context))
        greeting = await asyncio.wait_for(line.outbound.get(), 2)
        self.assertEqual(greeting[0], "audio")
        self.assertEqual((await line.outbound.get())[0], "note")
        for _ in range(60):
            line.caller_audio(bytes(FRAME_BYTES))  # 1.2 s of silence
        speech = tone(250, 600, level=.5)
        for start in range(0, len(speech), FRAME_BYTES):
            line.caller_audio(speech[start:start + FRAME_BYTES])
        for _ in range(40):
            line.caller_audio(bytes(FRAME_BYTES))
        kinds = [(await asyncio.wait_for(line.outbound.get(), 2))[0] for _ in range(2)]
        self.assertEqual(kinds, ["note", "audio"])
        self.assertTrue(line.outbound.empty())
        line.hang_up()
        await asyncio.wait_for(task, 2)

    async def test_line_drops_old_caller_audio_instead_of_growing_without_bound(self):
        line = Line()
        for index in range(voiceagents.MAX_QUEUED_CHUNKS * 3):
            line.caller_audio(index.to_bytes(4, "big"))
        self.assertEqual(line.inbound.qsize(), voiceagents.MAX_QUEUED_CHUNKS)
        self.assertEqual((await line.listen()), (voiceagents.MAX_QUEUED_CHUNKS * 2).to_bytes(4, "big"))

    async def test_interrupt_flushes_pending_agent_audio_and_tells_the_player(self):
        line = Line()
        await line.say(b"\x00\x00" * 10)
        await line.say(b"\x00\x00" * 10)
        await line.interrupt()
        self.assertEqual(line.outbound.get_nowait(), ("clear", None))
        self.assertTrue(line.outbound.empty())

    async def test_the_realtime_agent_speaks_the_model_protocol_and_handles_interruption(self):
        from websockets.asyncio.server import serve
        received = []
        heard = asyncio.Event()
        sent_delta = base64.b64encode(b"\x01\x00" * 2400).decode()

        async def model(connection):
            async for raw in connection:
                event = json.loads(raw)
                received.append(event)
                if event["type"] == "response.create":
                    await connection.send(json.dumps({"type": "response.output_audio.delta", "item_id": "item_9", "delta": sent_delta}))
                    await heard.wait()  # the caller's side has played it; now the person talks over the agent
                    await connection.send(json.dumps({"type": "input_audio_buffer.speech_started"}))
                    await connection.send(json.dumps({"type": "error", "error": {"code": "demo", "message": "secret detail"}}))

        settings = replace(suite.settings(":memory:"), voice_ai_key="sk-test", voice_instructions="Be brief.")
        async with serve(model, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            agent = RealtimeAgent(settings, url=f"ws://127.0.0.1:{port}", headers={})
            line = Line()
            task = asyncio.create_task(agent.converse(line, self.context))
            line.caller_audio(b"\x02\x00" * 480)
            seen = []
            while not any(item and item[0] == "audio" for item in seen):
                seen.append(await asyncio.wait_for(line.outbound.get(), 3))
            heard.set()
            while not any(item and item[0] == "note" and "error" in item[1]["text"] for item in seen):
                seen.append(await asyncio.wait_for(line.outbound.get(), 3))
            self.assertIn("audio", [item[0] for item in seen if item])
            self.assertIn("clear", [item[0] for item in seen if item], "speech_started must flush the player")
            line.hang_up()
            await asyncio.wait_for(task, 3)
        types = [event["type"] for event in received]
        self.assertEqual(types[:2], ["session.update", "response.create"])
        update = received[0]["session"]
        self.assertEqual(update["audio"]["input"]["format"], {"type": "audio/pcm", "rate": 24000})
        self.assertEqual(update["instructions"], "Be brief.")
        self.assertIn("input_audio_buffer.append", types)
        truncate = next(event for event in received if event["type"] == "conversation.item.truncate")
        self.assertEqual((truncate["item_id"], truncate["content_index"]), ("item_9", 0))
        self.assertLessEqual(truncate["audio_end_ms"], 100)
        self.assertNotIn("secret detail", json.dumps([item[1] for item in seen if item and item[0] == "note"]))

    async def test_an_unreachable_model_ends_the_agent_politely(self):
        settings = replace(suite.settings(":memory:"), voice_ai_key="sk-test")
        agent = RealtimeAgent(settings, url="ws://127.0.0.1:9", headers={})
        line = Line()
        await asyncio.wait_for(agent.converse(line, self.context), 15)
        item = await line.outbound.get()
        self.assertEqual(item[0], "note")
        self.assertIn("could not be reached", item[1]["text"])

    async def test_the_api_key_never_reaches_the_browser_side_line(self):
        settings = replace(suite.settings(":memory:"), voice_ai_key="sk-test-secret")
        agent = RealtimeAgent(settings)
        self.assertEqual(agent.headers, {"Authorization": "Bearer sk-test-secret"})
        self.assertNotIn("sk-test-secret", json.dumps(agent.session_update()))
        self.assertNotIn("sk-test-secret", agent.url)


if __name__ == "__main__":
    unittest.main()
