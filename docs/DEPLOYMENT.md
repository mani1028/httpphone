# Deploying HTTPPhone

HTTPPhone is a single gateway process with one SQLite file. It is built for one server (or a small team's server), not a cluster. This page covers how to run that one server safely: TLS, secrets, backups, retention, recovery and what is deliberately not provided.

## 1. Run it behind TLS

The gateway speaks plain HTTP and does not terminate TLS itself. Put a proxy in front. The repository ships one that needs no certificate work: [Caddy](https://caddyserver.com) obtains and renews a Let's Encrypt certificate automatically.

```bash
cp .env.example .env            # then edit: admin keys, HTTPPHONE_DATA_KEY, providers
echo 'HTTPPHONE_DOMAIN=gateway.example.com' >> .env
docker compose -f compose.yaml -f compose.prod.yaml up -d --build
```

Point the DNS record of `HTTPPHONE_DOMAIN` at the server and open ports 80 and 443. `compose.prod.yaml` stops publishing the gateway port, so Caddy is the only way in, and sets:

| Setting | Effect |
| --- | --- |
| `HTTPPHONE_REQUIRE_HTTPS=1` | Requests that did not arrive over HTTPS get `400`, so a key is never accepted in clear text. `/health` is exempt for container health checks. |
| `HTTPPHONE_TRUST_PROXY=1` | Believe one proxy hop's `X-Forwarded-For` / `X-Forwarded-Proto`. Needed to see real client addresses for throttling and the audit log. |
| HSTS | Sent automatically on HTTPS responses (`max-age=31536000; includeSubDomains`). |

Use another proxy (nginx, a cloud load balancer) if you prefer. Requirements: terminate TLS 1.2+, **overwrite** (not append to) `X-Forwarded-For` and `X-Forwarded-Proto`, and set `HTTPPHONE_TRUST_PROXY` to the number of proxies in front of the gateway. If the gateway is reachable without a proxy, leave `HTTPPHONE_TRUST_PROXY=0`, otherwise a caller could forge their address.

Set `HTTPPHONE_PUBLIC_URL` to the same `https://` address for public browser-call links and SMS invitations. The Android app must use the `https://` address too.

## 2. Signing in to the portal

People sign in with a **username and password**, or with a **passkey** (Touch ID, Windows Hello, a phone or a security key). Pasting an access key is no longer how you open the portal; API keys remain for your servers and the phone.

**First run.** While no account exists the gateway writes a one-time setup code to `setup-code.txt` beside the database (owner-only) and prints the code itself in its startup log (`docker compose logs gateway`). Treat that log line as sensitive until the first account exists; the code stops working then, and later restarts do not print it. Open the portal, enter the code, choose a username and a password of at least 12 characters. The file is deleted once the first account exists, so a stranger who finds the portal before you cannot claim it without server access.

```bash
docker compose exec gateway cat /app/data/setup-code.txt     # Docker
python -m httpphone.admin setup-code                          # without Docker
```

**Passkeys.** Add one under Settings → Account after signing in. Passkeys need a real domain or `localhost` (browsers refuse them on a bare IP address). Set `HTTPPHONE_PUBLIC_URL` to the public `https://` address so the domain is fixed rather than taken from the request.

**Forgotten password or lost passkey.** Anyone with shell access to the server can reset it. Nothing is emailed and there is no remote reset:

```bash
docker compose exec gateway python -m httpphone.admin list
docker compose exec -e HTTPPHONE_NEW_PASSWORD='a new long password' gateway \
  python -m httpphone.admin reset-password --username owner
docker compose exec gateway python -m httpphone.admin create --workspace main --username alice   # another account
docker compose exec gateway python -m httpphone.admin sign-out-all                                  # revoke every session
```

Without Docker add `--db data/httpphone.sqlite3` and run from `backend/` (or with `PYTHONPATH=backend`). Resetting a password signs every browser out. If `HTTPPHONE_ADMIN_KEYS` is set, that key still opens the API as a break-glass route.

**Sessions.** Stored in the database, so a restart or redeploy keeps people signed in. A browser is signed out after 7 days idle or 30 days total, on logout, and when the password changes. The cookie is `HttpOnly`, `SameSite=Strict` and `Secure` on HTTPS, and every change request must carry the session's CSRF token. Wrong passwords are limited per address and per username (10 tries per 15 minutes); the counters are in memory, so a restart only clears the lockout.

**What survives a restart.** Everything that matters is in the SQLite database in the data volume: accounts, passkeys, sessions, API keys, jobs, settings and the audit log. In Docker that is the `gateway-data` volume mounted at `/app/data`; `docker compose down` keeps it, `docker compose down -v` deletes it. Keep `HTTPPHONE_DATA_KEY` (if you set one) safe separately from the backups: without it encrypted webhook secrets and message text cannot be read after a restore. Only throttle counters and in-flight passkey challenges are forgotten on restart.

## 3. Secrets

| Secret | Where it lives | If it is lost |
| --- | --- | --- |
| Account password / passkey | Password as an Argon2id hash, passkey public key, in the database | Reset on the server with `python -m httpphone.admin reset-password` (section 2). |
| Setup code | `setup-code.txt` beside the database, only until the first account exists | `python -m httpphone.admin setup-code` prints it again. |
| Admin key (`HTTPPHONE_ADMIN_KEYS`, optional) | Your `.env` / secret manager | Set a new value and restart. Portal-issued keys are unaffected. |
| Portal-issued keys (`hp_…`) | SHA-256 hash for authentication. Keys created or rotated with `HTTPPHONE_DATA_KEY` set also have a separately encrypted copy. | An admin can copy a saved secret from **Manage → View secret**. Use **Rotate secret** for a key without a saved copy. |
| `HTTPPHONE_DATA_KEY` | Your secret manager, **not** next to the backups | Restoring the original key restores access to encrypted data. API keys can still authenticate by hash if the data key is lost. Rotate those keys to issue new secrets. |
| Phone token | Android Keystore on the phone | Pair again with a new code. |

Generate the data key once: `python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`. Adding it to an existing database encrypts existing rows at the next start. Do not change it afterwards without a migration: a different key cannot read rows sealed with the old one. **Do not roll back to a release older than the one that introduced the key** once it is enabled: it would read the sealed text as plain and send it. Restore a backup taken before enabling the key if you must go back.

Keys issued before the rename start with `a4c_` and keep working. New keys start with `hp_`.

## 4. Backups and restore

**Automatic backups.** The gateway takes a verified backup of its own database every `HTTPPHONE_BACKUP_HOURS` (default 24; `0` turns it off) into `HTTPPHONE_BACKUP_DIR` (default: a `backups/` folder beside the database, mode 0700) and keeps the newest `HTTPPHONE_BACKUP_KEEP` (default 7). A backup is taken at the first maintenance pass after a start if the newest one is older than the interval. Failures are logged as errors and never stop the gateway. These protect against corruption, a bad upgrade or an accidental delete inside the data. They live on the same disk, so they do **not** replace copying backups off the server (below).

**Integrity check at start.** The gateway runs SQLite's `quick_check` on start and refuses to start on a damaged file, without writing to it, naming the folder with your backups. Every commit is synced to disk (`synchronous=FULL`), so an acknowledged write survives a crash or power cut.

**Off-server copies.** Run the same backup from cron or a systemd timer and copy the folder away:

```bash
python -m httpphone.backup --db data/httpphone.sqlite3 --out /var/backups/httpphone --keep 14   # or: python scripts/backup.py ...
```

It uses SQLite's online backup (safe while the gateway runs), checks the copy, stores it owner-only and prunes old copies. Run it from cron or a systemd timer, for example every hour, and copy the folder off the server. In Docker: `docker compose exec gateway python -m httpphone.backup --db /app/data/httpphone.sqlite3 --out /app/data/backups`, then copy `/app/data/backups` off the host, or use a bind mount for `/app/data`.

Restore: stop the gateway, copy a backup over `data/httpphone.sqlite3` (delete any `-wal` / `-shm` files beside it), start the gateway. Jobs that were in flight at backup time are marked `unknown` and are never re-sent. Test a restore before you need one.

Backups contain recipient numbers and consent evidence. Encrypt the backup volume, restrict access, and delete old backups on the same schedule as `HTTPPHONE_RETENTION_DAYS`. A backup also keeps data you later erase until it expires, so keep the backup retention short.

## 5. Data stored and for how long

| Data | Kept | Setting |
| --- | --- | --- |
| Message and call history, recipient numbers, events | 30 days | `HTTPPHONE_RETENTION_DAYS` (1–365) |
| Message and spoken text of jobs (shown in the portal) | 30 days; `0` clears it when the job finishes | `HTTPPHONE_MESSAGE_TEXT_DAYS` (0–365) |
| Received texts and queued webhook payloads | 7 days | fixed |
| Consent and marketing permission records | 730 days after the last update | `HTTPPHONE_CONSENT_RETENTION_DAYS` (`0` keeps them) |
| Audit log | 365 days | fixed |
| Hashed API keys, phone token hash | Until revoked | |

Consent records expire on purpose: after they do, live service messages to that number are refused until consent is recorded again.

**Erasing one person.** An admin key can delete everything held about a number:

```bash
curl -X DELETE "https://YOUR_HOST/v1/recipients/%2B919876543210" -H "Authorization: Bearer $ADMIN_KEY"
```

It removes the number's messages and calls (with their events and OTP challenges), received texts from that number, consent and marketing records, queued webhook payloads about it, and removes it from campaign recipient lists. The response lists what was deleted. The audit log records only a masked number. The portal has the same action under **Settings → Privacy and audit log**.

## 6. Audit log

`GET /v1/audit` (admin) lists, newest first, who did what and from which address: key created / edited / rotated / revoked, settings, webhook, consent and marketing changes, pairing code created, phone paired / unpaired, and erasures. Entries hold ids, masked numbers and the caller's address (kept 365 days, so mention it in your privacy notice), never secrets or message text. Anyone with a read-only key or the admin key can read message text in the portal and `GET /v1/activity`, so issue keys accordingly. Failed logins and pairing attempts go to the process log under the `httpphone.security` logger instead of the database so that an attacker cannot fill it.

## 7. Abuse protection

* **Failed logins:** from the 10th rejected key within 5 minutes, an address gets `429` with `Retry-After` instead of `401`. A valid key is never refused, so a stranger cannot lock out your own backend.
* **Pairing:** codes are 8 digits and live 10 minutes. After 5 failed attempts from one address, or 12 from all addresses, **every** attempt (even with the right code) is refused with `429` for up to 10 minutes. Guessing a code is therefore a 1-in-10,000,000 chance per attempt, with a budget of a dozen attempts per window.
* **Webhook signatures** (Android Local Server): 20 bad signatures in 5 minutes from one address returns `429`.
* **Sending:** the per-workspace rate limit (see `DEVELOPER.md`).

These counters live in memory, so a restart clears them. That is acceptable for one process; a multi-process deployment would need a shared store.

## 8. What this is not

* **Web calls need a public HTTPS address.** Browsers only allow the microphone on HTTPS (or localhost). Set `HTTPPHONE_PUBLIC_URL`, and let your proxy pass WebSocket upgrades for `/call/*/audio` (the bundled Caddy config does). See `WEB-CALLS.md`. They are a browser-to-agent voice path, not a phone call.
* **No high availability.** One process, one SQLite file, enforced by a lock. If the server is down, the API is down and the phone queue waits. Use backups, a restart policy (`restart: unless-stopped` is set) and an external uptime check on `/health`. Scaling out needs a different storage layer and is not part of this release.
* **Not an encrypted-at-rest database.** `HTTPPHONE_DATA_KEY` protects webhook secrets, queued message text and received texts. Recipient numbers, timestamps and consent evidence stay readable so they can be searched. Use full-disk encryption on the server.
* **Not tested on a carrier fleet.** See `PHYSICAL-PHONE.md` for the device test checklist.

## Checklist before real traffic

- [ ] TLS in front, `HTTPPHONE_REQUIRE_HTTPS=1`, `HTTPPHONE_TRUST_PROXY` matches your proxy count
- [ ] `HTTPPHONE_DATA_KEY` set and stored outside the backup location
- [ ] Automatic backups left on (`HTTPPHONE_BACKUP_HOURS`), the backups folder copied off the server, one restore tested
- [ ] First account created with the setup code; a passkey added; you know the `admin reset-password` command
- [ ] Data volume (`gateway-data`) is on the backup schedule and never removed with `down -v`
- [ ] Portal keys are scoped (dispatch / read) per application; `HTTPPHONE_ADMIN_KEYS`, if set, is long and random
- [ ] Release-signed APK installed on the phone, battery optimisation disabled for HTTPPhone
- [ ] Retention values set to what your privacy notice says
- [ ] Uptime check on `/health`; someone reads the `httpphone.security` log lines
