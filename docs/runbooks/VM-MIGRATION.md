# Runbook: Migrate the Working Environment to a User-Controlled Linux VM

| Field | Value |
|---|---|
| Title | VM-MIGRATION |
| Status | Proposed |
| Date | 2026-12-11 |
| Owner | Portfolio Owner |
| Related | SPEC-001, SPEC-002, ADR-005 |

> Commands marked **VERIFY** are from memory and must be checked against official documentation before use. Inventory facts were taken 2026-12-11.

---

## 1. Objective, Owner, Scope

**Objective.** Move the project's working environment from the current ephemeral cloud machine to a Linux VM the owner controls. The VM must hold the code, a hardened shell environment, the Claude Code setup and a daily portfolio run. No secret may be copied from the old machine.

**Owner.** Portfolio Owner (executes all steps; wallet addresses and API keys are entered locally on the VM only, never via chat or git).

**In scope**

- Clone the repo and check out `phase1/architecture-and-research` (latest 02f8e42).
- Install and test `tracks/personal-portfolio`.
- Recreate the data root `~/portfolio-data`.
- Claude Code install and login.
- Daily systemd timer and an encrypted backup.

**Non-goals (explicitly NOT migrated)**

| Item | Reason |
|---|---|
| Old SSH key `~/.ssh/id_ed25519_github` | Private keys are never copied between machines; new key per machine |
| `~/.claude/.credentials.json` | Secret; log in again on the VM |
| Sandbox data root (812 KB, 1 snapshot) | Cheap to regenerate; sandbox is ephemeral |
| Old user-level `~/.claude/settings.json` (haiku, bypassPermissions, telegram plugin) | Already gone; bypassPermissions is unsafe on a host holding exchange keys |
| Merging to `main` | `main` (87b9ddf) is 4 commits behind; separate decision, recommend a reviewed PR |
| Visual roadmap | Private claude.ai artifact; persists in the account |

**Design decisions (with reasons)**

| # | Decision | Reason |
|---|---|---|
| 1 | New ed25519 key generated on the VM; old key removed from GitHub after cutover | The old key lived on an ephemeral machine of unknown custody |
| 2 | Re-login to Claude Code; use default or `acceptEdits` mode plus an allowlist; no `bypassPermissions` | VM will hold an exchange key; an unattended agent with no prompts is too much blast radius |
| 3 | Fresh first run, no data copy | Only 1 snapshot to lose; avoids moving files that contain addresses |
| 4 | New read-only Binance key, IP-restricted to the VM static IP, stored only in `~/portfolio-data/.env` (600) | Never reuse keys across machines |
| 5 | Ubuntu 24.04 LTS (**assumption**), static IP, UTC, chrony, key-only SSH, SSH-only firewall, unattended upgrades, disk/home encryption if available | Baseline hardening; Binance signed requests fail on clock skew (-1021) |
| 6 | `systemd --user` timer plus `loginctl enable-linger` (not system-level) | Runs as the unprivileged owner, so data root and `.env` are owned by that user; no root-level unit that could read secrets; units live in `~/.config/systemd/user` and need no sudo to edit. Tradeoff: depends on linger, checked in AC8 |

---

## 2. Pre-Migration Checklist (old machine)

```bash
cd /root/crypto-quant-platform
git status -sb                                              # expect: clean, branch up to date with origin
git fetch origin
git log origin/phase1/architecture-and-research -1 --oneline   # expect: 02f8e42 ...
git log -1 --oneline                                        # must equal the line above
```

| Check | Expected |
|---|---|
| Working tree clean, branch pushed | Yes |
| Anything else to save? | No: Claude memory files for this project do not exist; data root is disposable; roadmap is in the claude.ai account |
| Note the user's wallet addresses from your own records | Needed in step 3.7 (type them on the VM) |

---

## 3. Step-by-Step on the New VM

### 3.1 OS hardening (Ubuntu 24.04 LTS assumed)

