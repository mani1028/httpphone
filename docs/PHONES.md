# Several phones per workspace

Each HTTPPhone workspace can have up to **10 Android phones**. Each phone runs its own copy of the app, pairs with its own token, and has its own SIM. The server routes jobs between them.

## Model

| Concept | Rule |
| --- | --- |
| Phone | One app install. Identified by a random id and its own bearer token (stored only as a hash). |
| Pairing | An 8-digit code adds a phone. One code is active per workspace, and creating another code replaces the pending one. Phones already paired keep their connection. |
| Limit | At most `MAX_PHONES` (10) phones per workspace. The 11th pairing is refused with `409`. |
| Online | A phone that pulled within the last 35 seconds. |
| Removal | Admin removes one phone (`DELETE /v1/handset/{id}`) or all (`DELETE /v1/handset`). A phone can also remove itself (`POST /v1/handset/unpair`, the app's Reset pairing). |

## Reconnect after reinstalling

If the app still shows your paired server, open it and tap **Start gateway**. If the app shows **Connect this phone** after reinstalling or clearing app data, go to **Phones** in the portal. Choose **Reconnect** beside the offline phone, or open its details and choose **Reconnect phone**. Create a fresh code and enter it with the server address in the Android app.

The code expires in ten minutes and can be used once. Redeeming it rotates the phone credential and keeps the same phone entry, settings, API keys, and history. Grant Android permissions again and start the gateway to bring the entry online.

## Select services

At pairing, choose SMS, Voice, or WhatsApp on the Android app, or use the portal's preset. The phone can only narrow the preset and cannot enable a service the workspace owner disabled. The portal can edit an individual phone under **Phones → phone details**. A reconnect preserves the phone's existing settings.

Android uses the services returned by the gateway to show the right tabs, and its activity only lists that phone's jobs. The portal shows all workspace phones and can filter activity by sending or receiving phone. Disabling a service on one phone does not hide service routes available to the rest of the workspace.

## Routing

- A job with no `device` goes to whichever eligible phone's next pull claims it first. Phones pull every few seconds and each pull takes at most one job, so queued work spreads across the phones.
- A job with `"device": "<phone id>"` (provider `handset`) is claimed only by that phone. Other phones never see it.
- `device` must be a phone in the same workspace (`404` otherwise). It is accepted only with provider `handset` (`422` otherwise). It applies to SMS, WhatsApp and calls.
- A pinned phone that is offline keeps the job queued until its deadline. The job then expires as usual.

## What happens when a phone is removed

- The phone's active jobs (sent to it, not yet reported) end as `cancelled`.
- Queued jobs pinned to it end as `cancelled`.
- Unpinned queued jobs stay for the other phones. If it was the last phone, all queued handset jobs end as `cancelled`, because nothing is left to claim them.
- Its token stops working at once (`401`).

## SMS pacing

The workspace SMS limit (`limit_per_minute`) is shared by online SMS-enabled phones. Each eligible phone gets:

```
sms_per_minute = max(1, min(limit_per_minute // online_sms_phones, 25))
```

The 25 is `SMS_PHONE_CEILING`, the most an Android app may send without a prompt. With one phone the value is the same as before. With several phones the total can exceed the limit only when the limit is smaller than the number of online phones.

## API changes

| Endpoint | Change |
| --- | --- |
| `GET /v1/handset` | Returns `phones` (ID, name, online state, paired time, last check-in and channel settings) and `max_phones`. |
| `POST /v1/handset/pairing-code` | Accepts an optional `phone_label` and returns the reserved `device_id`, which identifies the phone on the roster once it pairs. |
| `DELETE /v1/handset/pairing-code/{device_id}` | Revokes that pending code within the workspace. |
| `POST /v1/handset/pair` | Optional nonempty `channels` array narrows the admin's preset on a new phone. A nonmatching selection returns `422` without consuming the code. Omit it to use the preset; reconnect always keeps existing settings. Returns `enabled_channels`. |
| `DELETE /v1/handset` | Removes all phones (was: the only phone). |
| `DELETE /v1/handset/{id}` | New. Removes one phone (admin). |
| `POST /v1/handset/unpair` | New. The phone removes itself (phone token). |
| `POST /v1/handset/phones` | New. Phone token. Names and online state of the phones in the caller's own workspace, plus the phone's SMS share. |
| `POST /v1/messages`, `POST /v1/whatsapp/messages`, `POST /v1/calls` | Optional `device` when `provider` is `handset`. |
| `POST /v1/api-keys` / `PUT /v1/api-keys/{id}` | Optional `device` on the key. Handset jobs from that key always use that phone. Removing that phone revokes its bound keys; workspace-wide keys and keys bound to other phones are unchanged. |
| `PUT /v1/handset/{id}/webhook` | Optional HTTPS webhook for one phone. Overrides the workspace default for that phone's jobs and inbound SMS. |
| `PUT /v1/handset/{id}/channels` | Enable or disable SMS, voice and WhatsApp on one phone (workspace toggles still apply). |
| `POST /v1/handset/pairing-code` | Optional body `sms`, `voice`, `whatsapp` booleans — applied to the phone that pairs with this code. Optional `webhook_url` + `webhook_secret` (HTTPS, 32+ char secret) attach a device webhook when pairing completes. |
| `POST /v1/handset/pull` | Returns the phone's SMS share and enabled channels. An explicit `channels: []` checks in without claiming a job. |
| `POST /v1/handset/activity` | Returns only assigned or claimed jobs for the phone authenticated by the token. |
| `POST /v1/handset/inbound` | Accepts SMS only while both the phone and workspace have SMS enabled. |

## Database

The `handsets` table had `UNIQUE(workspace)`, which allows only one phone. The gateway rebuilds the table on startup without that constraint, keeping every paired phone and its token hash (`handset.migrate`). It also adds `jobs.target_device`. Both steps run on every start and do nothing once the database is current. No data is dropped.

## Tests

`backend/tests/test_handset_multi.py` covers: adding phones, shared and pinned routing, pinned job checks, removal (one phone, the last phone), self-removal, the limit, the SMS share, tenant isolation of removal, and the database migration.

## What each side shows

- The phone app's Settings tab lists the phones in its own workspace (name and online state only, via `POST /v1/handset/phones`) and this phone's share of the SMS limit.
- The portal's Inbound SMS list shows which phone received each message. A message from a phone that was later removed keeps its text but shows no phone name.
- With zero or one phone, the portal keeps the service pages in navigation and puts Connect or Manage behind a compact Home/Settings action. The service log does not need a one-phone picker.
- With two or more phones, **Phones** shows status cards. Select a card to see that phone's own outgoing and incoming activity; the portal filters it by phone ID on the server. Phone settings are optional, not the default detail view.
- To hide a service across the entire portal, use **Settings → Workspace channels**. Editing one phone under its settings affects only that phone and does not remove valid test, cloud, or other-phone routes.

## Not covered

- A pinned job cannot move to another phone if its phone is removed. It is cancelled.
