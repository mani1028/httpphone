"""Several Android phones paired to one workspace: adding, routing, removing, pacing and database migration."""

import sqlite3
import unittest

import test_gateway as suite
from httpphone import handset


class MultiPhoneTests(unittest.TestCase):
    def setUp(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.fixture = fixture
        self.addCleanup(fixture.doCleanups)

    def pair(self, client, name="Phone"):
        code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
        response = client.post("/v1/handset/pair", json={"code": code, "name": name})
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def phones(self, client):
        return {phone["name"]: phone["id"] for phone in client.get("/v1/handset", headers=suite.A).json()["phones"]}

    def queue_sms(self, client, key, device=None):
        payload = {**suite.SMS, "provider": "handset", "device": device}
        return self.fixture.queue(client, "/v1/messages", payload, key)

    def pull(self, client, auth):
        return client.post("/v1/handset/pull", headers=auth).json()

    def test_pairing_code_can_preset_channels_on_the_new_phone(self):
        with self.fixture.client() as client:
            code = client.post(
                "/v1/handset/pairing-code", headers=suite.A,
                json={"sms": True, "voice": False, "whatsapp": False},
            ).json()["code"]
            auth = {"Authorization": "Bearer " + client.post(
                "/v1/handset/pair", json={"code": code, "name": "SMS only"},
            ).json()["token"]}
            device_id = self.phones(client)["SMS only"]
            detail = client.get(f"/v1/handset/{device_id}", headers=suite.A).json()
            self.assertTrue(detail["channels"]["sms"])
            self.assertFalse(detail["channels"]["voice"])
            self.fixture.allow(client, "sms")
            job = self.queue_sms(client, "k-sms-only", device=device_id).json()["id"]
            self.assertEqual(self.pull(client, auth)["job"]["id"], job)
            self.fixture.allow(client, "voice")
            client.post("/v1/calls", headers=suite.A, json={
                "recipient": suite.PHONE, "provider": "handset", "device": device_id,
            }, params={"Idempotency-Key": "k-no-voice"})
            self.assertIsNone(self.pull(client, auth)["job"])

    def test_phone_can_narrow_pairing_code_but_cannot_expand_it(self):
        with self.fixture.client() as client:
            code = client.post("/v1/handset/pairing-code", headers=suite.A, json={
                "sms": True, "voice": True, "whatsapp": False,
            }).raise_for_status().json()["code"]
            payload = {"code": code, "name": "SMS-only phone"}
            for selection in ([], ["whatsapp"], ["other"]):
                with self.subTest(selection=selection):
                    self.assertEqual(client.post("/v1/handset/pair", json={
                        **payload, "channels": selection,
                    }).status_code, 422)
            pair = client.post("/v1/handset/pair", json={
                **payload, "channels": ["sms", "whatsapp"],
            }).raise_for_status().json()
            self.assertEqual(pair["enabled_channels"], ["sms"])
            device = self.phones(client)["SMS-only phone"]
            auth = {"Authorization": "Bearer " + pair["token"]}
            self.assertEqual(self.pull(client, auth)["enabled_channels"], ["sms"])
            status = client.get("/v1/handset", headers=suite.A).json()["phones"][0]
            self.assertEqual(status["channels"], {"sms": True, "voice": False, "whatsapp": False})

            path = f"/v1/handset/{device}/channels"
            edit = {"sms": False, "voice": True, "whatsapp": False}
            self.assertEqual(client.put(path, headers=suite.B, json=edit).status_code, 404)
            self.assertEqual(client.put(path, headers=auth, json=edit).status_code, 401)
            client.put(path, headers=suite.A, json=edit).raise_for_status()
            self.assertEqual(self.pull(client, auth)["enabled_channels"], ["voice"])
            roster = client.post("/v1/handset/phones", headers=auth).raise_for_status().json()
            self.assertEqual(roster["enabled_channels"], ["voice"])

    def test_voice_only_phone_does_not_reduce_sms_share(self):
        with self.fixture.client() as client:
            sms = self.pair(client, "SMS sender")
            voice = self.pair(client, "Voice only")
            device = self.phones(client)["Voice only"]
            client.put(f"/v1/handset/{device}/channels", headers=suite.A, json={
                "sms": False, "voice": True, "whatsapp": False,
            }).raise_for_status()
            self.pull(client, voice)
            polled = self.pull(client, sms)
            self.assertEqual(polled["sms_per_minute"], min(polled["limit_per_minute"], handset.SMS_PHONE_CEILING))
            roster = client.post("/v1/handset/phones", headers=sms).raise_for_status().json()
            self.assertEqual(roster["sms_per_minute"], polled["sms_per_minute"])

    def test_paused_workspace_service_cannot_be_selected_at_pairing(self):
        with self.fixture.client() as client:
            code = client.post("/v1/handset/pairing-code", headers=suite.A).raise_for_status().json()["code"]
            client.put("/v1/settings", headers=suite.A, json={
                "sms": False, "voice": True, "whatsapp": False,
            }).raise_for_status()
            payload = {"code": code, "name": "Voice phone"}
            self.assertEqual(client.post("/v1/handset/pair", json={
                **payload, "channels": ["sms"],
            }).status_code, 422)
            pair = client.post("/v1/handset/pair", json={
                **payload, "channels": ["voice"],
            }).raise_for_status().json()
            self.assertEqual(pair["enabled_channels"], ["voice"])

    def test_inbound_sms_requires_sms_on_both_phone_and_workspace(self):
        with self.fixture.client() as client:
            auth = self.pair(client, "Desk")
            other = self.pair(client, "Office")
            device = self.phones(client)["Desk"]
            event = {"id": "only-enabled-inbound", "sender": "+12025550199", "message": "Test"}
            path = "/v1/handset/inbound"
            client.put(f"/v1/handset/{device}/channels", headers=suite.A, json={
                "sms": False, "voice": True, "whatsapp": False,
            }).raise_for_status()
            self.assertEqual(client.post(path, headers=auth, json=event).status_code, 403)
            client.put("/v1/settings", headers=suite.A, json={
                "sms": False, "voice": True, "whatsapp": True,
            }).raise_for_status()
            self.assertEqual(client.post(path, headers=other, json=event).status_code, 403)
            self.assertEqual(client.get("/v1/inbox/events", headers=suite.A).json(), [])
            client.put("/v1/settings", headers=suite.A, json={
                "sms": True, "voice": True, "whatsapp": True,
            }).raise_for_status()
            self.assertEqual(client.post(path, headers=other, json=event).status_code, 204)

    def test_handset_activity_lists_only_that_phones_assigned_messages(self):
        with self.fixture.client() as client:
            office = self.pair(client, "Office")
            desk = self.pair(client, "Desk")
            ids = self.phones(client)
            self.fixture.allow(client, "sms")
            job_office = self.queue_sms(client, "history-office", device=ids["Office"]).raise_for_status().json()["id"]
            job_desk = self.queue_sms(client, "history-desk", device=ids["Desk"]).raise_for_status().json()["id"]
            job_unassigned = self.queue_sms(client, "history-free").raise_for_status().json()["id"]
            for auth, job in ((office, job_office), (desk, job_desk)):
                history = client.post("/v1/handset/activity", headers=auth, json={
                    "channel": "sms",
                }).raise_for_status().json()
                self.assertEqual([item["id"] for item in history["items"]], [job])
            self.assertEqual(self.pull(client, office)["job"]["id"], job_office)
            self.assertEqual(self.pull(client, office)["job"]["id"], job_unassigned)
            history = client.post("/v1/handset/activity", headers=office, json={"channel": "sms"}).json()
            self.assertEqual({item["id"] for item in history["items"]}, {job_office, job_unassigned})

    def test_pairing_id_identifies_the_named_phone_and_cancellation_is_scoped(self):
        with self.fixture.client() as client:
            self.pair(client, "Existing phone")
            pairing = client.post("/v1/handset/pairing-code", headers=suite.A, json={"phone_label": "Office SIM"}).json()
            path = f"/v1/handset/pairing-code/{pairing['device_id']}"
            self.assertEqual(client.delete(path, headers=suite.B).status_code, 204)
            payload = {"code": pairing["code"], "name": "Android model"}
            self.assertEqual(client.post("/v1/handset/pair", json=payload).json()["name"], "Office SIM")
            roster = client.get("/v1/handset", headers=suite.A).json()["phones"]
            self.assertEqual([(phone["id"], phone["name"]) for phone in roster if phone["id"] == pairing["device_id"]],
                             [(pairing["device_id"], "Office SIM")])
            new_pairing = client.post("/v1/handset/pairing-code", headers=suite.A).json()
            self.assertEqual(client.delete(path, headers=suite.A).status_code, 204)
            self.assertEqual(client.delete(f"/v1/handset/pairing-code/{new_pairing['device_id']}", headers=suite.A).status_code, 204)
            self.assertEqual(client.post("/v1/handset/pair", json={**payload, "code": new_pairing["code"]}).status_code, 401)
            self.assertEqual(len(client.get("/v1/handset", headers=suite.A).json()["phones"]), 2)

    def test_reinstall_rotates_the_phone_token_and_keeps_the_same_phone(self):
        with self.fixture.client() as client:
            old = self.pair(client, "Office")
            self.pull(client, old)
            device = self.phones(client)["Office"]
            path = f"/v1/handset/{device}"
            client.put(f"{path}/channels", headers=suite.A,
                       json={"sms": True, "voice": False, "whatsapp": False}).raise_for_status()
            self.fixture.allow(client, "sms")
            job = self.queue_sms(client, "reinstall-queued", device=device).raise_for_status().json()["id"]
            code_path = f"{path}/reconnect-code"
            self.assertEqual(client.post(code_path, headers=suite.B).status_code, 404)
            replacement = client.post(code_path, headers=suite.A).raise_for_status().json()
            self.assertEqual(client.post("/v1/handset/pull", headers=old, json={"channels": []}).status_code, 200)
            payload = {"code": replacement["code"], "name": "New installation", "channels": ["voice"]}
            result = client.post("/v1/handset/pair", json=payload).raise_for_status().json()
            self.assertEqual(result["name"], "Office")
            self.assertEqual(result["enabled_channels"], ["sms"])
            self.assertEqual(client.post("/v1/handset/pair", json=payload).status_code, 401)
            self.assertEqual(client.post("/v1/handset/pull", headers=old).status_code, 401)
            self.assertEqual(self.phones(client), {"Office": device})
            phone, = client.get("/v1/handset", headers=suite.A).json()["phones"]
            self.assertEqual(phone["last_reconnect_id"], replacement["device_id"])
            self.assertFalse(phone["online"])
            new = {"Authorization": "Bearer " + result["token"]}
            self.assertEqual(self.pull(client, new)["job"]["id"], job)

    def test_reconnect_revocation_and_device_removal_invalidate_the_code(self):
        with self.fixture.client() as client:
            old = self.pair(client, "Office")
            device = self.phones(client)["Office"]
            path = f"/v1/handset/{device}"
            replacement = client.post(f"{path}/reconnect-code", headers=suite.A).raise_for_status().json()
            cancel = f"/v1/handset/pairing-code/{replacement['device_id']}"
            client.delete(cancel, headers=suite.A).raise_for_status()
            invalid = client.post("/v1/handset/pair", json={"code": replacement["code"], "name": "New installation"})
            self.assertEqual(invalid.status_code, 401)
            self.assertEqual(client.post("/v1/handset/pull", headers=old).status_code, 200)
            replacement = client.post(f"{path}/reconnect-code", headers=suite.A).raise_for_status().json()
            client.delete(path, headers=suite.A).raise_for_status()
            invalid = client.post("/v1/handset/pair", json={"code": replacement["code"], "name": "New installation"})
            self.assertEqual(invalid.status_code, 401)
            self.assertFalse(self.phones(client))

    def test_each_phone_is_listed_and_online_after_it_pulls(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            self.pull(client, first)
            self.pull(client, second)
            status = client.get("/v1/handset", headers=suite.A).json()
            self.assertEqual({phone["name"] for phone in status["phones"]}, {"Office", "Desk"})
            self.assertTrue(all(phone["online"] for phone in status["phones"]))
            self.assertEqual(status["max_phones"], handset.MAX_PHONES)

    def test_unpinned_jobs_go_to_whichever_phone_claims_them_first(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            self.fixture.allow(client, "sms")
            one = self.queue_sms(client, "k-one").json()["id"]
            two = self.queue_sms(client, "k-two").json()["id"]
            self.assertEqual(self.pull(client, first)["job"]["id"], one)
            self.assertEqual(self.pull(client, second)["job"]["id"], two)
            self.assertIsNone(self.pull(client, first)["job"])

    def test_a_pinned_job_is_claimed_only_by_its_phone(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            ids = self.phones(client)
            self.fixture.allow(client, "sms")
            pinned = self.queue_sms(client, "k-pinned", device=ids["Desk"]).json()["id"]
            free = self.queue_sms(client, "k-free").json()["id"]
            # The pinned job is older, but the other phone must not take it: it gets the unpinned job instead.
            desk_filter = {"device": ids["Desk"]}
            assigned, = client.get("/v1/activity/sms", headers=suite.A, params=desk_filter).json()
            self.assertEqual(assigned["id"], pinned)
            self.assertEqual(assigned["phone"], ids["Desk"])
            self.assertFalse(assigned["phone_claimed"])
            self.assertEqual(self.pull(client, first)["job"]["id"], free)
            self.assertIsNone(self.pull(client, first)["job"])
            self.assertEqual(self.pull(client, second)["job"]["id"], pinned)
            claimed, = client.get("/v1/activity/sms", headers=suite.A, params=desk_filter).json()
            self.assertEqual(claimed["id"], pinned)
            self.assertEqual(claimed["phone"], ids["Desk"])
            self.assertTrue(claimed["phone_claimed"])

    def test_calls_and_whatsapp_messages_are_pinned_the_same_way(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            ids = self.phones(client)
            self.fixture.allow(client, "voice")
            self.fixture.allow(client, "whatsapp")
            call = self.fixture.queue(client, "/v1/calls", {
                "recipient": suite.PHONE, "provider": "handset", "device": ids["Desk"]}, "k-call")
            self.assertEqual(call.status_code, 202)
            # WhatsApp through the SMS endpoint (channel whatsapp) and through its own endpoint.
            via_messages = self.fixture.queue(client, "/v1/messages", {
                **suite.SMS, "channel": "whatsapp", "provider": "handset", "device": ids["Office"]}, "k-wa-1")
            self.assertEqual(via_messages.status_code, 202)
            via_whatsapp = self.fixture.queue(client, "/v1/whatsapp/messages", {
                **suite.SMS, "provider": "handset", "device": ids["Office"]}, "k-wa-2")
            self.assertEqual(via_whatsapp.status_code, 202)
            both = ["voice", "whatsapp"]
            first_claims = [client.post("/v1/handset/pull", headers=first, json={"channels": both}).json()["job"]
                            for _ in range(3)]
            self.assertEqual([job["id"] for job in first_claims[:2]],
                             [via_messages.json()["id"], via_whatsapp.json()["id"]])
            self.assertIsNone(first_claims[2])  # the call is pinned to the other phone
            claimed = client.post("/v1/handset/pull", headers=second, json={"channels": both}).json()["job"]
            self.assertEqual((claimed["id"], claimed["channel"]), (call.json()["id"], "voice"))

    def test_a_pinned_call_is_cancelled_when_its_phone_is_removed(self):
        with self.fixture.client() as client:
            self.pair(client, "Office")
            self.pair(client, "Desk")
            ids = self.phones(client)
            self.fixture.allow(client, "voice")
            call = self.fixture.queue(client, "/v1/calls", {
                "recipient": suite.PHONE, "provider": "handset", "device": ids["Desk"]}, "k-call-remove")
            self.assertEqual(client.delete(f"/v1/handset/{ids['Desk']}", headers=suite.A).status_code, 204)
            self.fixture.wait(client, "voice", call.json()["id"], "cancelled")

    def test_each_job_shows_the_phone_it_is_pinned_to_or_was_sent_from(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            ids = self.phones(client)
            self.fixture.allow(client, "sms")
            pinned = self.queue_sms(client, "k-show-pinned", device=ids["Desk"]).json()["id"]
            free = self.queue_sms(client, "k-show-free").json()["id"]
            self.assertEqual(client.get(f"/v1/activity/sms/{pinned}", headers=suite.A).json()["phone"], ids["Desk"])
            self.assertEqual(client.get(f"/v1/activity/sms/{free}", headers=suite.A).json()["phone"], "")  # not claimed yet
            self.assertEqual(self.pull(client, first)["job"]["id"], free)
            self.assertEqual(client.get(f"/v1/activity/sms/{free}", headers=suite.A).json()["phone"], ids["Office"])
            self.assertEqual(self.pull(client, second)["job"]["id"], pinned)
            self.assertEqual(client.get(f"/v1/activity/sms/{pinned}", headers=suite.A).json()["phone"], ids["Desk"])
            web_job = self.fixture.queue(client, "/v1/calls", {"recipient": suite.PHONE, "provider": "web"}, "k-show-web")
            self.assertEqual(client.get(f"/v1/activity/voice/{web_job.json()['id']}", headers=suite.A).json()["phone"], "")

    def test_a_phone_choice_is_checked_against_the_workspace_and_provider(self):
        with self.fixture.client() as client:
            self.pair(client)
            self.fixture.allow(client, "sms")
            unknown = self.queue_sms(client, "k-unknown", device="0" * 32)
            self.assertEqual(unknown.status_code, 404)
            wrong_provider = self.fixture.queue(
                client, "/v1/messages", {**suite.SMS, "provider": "android", "device": "0" * 32}, "k-android")
            self.assertEqual(wrong_provider.status_code, 422)
            malformed = self.queue_sms(client, "k-bad", device="not-a-phone")
            self.assertEqual(malformed.status_code, 422)

    def test_another_workspace_cannot_see_or_remove_these_phones(self):
        with self.fixture.client() as client:
            self.pair(client)
            device = next(iter(self.phones(client).values()))
            self.assertEqual(client.delete(f"/v1/handset/{device}", headers=suite.B).status_code, 404)
            self.assertEqual(len(client.get("/v1/handset", headers=suite.A).json()["phones"]), 1)

    def test_a_phone_sees_only_the_phones_of_its_own_workspace(self):
        with self.fixture.client() as client:
            office = self.pair(client, "Office")
            self.pair(client, "Desk")
            code = client.post("/v1/handset/pairing-code", headers=suite.B).json()["code"]
            client.post("/v1/handset/pair", json={"code": code, "name": "Elsewhere"}).raise_for_status()
            self.pull(client, office)
            roster = client.post("/v1/handset/phones", headers=office).json()
            self.assertEqual({phone["name"] for phone in roster["phones"]}, {"Office", "Desk"})
            self.assertEqual([phone["name"] for phone in roster["phones"] if phone["this"]], ["Office"])
            self.assertTrue(all(set(phone) == {"name", "online", "this"} for phone in roster["phones"]))
            self.assertEqual(roster["max_phones"], handset.MAX_PHONES)
            self.assertGreaterEqual(roster["sms_per_minute"], 1)
            # Only a paired phone may ask: portal keys and missing tokens are refused.
            self.assertEqual(client.post("/v1/handset/phones", headers=suite.A).status_code, 401)
            self.assertEqual(client.post("/v1/handset/phones").status_code, 401)

    def test_an_inbound_message_shows_the_phone_that_received_it(self):
        with self.fixture.client() as client:
            office = self.pair(client, "Office")
            desk = self.pair(client, "Desk")
            for auth, key in ((office, "in-office-0001"), (desk, "in-desk-00001")):
                client.post("/v1/handset/inbound", headers=auth, json={
                    "id": key, "sender": "+12025550199", "message": f"via {key}", "received_at": "1710000000000",
                }).raise_for_status()
            inbox = {item["message"]: item["phone"] for item in client.get("/v1/inbox/events", headers=suite.A).json()}
            self.assertEqual(inbox, {"via in-office-0001": "Office", "via in-desk-00001": "Desk"})
            page = client.get("/v1/inbox/events", headers=suite.A, params={"limit": 1, "recipient": "199"})
            self.assertEqual(page.headers["X-Total-Count"], "2")
            self.assertEqual(len(page.json()), 1)
            other_page = client.get("/v1/inbox/events", headers=suite.A, params={"limit": 1, "offset": 1})
            self.assertNotEqual(page.json()[0]["event"], other_page.json()[0]["event"])
            filtered = client.get("/v1/inbox/events", headers=suite.A, params={"recipient": "1234567"})
            self.assertEqual(filtered.json(), [])

            # A message from a phone that has since been removed keeps its text but no phone name.
            client.delete(f"/v1/handset/{self.phones(client)['Desk']}", headers=suite.A).raise_for_status()
            after = {item["message"]: item["phone"] for item in client.get("/v1/inbox/events", headers=suite.A).json()}
            self.assertEqual(after["via in-desk-00001"], "")
            self.assertEqual(after["via in-office-0001"], "Office")
            self.assertEqual(client.get("/v1/inbox/events", headers=suite.B).json(), [])

    def test_removing_one_phone_ends_its_pinned_work_and_keeps_the_others_queue(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            ids = self.phones(client)
            self.fixture.allow(client, "sms")
            pinned = self.queue_sms(client, "k-pinned", device=ids["Office"]).json()["id"]
            free = self.queue_sms(client, "k-free").json()["id"]
            self.assertEqual(client.delete(f"/v1/handset/{ids['Office']}", headers=suite.A).status_code, 204)
            self.fixture.wait(client, "sms", pinned, "cancelled")
            self.assertEqual(client.post("/v1/handset/pull", headers=first).status_code, 401)
            self.assertEqual(self.pull(client, second)["job"]["id"], free)

    def test_removing_a_phone_revokes_only_its_bound_api_keys(self):
        for method in ("admin", "self", "all"):
            with self.subTest(method=method), self.fixture.client() as client:
                office = self.pair(client, "Office")
                self.pair(client, "Desk")
                ids = self.phones(client)

                def key(name, device=None):
                    fields = {"name": name, "scope": "read"}
                    if device:
                        fields["device"] = device
                    response = client.post("/v1/api-keys", headers=suite.A, json=fields)
                    response.raise_for_status()
                    return response.json()

                office_key = key("Office reader", ids["Office"])
                desk_key = key("Desk reader", ids["Desk"])
                workspace_key = key("Workspace reader")

                def read_status(created_key):
                    return client.get("/v1/status", headers={
                        "Authorization": "Bearer " + created_key["token"],
                    }).status_code

                self.assertEqual(read_status(office_key), 200)
                if method == "admin":
                    client.delete(f"/v1/handset/{ids['Office']}", headers=suite.A).raise_for_status()
                elif method == "self":
                    client.post("/v1/handset/unpair", headers=office).raise_for_status()
                else:
                    client.delete("/v1/handset", headers=suite.A).raise_for_status()
                self.assertEqual(read_status(office_key), 401)
                self.assertEqual(read_status(desk_key), 401 if method == "all" else 200)
                self.assertEqual(read_status(workspace_key), 200)
                client.delete("/v1/handset", headers=suite.A).raise_for_status()

    def test_removing_the_last_phone_ends_the_whole_queue(self):
        with self.fixture.client() as client:
            self.pair(client)
            self.fixture.allow(client, "sms")
            job = self.queue_sms(client, "k-only").json()["id"]
            device = next(iter(self.phones(client).values()))
            self.assertEqual(client.delete(f"/v1/handset/{device}", headers=suite.A).status_code, 204)
            self.fixture.wait(client, "sms", job, "cancelled")
            self.assertEqual(client.get("/v1/handset", headers=suite.A).json()["phones"], [])

    def test_a_phone_can_remove_its_own_pairing(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            self.assertEqual(client.post("/v1/handset/unpair").status_code, 401)
            self.assertEqual(client.post("/v1/handset/unpair", headers=second).status_code, 204)
            self.assertEqual(client.post("/v1/handset/pull", headers=second).status_code, 401)
            self.assertEqual([phone["name"] for phone in client.get("/v1/handset", headers=suite.A).json()["phones"]],
                             ["Office"])
            self.assertEqual(self.pull(client, first)["job"], None)

    def test_a_workspace_holds_at_most_max_phones(self):
        with self.fixture.client() as client:
            for number in range(handset.MAX_PHONES):
                self.pair(client, f"phone {number}")
            code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
            refused = client.post("/v1/handset/pair", json={"code": code, "name": "one too many"})
            self.assertEqual(refused.status_code, 409)
            self.assertEqual(len(client.get("/v1/handset", headers=suite.A).json()["phones"]), handset.MAX_PHONES)

    def test_the_sms_limit_is_shared_by_the_phones_online(self):
        with self.fixture.client() as client:
            first = self.pair(client, "Office")
            second = self.pair(client, "Desk")
            self.pull(client, first)
            self.pull(client, second)
            limit = client.post("/v1/handset/limit", json={"limit_per_minute": 15}, headers=first).json()
            self.assertEqual(limit["limit_per_minute"], 15)
            self.assertEqual(limit["sms_per_minute"], 7)  # 15 shared by two phones, rounded down
            pulled = self.pull(client, second)
            self.assertEqual(pulled["sms_per_minute"], 7)
            self.assertEqual(pulled["limit_per_minute"], 15)

    def test_the_sms_share_never_exceeds_the_phone_ceiling(self):
        with self.fixture.client() as client:
            auth = self.pair(client)
            self.pull(client, auth)
            self.assertEqual(self.pull(client, auth)["sms_per_minute"], min(60, handset.SMS_PHONE_CEILING))


    def test_device_bound_dispatch_key_pins_handset_jobs(self):
        with self.fixture.client() as client:
            self.pair(client, "Office")
            ids = self.phones(client)
            office = ids["Office"]
            key = client.post(
                "/v1/api-keys", headers=suite.A, json={"name": "Office only", "scope": "dispatch", "device": office},
            ).json()
            auth = {"Authorization": "Bearer " + key["token"]}
            self.fixture.allow(client, "sms")
            auto = self.fixture.queue(
                client, "/v1/messages", {**suite.SMS, "provider": "handset"}, "k-bound", auth=auth,
            )
            self.assertEqual(auto.status_code, 202)
            job = client.get(f"/v1/activity/sms/{auto.json()['id']}", headers=suite.A).json()
            self.assertEqual(job["phone"], office)
            blocked = self.fixture.queue(
                client, "/v1/messages",
                {**suite.SMS, "provider": "handset", "device": "0" * 32}, "k-wrong", auth=auth,
            )
            self.assertEqual(blocked.status_code, 403)

    def test_device_webhook_is_listed_and_clears(self):
        with self.fixture.client() as client:
            self.pair(client, "Office")
            device = self.phones(client)["Office"]
            secret = "device-webhook-secret-value-0123456789"
            response = client.put(f"/v1/handset/{device}/webhook", headers=suite.A, json={
                "url": "https://office.test/hook", "secret": secret, "enabled": True,
            })
            self.assertEqual(response.status_code, 200)
            row = next(item for item in response.json()["devices"] if item["device"] == device)
            self.assertEqual(row["url"], "https://office.test/hook")
            self.assertTrue(row["configured"])
            self.assertEqual(client.delete(f"/v1/handset/{device}/webhook", headers=suite.A).status_code, 204)

    def test_activity_device_filter_and_detail(self):
        with self.fixture.client() as client:
            auth = self.pair(client, "Office")
            device = self.phones(client)["Office"]
            self.fixture.allow(client, "sms")
            job = self.queue_sms(client, "k-detail", device=device).json()["id"]
            client.post(f"/v1/handset/jobs/{job}/result", headers=auth, json={"status": "sent"})
            listed = client.get(f"/v1/activity/sms?device={device}", headers=suite.A).json()
            self.assertEqual(len(listed), 1)
            detail = client.get(f"/v1/handset/{device}", headers=suite.A).json()
            self.assertEqual(detail["id"], device)
            self.assertIn("activity_24h", detail)


class MigrationTests(unittest.TestCase):
    def test_an_old_handsets_table_is_rebuilt_so_several_phones_fit(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE handsets (
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL UNIQUE, token_hash TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL, last_seen REAL NOT NULL);
            INSERT INTO handsets VALUES ('old-phone', 'studio', 'hash-old', 'Old phone', 100.0);
            CREATE TABLE jobs (id TEXT PRIMARY KEY, workspace TEXT NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL);
        """)
        handset.migrate(db)
        kept = db.execute("SELECT id,name,paired FROM handsets").fetchall()
        self.assertEqual([(row["id"], row["name"]) for row in kept], [("old-phone", "Old phone")])
        db.execute("INSERT INTO handsets (id,workspace,token_hash,name,last_seen,paired) VALUES ('new','studio','h2','New',0,1)")
        self.assertEqual(db.execute("SELECT count(*) FROM handsets WHERE workspace='studio'").fetchone()[0], 2)
        self.assertIn("target_device", {row["name"] for row in db.execute("PRAGMA table_info(jobs)")})
        handset.migrate(db)  # running again on a current database changes nothing
        self.assertEqual(db.execute("SELECT count(*) FROM handsets").fetchone()[0], 2)


    def test_a_database_from_the_single_phone_version_keeps_its_phone_and_takes_more(self):
        fixture = suite.GatewayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.client() as client:
            code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
            token = client.post("/v1/handset/pair", json={"code": code, "name": "Old phone"}).json()["token"]
        with sqlite3.connect(fixture.db) as db:
            # Rebuild the handsets table the way the single-phone version created it (UNIQUE on workspace).
            db.executescript("""
                CREATE TABLE handsets_old AS SELECT id,workspace,token_hash,name,last_seen FROM handsets;
                DROP TABLE handsets;
                CREATE TABLE handsets (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL UNIQUE, token_hash TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL, last_seen REAL NOT NULL);
                INSERT INTO handsets SELECT * FROM handsets_old;
                DROP TABLE handsets_old;
            """)
        with fixture.client() as client:  # a new start runs the migration
            self.assertEqual(client.post("/v1/handset/pull", headers={"Authorization": f"Bearer {token}"}).status_code, 200)
            code = client.post("/v1/handset/pairing-code", headers=suite.A).json()["code"]
            self.assertEqual(client.post("/v1/handset/pair", json={"code": code, "name": "New phone"}).status_code, 200)
            self.assertEqual([phone["name"] for phone in client.get("/v1/handset", headers=suite.A).json()["phones"]],
                             ["Old phone", "New phone"])


if __name__ == "__main__":
    unittest.main()