```bash
sudo apt-get update && sudo apt-get -y upgrade
sudo timedatectl set-timezone UTC
sudo apt-get install -y unattended-upgrades ufw
sudo dpkg-reconfigure -plow unattended-upgrades      # choose Yes (interactive)

# Firewall: inbound SSH only. Keep your current SSH session open while enabling.
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw enable

# SSH: key-only, no root login (confirm key login works in a second session FIRST)
sudo tee /etc/ssh/sshd_config.d/99-hardening.conf >/dev/null <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
CONF
sudo sshd -t && sudo systemctl reload ssh            # VERIFY service name is "ssh" on your image
```

Disk encryption cannot be added after the fact on most VMs. Enable provider volume encryption at creation, or keep secrets in an encrypted home directory (VERIFY provider options). Record the choice in Open Questions.

### 3.2 Packages and clock

```bash
sudo apt-get install -y git python3 python3-venv python3-pip chrony
python3 --version                                    # must be >= 3.11 (Ubuntu 24.04 ships 3.12)
sudo systemctl enable --now chrony
chronyc tracking | grep -E 'Leap status|System time' # expect: Normal, offset in milliseconds
timedatectl | grep -E 'System clock synchronized|Time zone'
```

### 3.3 SSH key for GitHub (Host alias, not core.sshCommand)

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_github -C "vm-$(hostname)-$(date +%F)"   # set a passphrase
chmod 700 ~/.ssh
cat >> ~/.ssh/config <<'CONF'
Host github.com
    HostName github.com
    User git
    IdentityFile ~/.ssh/id_ed25519_github
    IdentitiesOnly yes
CONF
chmod 600 ~/.ssh/config
cat ~/.ssh/id_ed25519_github.pub                     # PUBLIC key only: paste into GitHub
```

Add the public key in GitHub: Settings, SSH and GPG keys (account key), or repo Settings, Deploy keys with "Allow write access" (preferred for least privilege; scoped to this repo only). Then verify:

```bash
ssh -T git@github.com    # expect: "Hi <user>! You've successfully authenticated..." (exit status 1 is normal)
```

Verify the host key fingerprint offered on first connect against GitHub's published fingerprints (VERIFY at docs.github.com).

### 3.4 Clone and checkout

```bash
mkdir -p ~/src && cd ~/src
git clone git@github.com:quin345/crypto-quant-platform.git
cd crypto-quant-platform
git checkout phase1/architecture-and-research
git log -1 --oneline                                 # expect: 02f8e42
```

The old machine's `core.sshCommand` is not needed; the Host alias replaces it. Set identity locally if you will commit: `git config user.name` and `git config user.email` (use a no-reply GitHub address).

### 3.5 Virtualenv, install, tests

```bash
cd ~/src/crypto-quant-platform
python3 -m venv .venv && . .venv/bin/activate
pip install --upgrade pip
pip install -e "tracks/personal-portfolio[dev]"
cd tracks/personal-portfolio
python -m pytest -o addopts="-m 'not live'" -q       # expect: 315 passed
cd ~/src/crypto-quant-platform
```

### 3.6 Data root (outside the repo)

```bash
mkdir -p ~/portfolio-data/{raw,normalized,snapshots,reports,logs}
chmod 700 ~/portfolio-data
umask 077                                            # new files default to 600 in this shell
cp tracks/personal-portfolio/config.example.toml ~/portfolio-data/config.toml
chmod 600 ~/portfolio-data/config.toml
```

The CLI refuses a data root inside any git work tree (exit 3), so keep it at `~/portfolio-data`.

### 3.7 Configure and first on-chain run

Edit `~/portfolio-data/config.toml` locally on the VM (nano/vim):

- Replace the placeholder `[[wallets]]` address with your own public address. Never paste it into chat or git.
- Replace or delete the placeholder token entries (`0x...0001`, `0x...0002`).
- Set `[binance] enabled = false` until step 3.9.

```bash
. ~/src/crypto-quant-platform/.venv/bin/activate
python -m portfolio --data-root ~/portfolio-data run --onchain
echo "exit=$?"                                       # 0 = clean, 1 = partial (see report), 3 = data root in git, 4 = no data
ls -l ~/portfolio-data/reports/
```

Open the report: copy it to your workstation (`scp vm:portfolio-data/reports/dashboard.html .`) and open it in a browser, or `python3 -m http.server --bind 127.0.0.1` over an SSH tunnel (VERIFY). Do not open inbound ports for this.

### 3.8 Claude Code

Install and log in following the official docs (VERIFY: current install command and login flow at https://docs.claude.com, search "Claude Code setup"). Do not copy credentials from the old machine.

```bash
cd ~/src/crypto-quant-platform
claude          # VERIFY: first run prompts for login; choose the account method you use
```

Inside the session, confirm the project config loaded (VERIFY the exact slash commands):

| Check | Expected |
|---|---|
| `/agents` | Lists `scout`, `implementer`, `architect` from `.claude/agents/` |
| Model | `opus` from repo `.claude/settings.json` |
| CLAUDE.md | Loaded (task routing and Quant Platform Constitution) |
| Permission mode | default or `acceptEdits`; NOT `bypassPermissions` |

Create `~/.claude/settings.json` only if needed. Suggested minimum (VERIFY schema against docs):

```json
{
  "permissions": {
    "defaultMode": "default",
    "deny": ["Read(~/portfolio-data/.env)", "Read(~/.ssh/**)"]
  }
}
```

Re-enable plugins (e.g. telegram) only if needed.

### 3.9 Binance key (ONLY after VERIFY items are done)

Gate: SPEC-002 section 5.12 VERIFY items and AC14 must be checked against official Binance docs and the spec corrected. Until then keep `[binance] enabled = false`. SPEC-002 notes Simple Earn and futures reads may need extra permission (VERIFY).

1. Binance: API Management, create a new key, enable **reading only** (no trading, no withdrawals, no transfers).
2. Restrict to the VM static public IP (`curl -4 ifconfig.me` on the VM).
3. Store it without leaving it in shell history:

```bash
umask 077
read -r -s -p 'API key: ' BK; echo
read -r -s -p 'API secret: ' BS; echo
printf 'BINANCE_API_KEY=%s\nBINANCE_API_SECRET=%s\n' "$BK" "$BS" > ~/portfolio-data/.env
unset BK BS
chmod 600 ~/portfolio-data/.env
ls -l ~/portfolio-data/.env                          # expect: -rw-------
```

4. Set `[binance] enabled = true` in `config.toml`, then run `python -m portfolio --data-root ~/portfolio-data run` manually once and review coverage rows before scheduling.

### 3.10 Daily schedule: systemd user timer

```bash
sudo loginctl enable-linger "$USER"                  # user timers run without an open login
mkdir -p ~/.config/systemd/user
```

`~/.config/systemd/user/portfolio-run.service`

```ini
[Unit]
Description=Personal portfolio daily collect + build + dashboard (SPEC-002)

