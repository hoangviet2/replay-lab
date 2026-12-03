# infra/

Scripts for the `replay-main` VM (see `docs/ARCHITECTURE.md` §2 "The VM" and Flow G "Backups").

- `setup_vm.sh`: prepares the VM (data disk at `/data`, Docker + Compose, gVisor `runsc`, Google Ops Agent). Safe to re-run.
- `backup.sh`: nightly `pg_dump` → gzip → `gs://$BACKUP_BUCKET/backups/postgres/<YYYY-MM-DD>.sql.gz`.

Run these steps in order.

## 1. Create the VM, data disk and bucket

Follow `docs/GETTING_STARTED.md` §4. One addition: the VM needs **write** access to the bucket, otherwise backups fail to upload. GCE's default scopes only allow reading from Cloud Storage.

Do **not** just give the default Compute Engine service account the `cloud-platform` scope. On many projects that account has `roles/editor`, and every container on the VM (including the internet-facing `api`) can fetch its token from the metadata server, so one SSRF or RCE would hand over the whole project. Instead, run the VM as a dedicated service account that can only write logs/metrics (for the Ops Agent) and objects in this one bucket:

```bash
PROJECT=$(gcloud config get-value project)
SA=replay-vm@$PROJECT.iam.gserviceaccount.com
gcloud iam service-accounts create replay-vm --display-name="replay-main VM"
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role=roles/logging.logWriter
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role=roles/monitoring.metricWriter
gcloud storage buckets add-iam-policy-binding gs://<bucket> \
  --member="serviceAccount:$SA" --role=roles/storage.objectAdmin
```

With a dedicated account, the `cloud-platform` scope is safe: the IAM roles above are what actually limit it. Either add `--service-account="$SA" --scopes=cloud-platform` to the `gcloud compute instances create` command, or switch an existing VM (it must be stopped):

```bash
gcloud compute instances stop replay-main --zone=<zone>
gcloud compute instances set-service-account replay-main --zone=<zone> \
  --service-account="$SA" --scopes=cloud-platform
gcloud compute instances start replay-main --zone=<zone>
```

The dumps hold user emails and password hashes, so also make sure the bucket can never be public:

```bash
gcloud storage buckets update gs://<bucket> --public-access-prevention --uniform-bucket-level-access
```

## 2. Get the repo onto the VM and run `setup_vm.sh`

These docs assume the repo lives at `/opt/replay-lab`:

```bash
sudo git clone https://github.com/<owner>/replay-lab.git /opt/replay-lab
cd /opt/replay-lab
sudo infra/setup_vm.sh
```

The script formats the data disk at `/dev/disk/by-id/google-replay-data` (the disk created as `replay-data`). Use a different disk with `sudo DATA_DISK=/dev/disk/by-id/google-<name> infra/setup_vm.sh`.

**Warning:** the script formats the disk only when it is completely blank. If `blkid -p` finds any signature on it (a filesystem other than ext4, or a partition table), the script stops and formats nothing. If you really want to wipe such a disk, do it by hand after checking it holds nothing you need. An existing ext4 disk is reused as is.

## 3. Create `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Set the bucket name (without `gs://`) in `.env`:

```
BACKUP_BUCKET=replay-lab-archive-<unique-suffix>
```

`backup.sh` reads only this one line from `.env`; it never loads the rest of the file.

Also replace the placeholders the stack reads:

- `SITE_ADDRESS`: the VM's domain (e.g. `replaylab.example.com`). Caddy gets an HTTPS certificate for it automatically, so its DNS record must already point at the VM.
- `POSTGRES_PASSWORD`: a strong password, e.g. `openssl rand -hex 24`. Put the same password in `DATABASE_URL` (URL-encode it if it has special characters).
- `JWT_SECRET`: generate one with `openssl rand -hex 32`.

## 4. Start the stack

```bash
docker compose up -d --build
docker compose exec api alembic upgrade head
```

## 5. Nightly backup cron

Test a manual run first; it prints the uploaded object URL:

```bash
sudo /opt/replay-lab/infra/backup.sh
```

Then add this line to root's crontab (`sudo crontab -e`):

```
0 3 * * * /opt/replay-lab/infra/backup.sh >> /var/log/replay-backup.log 2>&1
```

Cron uses the VM's local time. GCE Ubuntu images run in UTC, so this is 03:00 UTC. Check with `timedatectl` (look for `Time zone: Etc/UTC`).

## 6. Keep backups for 30 days (bucket lifecycle rule)

Save this as `lifecycle.json`:

```json
{
  "rule": [
    {
      "action": { "type": "Delete" },
      "condition": { "age": 30, "matchesPrefix": ["backups/postgres/"] }
    }
  ]
}
```

```bash
gcloud storage buckets update gs://<bucket> --lifecycle-file=lifecycle.json
```

The `matchesPrefix` is required: the same bucket also holds archived market data, which must never expire. Without the prefix the rule would delete that too.

## 7. Monthly restore drill

A backup you have never restored is not a backup. Once a month, restore the newest dump into a throwaway container:

```bash
# Newest dump (names are YYYY-MM-DD, so they sort by date); umask keeps it private
umask 077
latest=$(gcloud storage ls gs://<bucket>/backups/postgres/ | sort | tail -n 1)
gcloud storage cp "$latest" /tmp/restore.sql.gz

# Throwaway Postgres; wait until it accepts TCP connections (init is done)
docker run -d --name restore-drill -e POSTGRES_PASSWORD=drill postgres:16
until docker exec restore-drill pg_isready -h 127.0.0.1 -U postgres; do sleep 1; done

# Restore, stopping at the first error
gunzip -c /tmp/restore.sql.gz | docker exec -i restore-drill psql -U postgres -v ON_ERROR_STOP=1

# Sanity check: tables exist and users has rows
docker exec restore-drill psql -U postgres -c '\dt' -c 'SELECT count(*) FROM users;'

# Clean up
docker rm -f restore-drill
rm /tmp/restore.sql.gz
```

If `.env` sets `POSTGRES_USER` to something other than `postgres`, the dump assigns table ownership to that role. Create it before restoring: `docker exec restore-drill psql -U postgres -c 'CREATE ROLE <user>'`.
