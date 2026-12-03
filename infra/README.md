# infra/

Scripts for the `replay-main` VM (see `docs/ARCHITECTURE.md` §2 "The VM" and Flow G "Backups").

- `setup_vm.sh`: prepares the VM (data disk at `/data`, Docker + Compose, gVisor `runsc`, Google Ops Agent). Safe to re-run.
- `backup.sh`: nightly `pg_dump` → gzip → `gs://$BACKUP_BUCKET/backups/postgres/<YYYY-MM-DD>.sql.gz`.

Run these steps in order.

## 1. Create the VM, data disk and bucket

Follow `docs/GETTING_STARTED.md` §4. One addition: the VM's service account needs **write** access to the bucket, otherwise backups fail to upload. GCE's default scopes only allow reading from Cloud Storage.

Either add `--scopes=cloud-platform` to the `gcloud compute instances create` command, or fix an existing VM (it must be stopped):

```bash
gcloud compute instances stop replay-main --zone=<zone>
gcloud compute instances set-service-account replay-main --zone=<zone> --scopes=cloud-platform
gcloud compute instances start replay-main --zone=<zone>
```

Then grant the service account write access on the bucket:

```bash
SA=$(gcloud compute instances describe replay-main --zone=<zone> --format='value(serviceAccounts[0].email)')
gcloud storage buckets add-iam-policy-binding gs://<bucket> \
  --member="serviceAccount:$SA" --role=roles/storage.objectAdmin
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

## 4. Start the stack

```bash
docker compose up -d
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
# Newest dump (names are YYYY-MM-DD, so they sort by date)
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