[Service]
Type=oneshot
WorkingDirectory=%h/src/crypto-quant-platform/tracks/personal-portfolio
EnvironmentFile=-%h/portfolio-data/.env
ExecStart=%h/src/crypto-quant-platform/.venv/bin/python -m portfolio --data-root %h/portfolio-data run
UMask=0077
Nice=10
TimeoutStartSec=30min
# Exit 1 (partial snapshot) is left as a failure on purpose so it is visible in `systemctl --user --failed`.
```

`~/.config/systemd/user/portfolio-run.timer`

```ini
[Unit]
Description=Daily portfolio run

[Timer]
OnCalendar=*-*-* 06:15:00 UTC
RandomizedDelaySec=300
Persistent=true
Unit=portfolio-run.service

[Install]
WantedBy=timers.target
```

```bash
systemctl --user daemon-reload
systemd-analyze verify ~/.config/systemd/user/portfolio-run.service ~/.config/systemd/user/portfolio-run.timer
systemctl --user enable --now portfolio-run.timer
systemctl --user list-timers portfolio-run.timer
systemctl --user start portfolio-run.service         # test run now
journalctl --user -u portfolio-run.service -n 30 --no-pager
```

If `systemctl --user` fails over SSH with a bus error, set `export XDG_RUNTIME_DIR=/run/user/$(id -u)` (VERIFY). TWR needs at least 2 complete snapshots, so expect "Insufficient history" for the first day.

Log retention: the CLI writes `logs/run-<run_id>.log` and `.json`; journald holds service output.

```bash
# Prune run logs older than 90 days (add as a second timer or run monthly by hand)
find ~/portfolio-data/logs -type f -mtime +90 -print      # review first; replace -print with -delete when satisfied
```

### 3.11 Backup (encrypted, not to git)

`~/portfolio-data` holds addresses and possibly `.env`. Back it up as an encrypted archive to a destination you control (see Open Questions). Exclude `.env`, since the key can be recreated.

```bash
sudo apt-get install -y age
age-keygen -o ~/.config/backup-age-key.txt && chmod 600 ~/.config/backup-age-key.txt
# Copy the key file OFFLINE (password manager); without it backups are unreadable.
RECIP=$(grep -o 'age1[0-9a-z]*' ~/.config/backup-age-key.txt | head -1)
tar -C ~ --exclude='portfolio-data/.env' -czf - portfolio-data \
  | age -r "$RECIP" > ~/portfolio-backup-$(date +%F).tar.gz.age
