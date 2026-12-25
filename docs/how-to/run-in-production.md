# Run in production

How to run the system for real on one computer: with its own passwords, HTTPS, automatic restart, backups and alerts. For trying things out and development, use [getting started](../getting-started.md) instead. Both can run on the same computer.

> **Before you start:** a match must not unlock anything, because the system cannot tell a face from [a photo of it](../future/liveness-detection.md). The face model may only be used for [non-commercial research](../configuration.md#settings-for-production). Ask people before you store their face, and check the law where you live.

## What you need

- Docker with Compose (tested with version 2.39), and about 3 GB of free memory.
- macOS or Linux. On Windows, run the commands in WSL.
- Docker has to start with the computer. Docker Desktop: *Settings → General → Start Docker Desktop when you sign in*. Linux: `sudo systemctl enable docker`.

## Install

Name every address or host name under which cameras will reach this computer:

```bash
cd infra/production
./setup.sh 192.168.1.20
```

This builds the program and writes passwords, keys and certificates into this folder. Nothing in there is ever committed. A second run refuses to overwrite them.

**Copy `.env` and the folder `secrets` to a safe place away from this computer**, such as a password manager. Without `BACKUP_PASSWORD`, your backups cannot be opened by anybody.

Start everything:

```bash
docker compose up -d
```

The first start downloads the face model (about 280 MB) and the model for things and animals (34 MB). To use ones you have already, add `MODEL_DIR=/Users/you/.insightface` to `.env`. Check that everything works:

```bash
curl --cacert tls/ca.crt https://localhost:8443/healthz
```

| `status` | Meaning |
| -------- | ------- |
| `ok` | Everything works |
| `degraded` | Photos are accepted and wait, but nobody recognises them: the worker is missing |
| `unavailable` (`503`) | Photos cannot be accepted; `checks` names what is down |

## Let cameras in

1. In `.env`, set `API_ADDRESS=0.0.0.0`, then run `docker compose up -d`. Until then only this computer can reach the API.
2. Make a token for each camera. It can only send photos as that camera and read its results:

   ```bash
   docker compose run --rm ops camera-token front-door
   ```

3. Give the camera the token, the address `https://192.168.1.20:8443` and the file `tls/ca.crt`, which tells it to trust this computer.

A single token cannot be cancelled before it expires (`--days`, 365 unless you say otherwise). If one is stolen, see [below](#a-camera-token-was-stolen).

With Docker Desktop, all devices seem to have the same address. They then share `RATE_LIMIT_REQUESTS` and the limit for wrong admin tokens; raise the first one in `.env` if you have more than a few cameras. On Linux each device has its own.

## Register and remove people

```bash
TOKEN=$(grep ^ADMIN_API_TOKEN= .env | cut -d= -f2)
curl --cacert tls/ca.crt -H "X-Admin-Token: $TOKEN" -F "display_name=Alice" -F "frame=@alice.jpg;type=image/jpeg" https://localhost:8443/identities/register
```

Or use the [dashboard](use-the-dashboard.md) at `https://localhost:8443/dashboard`.

## Accounts for the dashboard

Give each person who uses the dashboard an account, so that the access record shows who did what. Add the first administrator on the server:

```bash
docker compose exec api python -m fr_ingest.accounts add-admin asha
```

It asks for a first password; they choose their own when they first sign in. They add the other accounts on the dashboard, under **Accounts**. The same command gives a forgotten administrator password a new first one. Signing in with the token also works, as an administrator called "access key". Everything else is in [register identities](register-identities.md). The older page `/tools/register` is off, because it needs no sign-in.

## Get alerts

Alerts are shown on `http://localhost:9093`. To get them on your phone or by email, open `alertmanager.yml`, remove the `#` in front of Telegram, email or ntfy, fill it in, and run `docker compose restart alertmanager`. To see whether it works, stop the worker for 3 minutes: `docker compose stop worker`, later `docker compose start worker`.

| Alert | When |
| ----- | ---- |
| Nobody is being recognised | The worker is gone or stuck for 1 to 3 minutes |
| Cameras cannot send photos | The API does not answer for 2 minutes |
| The database / queue / storage does not work | For 2 minutes |
| Recognition is falling behind | More than 200 photos wait for 5 minutes |
| Some photos could not be processed, the API answers with errors, a part keeps restarting | As soon as it happens repeatedly |
| There is no recent backup | The last good one is older than 30 hours |
| The disk is almost full | Less than 10% free |
| The HTTPS certificate expires soon | 3 weeks before |

If the whole computer is off, it cannot tell you. The last part of `alertmanager.yml` shows how an outside service can do that.

Visitors are not reported this way: [notifications](notifications.md) about them still only go to the log.

## Backups

A backup is made every day, and then restored into a separate database to prove that it works. Only then does it get its final name. Backups are in `backups/`, encrypted, and deleted after 30 days (`BACKUP_KEEP_DAYS`).

**Copy the folder `backups` to another disk or computer regularly**, or set `BACKUP_DIR` to one. A backup on the same disk does not help when that disk breaks. If you change `BACKUP_DIR`, move the whole folder there first, including `removed`.

| In the backup | Not in the backup |
| ------------- | ----------------- |
| Registered people, their face data, all events and the history | Camera photos (deleted after 30 days anyway), photos still waiting in the queue |

Make one now:

```bash
docker compose run --rm backup backup
```

### Bring one back

```bash
docker compose stop api worker
docker compose run --rm backup restore latest
docker compose up -d
```

Use the name of a file instead of `latest` to go further back. What is in the database now is backed up first, so you can undo this; that backup is then the `latest`. If the current database is beyond saving, add `--discard-current`. Until the last step, the current database is not touched.

**Removed people stay removed.** `backups/removed/people.jsonl` lists the numbers (no names) of everybody who was removed. Restoring removes them again, so keep this file together with your backups. Restoring stops if it is missing. A copy of the folder only knows about removals made before you copied it.

### After losing the computer

1. Install Docker, get this project, and put your copies of `.env`, `secrets` and `backups` into `infra/production`.
2. In `.env`, set `APP_UID` and `APP_GID` to what `id -u` and `id -g` print.
3. Run `docker build -t face-recognition:local ../..`, then `docker compose run --rm ops certificate 192.168.1.30` with the address of the new computer. If that changed, tell your cameras. Set up [alerts](#get-alerts) again.
4. Start and fill the database: `docker compose up -d postgres redis minio minio-init migrate`, then `docker compose run --rm backup restore latest`, then `docker compose up -d`.

## Keep it running

| Task | Command |
| ---- | ------- |
| See what runs | `docker compose ps` |
| Read a log | `docker compose logs --tail 100 worker` |
| Update to a new version | Make a backup first. `git pull`, `docker build -t face-recognition:local ../..`, then `docker compose run --rm migrate` while the old version keeps working (with a large history an update can take a while, see [database memory](../configuration.md#database-memory)), then `docker compose up -d` |
| Renew the certificate (every 13 months; an alert reminds you) | `docker compose run --rm ops certificate`, then `docker compose restart api`. Cameras keep working |
| Add an address to the certificate | `docker compose run --rm ops certificate 192.168.1.20 door.example`; name all of them |
| Stop everything, keep all data | `docker compose down` |

Never use `docker compose down -v`: it deletes the database.

### What starts again by itself

Every part is restarted when it crashes, and when Docker starts with the computer, in whatever order. A worker that hangs for 5 minutes ends itself and is restarted. Photos that were accepted wait in the queue meanwhile. While the API, the storage, the queue or the database restarts, new photos can be refused for some seconds (`502`, `503` or no answer); the camera has to send them again. After a restart of the computer with disk encryption, somebody has to sign in before Docker can start.

### A camera token was stolen

Tokens of all cameras have to be replaced, because they are signed with the same key:

1. Delete `secrets/camera-signing.key` and run `docker compose run --rm ops new-camera-key`. It prints a new line for `.env`.
2. Replace the line `JWT_PUBLIC_KEY_PEM` in `.env` by it, and run `docker compose up -d`.
3. Make new tokens for your cameras.

## How it is protected

- Only the API can be reached from other computers, and only with HTTPS. The pages for measurements and alerts are for this computer only.
- Database, Redis, storage and queue are in a network of their own without access to the internet. Each needs its own password. Connections between them are not encrypted, because they never leave this computer.
- The app may only use its own four buckets. Its programs cannot change their own files, and run without administrator rights.
- `/healthz` and `/metrics` need no sign-in. They show no names, but do show the names of cameras.

## Test the installation

`python -m pytest -m production` starts a separate copy and breaks it on purpose: crashes, a wrong start order, a lost disk, a damaged backup, a worker that hangs. It needs about 8 minutes and does not touch your data.
