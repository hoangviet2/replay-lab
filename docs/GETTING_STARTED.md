# Getting started (for you, the human)

## 1. Put the project on your computer
1. Unzip `replay-lab.zip`. You get a `replay-lab/` folder with `CLAUDE.md` and `docs/`.
2. In a terminal:
   ```bash
   cd replay-lab
   git init
   git add .
   git commit -m "Project docs"
   ```
3. Create an empty **private** GitHub repo called `replay-lab`, then:
   ```bash
   git remote add origin git@github.com:<your-username>/replay-lab.git
   git push -u origin main
   ```

## 2. Install the tools on your laptop
- Docker Desktop
- Python 3.12 + `uv`
- Node.js (LTS) + npm
- Google Cloud CLI (`gcloud`), then run `gcloud auth login` and `gcloud config set project <your-project-id>`
- Claude Code

## 3. Start building with Claude Code
Open Claude Code inside `replay-lab/` and send:

> Read CLAUDE.md and everything in docs/. Then start milestone M0. Build it locally first with docker-compose.dev.yml, show me how to run it, and stop for my review when M0 is done.

After each milestone: review it, run the tests, commit, then say **"Start M1"**, and so on.

## 4. Create the Google Cloud VM (during M0)
Claude Code will write the setup scripts in `infra/`. These are the core commands, for reference (region `us-west1`, change if you like):

```bash
# Static IP
gcloud compute addresses create replay-ip --region=us-west1

# VM with a separate 200 GB data disk (kept even if the VM is deleted)
gcloud compute instances create replay-main \
  --zone=us-west1-b \
  --machine-type=e2-standard-4 \
  --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
  --boot-disk-size=30GB \
  --create-disk=name=replay-data,size=200GB,type=pd-balanced,auto-delete=no \
  --address=replay-ip \
  --tags=replay-web

# Firewall: web traffic open, SSH only from your IP
gcloud compute firewall-rules create replay-web --allow=tcp:80,tcp:443 --target-tags=replay-web
gcloud compute firewall-rules create replay-ssh --allow=tcp:22 --source-ranges=<YOUR_IP>/32 --target-tags=replay-web

# Storage bucket for backups + archived market data
gcloud storage buckets create gs://replay-lab-archive-<unique-suffix> --location=us-west1
```

Then point your domain's DNS A record at the static IP.

## 5. Order of work (and why)
1. **M0 infra**, then **M1 collector** right away. Order-book history only exists from the day the collector starts, so start it early.
2. M2–M4: bot runner, sandbox, API.
3. M5–M6: web app and leaderboard. Now you can invite friends to upload bots.
4. M7 forward tests, then M8 Arena as a stretch goal.

## Cost tips
- Stop the VM when you're not using it during M0–M5 (the collector can wait until M1 is finished).
- Check the GCP pricing calculator for current prices; set a **budget alert** in Billing.