# Then copy the .age file off the VM (rclone/scp/provider snapshot). VERIFY destination.
# Restore test: age -d -i ~/.config/backup-age-key.txt FILE.age | tar -tzf - | head
```

Alternative: provider volume snapshots, if the volume is encrypted.

---

## 4. Acceptance Criteria

| # | Criterion | Check |
|---|---|---|
| AC1 | Branch present at expected commit | `git -C ~/src/crypto-quant-platform log -1 --oneline` shows 02f8e42 |
| AC2 | Tests pass | `python -m pytest -o addopts="-m 'not live'" -q` in `tracks/personal-portfolio` shows 315 passed |
| AC3 | Git push works from the VM | `git push --dry-run origin phase1/architecture-and-research` succeeds (or push a trivial doc change on a scratch branch) |
| AC4 | On-chain run succeeds | `run --onchain` exits 0, or 1 with a documented partial-snapshot cause (SPEC-002 AC11) |
| AC5 | No full wallet address in report | `grep -c "<full address>" ~/portfolio-data/reports/dashboard.html` prints 0 (type the address into the command locally; do not save it in a script) |
| AC6 | Permissions | `stat -c '%a %n' ~/portfolio-data ~/portfolio-data/.env ~/portfolio-data/config.toml` shows 700, 600, 600 |
| AC7 | Clock sync | `chronyc tracking` shows Normal; `timedatectl` shows synchronized, UTC |
| AC8 | Timer armed and fires | `systemctl --user list-timers portfolio-run.timer` shows a NEXT time; after the first scheduled fire, `systemctl --user status portfolio-run.service` shows a new run; `loginctl show-user "$USER" -p Linger` shows `Linger=yes` |
| AC9 | Old SSH key removed from GitHub | GitHub Settings, SSH keys (and deploy keys) no longer lists the old key; recorded after cutover |
| AC10 | No secrets in repo | commands below print nothing |
| AC11 | Claude agents load | `/agents` lists scout, implementer, architect; mode is not bypassPermissions |
| AC12 | Binance gate respected | `.env` exists only after AC14 (SPEC-002) VERIFY items are done; key is read-only and IP-restricted |
| AC13 | Hardening | `sudo ufw status` shows only SSH; `sudo sshd -T \| grep -E 'passwordauthentication\|permitrootlogin'` shows `no` for both |
| AC14 | Backup restores | Restore test in 3.11 lists the archive contents |

```bash
cd ~/src/crypto-quant-platform
git grep -nIE 'BINANCE_API_(KEY|SECRET)=[^%$ ]' -- . ':!docs/runbooks/VM-MIGRATION.md' || true
git grep -nIE 'BEGIN (OPENSSH|RSA|EC) PRIVATE KEY' || true
git ls-files | grep -E '(^|/)\.env|config\.toml$|\.parquet$' || true
git status --short                                   # expect: empty
```

---

## 5. Failure Modes

| # | Failure | Detection | Mitigation |
|---|---|---|---|
| 1 | Clock skew; Binance error -1021 | Coverage error rows; `chronyc tracking` offset large | Enable chrony; `recv_window_ms` stays at 5000; never widen it to mask skew |
| 2 | VM IP changed or not whitelisted; Binance -2015 / auth errors | Binance coverage rows error from first call | Use a static IP; update the key's IP restriction; do not remove the restriction |
| 3 | RPC rate limits (HTTP 429), esp. Robinhood Chain | `http_stats` in run summary; partial snapshot, exit 1 | Raise `min_interval_ms`; retry later; check SPEC-002 backoff |
| 4 | Disk full | `df -h ~`; run fails writing raw/ | Prune old logs; resize disk; alert at 80% (section 6) |
| 5 | Timer silently not running (linger off, unit not enabled, user bus missing) | `list-timers` shows no NEXT; no new `run-*.log`; stale report | `loginctl enable-linger`; `systemctl --user enable --now`; freshness check (section 6) |
| 6 | Key leaked in shell history or process list | `grep -i binance ~/.bash_history`; key visible in `ps` | Use `read -s` or a leading space with `HISTCONTROL=ignorespace`; rotate the key at once if exposed |
| 7 | Wrong permissions on `.env` / data root | AC6 stat check | `chmod 700` dir, `chmod 600` files; `UMask=0077` in unit |
| 8 | Python version mismatch (< 3.11) | `pip install -e` fails on requires-python | Use Ubuntu 24.04 (3.12) or install a newer Python (VERIFY deadsnakes or uv) |
| 9 | Lost SSH access after hardening | Second session cannot log in | Test key login in a second session before closing the first; provider console as fallback |
| 10 | GitHub push denied (deploy key read-only, wrong key) | `ssh -T` greets a different user or push fails | Enable write access on the deploy key; check `IdentitiesOnly` and Host alias |
| 11 | Data root created inside the repo | CLI exit 3 | Keep `~/portfolio-data` outside any git work tree |
| 12 | Backup unreadable (age key lost) | Restore test fails | Store the age key offline; run the restore test quarterly |
| 13 | Binance VERIFY items skipped | AC14 (SPEC-002) unchecked | Keep `binance.enabled = false` until done |
| 14 | Bypass-permissions Claude session on a host with keys | `~/.claude/settings.json` shows bypassPermissions | Use default/acceptEdits and the deny list in 3.8 |

---

## 6. Monitoring After Migration (personal batch)

| Signal | Check | Frequency |
|---|---|---|
| Report freshness | `find ~/portfolio-data/reports -name dashboard.html -mmin -1500` returns the file (less than 25h old; matches `stale_after_hours = 24`) | Daily glance |
| Coverage errors | Data-quality table in the dashboard; run exit code in `journalctl --user -u portfolio-run.service` | Daily |
| Timer status | `systemctl --user list-timers portfolio-run.timer`; `systemctl --user --failed` | Weekly |
| Snapshot count | `ls ~/portfolio-data/snapshots \| wc -l` grows by 1 per day (TWR needs at least 2) | Weekly |
| Disk | `df -h ~` under 80%; `du -sh ~/portfolio-data` | Weekly |
| Clock | `chronyc tracking` | Monthly |
| Backups | Newest `.age` file under 8 days old; restore test | Weekly / quarterly |
| Optional failed-run notification | `OnFailure=` unit that sends a message through a channel you control (email or chat webhook); keep the webhook URL outside the repo | Optional |

---

## 7. Rollback

- The old environment is ephemeral and is not a fallback. GitHub stays the source of truth.
- Nothing destructive is done to the repo: no force-push, no history rewrite, no merge to `main`.
- If the VM setup fails, discard the VM and repeat from section 3; re-clone from GitHub.
- If the VM is compromised or key custody is in doubt: remove the VM's key from GitHub, revoke the Binance API key, then rebuild.
- Cutover cleanup (after AC1 to AC8 pass): delete the old SSH key from GitHub (AC9).

---

## 8. Open Questions for the Owner

| # | Question | Impact |
|---|---|---|
| 1 | VM provider and region? | Disk encryption, snapshots, console access |
| 2 | Is Ubuntu 24.04 LTS acceptable? | Package names and Python version |
| 3 | Is a static public IPv4 available (and is Binance restricted to IPv4)? | Binance IP restriction (failure mode 2) |
| 4 | Backup destination (object storage, second machine, provider snapshots)? | Section 3.11 |
| 5 | Run Claude Code on the VM or on a local machine? | If local, 3.8 is skipped and the VM only needs the portfolio run |
| 6 | Account-level SSH key or repo deploy key? | Blast radius if the VM is compromised |
| 7 | Review and merge `phase1/architecture-and-research` to `main` via PR? | Separate decision, not part of this migration |
