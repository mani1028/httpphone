# One-click test lab

## Start (prints website IP)

```bash
./scripts/test_lab.sh up --test-number +YOUR_E164
```

Opens:

- Gateway at `http://<your-lan-ip>:8000`
- Docker HTTPPhone Voice Engine for `sim_sip` (when Docker is running)
- Automatic lab checks after startup

## Teardown (remove services from this machine)

```bash
./scripts/test_lab.sh down
```

Stops the background gateway process and `docker compose down` for HTTPPhone Voice Engine. Your repo and `data/local/` secrets stay on disk.

## Portal

Sign in as admin → **Home** → **Test lab** → **Run all checks**. The card shows the website URL and pass/fail rows.

## Android app

**Home** → **Test lab** card → **Run checks** (gateway + bridge). **Open voice dialer** uses the native SIM-bridge dialer (not the browser WebRTC SIP page).

Native dialer path: in-app Kotlin SIP bridge + `POST /v1/handset/test-call` with the paired phone token. Use **SIM bridge (sim_sip)** for two-way audio through HTTPPhone Voice Engine and the welcome agent; use **Cellular only** for a plain SIM dial.

## Full quality gate

```bash
./scripts/test_lab.sh up --run-tests --teardown
```

## Test VPS (mobile over the internet)

From a machine that can SSH to the server:

```bash
TEST_VPS_HOST=95.136.187.139 TEST_VPS_USER=root ./scripts/deploy_test_vps.sh
```

Opens **http://95.136.187.139:8000** (firewall must allow **TCP 8000** and **22**). Debug APK trusts `95.136.187.139` for HTTP (`TRUSTED_HTTP_HOSTS` in `mobile/android/app/build.gradle`).

After deploy, read setup code / admin key from the script output, pair the app with **Connect & start gateway**.