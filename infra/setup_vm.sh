#!/usr/bin/env bash
# Prepare the replay-main VM (Ubuntu 24.04): data disk at /data, Docker +
# Compose, gVisor runsc, Google Ops Agent. Safe to re-run: every step checks
# first and skips what is already done. See infra/README.md.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "setup_vm.sh: must run as root (sudo infra/setup_vm.sh)" >&2
  exit 1
fi

DATA_DISK="${DATA_DISK:-/dev/disk/by-id/google-replay-data}"

if [[ ! -b $DATA_DISK ]]; then
  echo "setup_vm.sh: data disk $DATA_DISK is not a block device; set DATA_DISK to the right path" >&2
  exit 1
fi

installed() {
  dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q 'install ok installed'
}

# blkid -p probes the disk itself (no cache). Exit 2 means no signature at all:
# no filesystem and no partition table, so the disk is blank and safe to format.
rc=0
fstype=$(blkid -p -s TYPE -o value "$DATA_DISK") || rc=$?
if [[ $rc -eq 2 ]]; then
  echo "==> formatting $DATA_DISK as ext4"
  mkfs.ext4 -m 0 -E lazy_itable_init=0,lazy_journal_init=0,discard "$DATA_DISK"
elif [[ $rc -eq 0 && $fstype == ext4 ]]; then
  echo "==> $DATA_DISK already ext4, skipped format"
else
  echo "setup_vm.sh: $DATA_DISK has a signature other than ext4 (blkid exit $rc, type '${fstype:-none}'); refusing to format" >&2
  exit 1
fi

uuid=$(blkid -p -s UUID -o value "$DATA_DISK")
if grep -q "^UUID=${uuid}[[:space:]]" /etc/fstab; then
  echo "==> fstab entry for /data exists, skipped"
else
  echo "==> adding /data to /etc/fstab"
  echo "UUID=$uuid /data ext4 discard,defaults,nofail 0 2" >>/etc/fstab
fi

mkdir -p /data
if mountpoint -q /data; then
  echo "==> /data already mounted, skipped"
else
  echo "==> mounting /data"
  mount /data
fi

echo "==> creating /data/{postgres,market,bots,runs}"
mkdir -p /data/postgres /data/market /data/bots /data/runs

docker_pkgs=(docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin)
missing=0
for pkg in "${docker_pkgs[@]}"; do
  installed "$pkg" || missing=1
done
if [[ $missing -eq 0 ]]; then
  echo "==> Docker already installed, skipped"
else
  echo "==> installing Docker Engine + Compose plugin"
  apt-get update
  apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  # shellcheck source=/dev/null
  codename=$(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $codename stable" \
    >/etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get install -y "${docker_pkgs[@]}"
fi
systemctl enable --now docker

if installed runsc; then
  echo "==> gVisor already installed, skipped"
else
  echo "==> installing gVisor (runsc)"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://gvisor.dev/archive.key | gpg --dearmor --yes -o /etc/apt/keyrings/gvisor-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" \
    >/etc/apt/sources.list.d/gvisor.list
  apt-get update
  apt-get install -y runsc
fi

# Registering merges a "runsc" runtime into /etc/docker/daemon.json and keeps
# the other keys. It only adds the runtime; runc stays the default, and the
# sandbox asks for gVisor per container with --runtime=runsc.
if docker info --format '{{json .Runtimes}}' | grep -q '"runsc"'; then
  echo "==> runsc already registered with Docker, skipped"
else
  echo "==> registering runsc with Docker"
  runsc install
  systemctl restart docker
fi

if installed google-cloud-ops-agent; then
  echo "==> Ops Agent already installed, skipped"
else
  echo "==> installing Google Ops Agent"
  tmp=$(mktemp -d)
  curl -fsSL https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh -o "$tmp/add-google-cloud-ops-agent-repo.sh"
  bash "$tmp/add-google-cloud-ops-agent-repo.sh" --also-install
  rm -rf "$tmp"
fi

echo "==> done"
