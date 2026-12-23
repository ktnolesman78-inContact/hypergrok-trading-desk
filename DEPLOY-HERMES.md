# Deploy HyperGrok on Hermes

This is the install plan for the Hermes agent harness on an Ubuntu 24.04 VDS. HyperGrok stays read-only research until Kevin says otherwise. Do not install with `--trust`. Do not place a mainnet key on the box during the first two stages.

The verified commit is `0bf11ffd25a6b642af34c17f9911a6986f79c391`, also stored in [`config/install-pin.txt`](config/install-pin.txt). A release tag is not a pin. After this fork changes, update that file and the marketplace `source.ref` values together; do not point them at `main`.

## 1. Dedicated user

Create a Unix user that owns nothing except this desk. Do not give it Kevin's other API secrets (`BLOFIN_API_*`, `HL_MAINNET_AGENT_KEY`, or any main-wallet key).

```bash
sudo useradd --system --create-home --shell /usr/sbin/nologin hypergrok
sudo mkdir -p /etc/hypergrok /var/lib/hypergrok/status
sudo chown root:hypergrok /etc/hypergrok
sudo chmod 750 /etc/hypergrok
sudo chown hypergrok:hypergrok /var/lib/hypergrok
```

## 2. Clone the verified commit

Do not pass a trust flag to the plugin installer. Clone this fork and check the SHA before loading skills.

Read the SHA from `config/install-pin.txt` on the branch you are about to deploy, then check that commit out. Compare `git rev-parse HEAD` with the SHA you read, not with a tag.

```bash
sudo -u hypergrok -H bash -lc '
  git clone https://github.com/ktnolesman78-inContact/hypergrok-trading-desk.git "$HOME/hypergrok-trading-desk"
  cd "$HOME/hypergrok-trading-desk"
  PIN="$(tr -d "[:space:]" < config/install-pin.txt)"
  git checkout "$PIN"
  test "$(git rev-parse HEAD)" = "$PIN"
  bash scripts/check.sh
'
```

After checkout, record the commit this machine is running. The in-tree pin names the reviewed install commit and cannot store a later commit's own hash.

```bash
sudo install -o root -g hypergrok -m 640 /dev/null /etc/hypergrok/install-pin.txt
# root then writes the checked-out SHA into that file, one line, no other text.
```

If `git rev-parse HEAD` is not that SHA, stop. Review `hooks/`, the manifests and `skills/hyperliquid-setup/SKILL.md` before enabling anything. The pin file records the commit to install. Checking it out is what makes `HEAD` equal that SHA.

Once `/etc/hypergrok/install-pin.txt` exists on a host, `scripts/desk_doctor.py` and `bash scripts/check.sh` run from any other checkout on that host FAIL the install HEAD check, because the default operator pin outranks the in-tree pin. Point `--pin-file` at a pin for that checkout, or run those commands only from the pinned tree.

## 3. Research only

No key. Public data only. Testnet is the default for the read tools.

```bash
sudo -u hypergrok -H bash -lc '
  cd "$HOME/hypergrok-trading-desk"
  python3 scripts/opening_bell.py --coin ETH
  python3 scripts/desk_doctor.py --offline --pin-file /etc/hypergrok/install-pin.txt
  python3 scripts/desk_status.py --desk-root /var/lib/hypergrok --mode research --network testnet --show
'
```

Report which skills, agents, rules and hooks loaded before going further.

## 4. Testnet

When Kevin asks for practice, he creates a testnet API (agent) wallet in the Hyperliquid app. It is trade-only: no withdraw permission. Never a main-wallet key or a seed phrase. Kevin enters the key through a secret input, not in chat.

Root writes the env file. The desk user can read it. The process does not inherit Kevin's other secrets.

```bash
sudo install -o root -g hypergrok -m 640 /dev/null /etc/hypergrok/api-wallet.env
# root then edits the file so it contains only:
# HYPERLIQUID_NETWORK=testnet
# HYPERLIQUID_ACCOUNT_ADDRESS=0x...
# HYPERLIQUID_PRIVATE_KEY=...
```

Do not create `~/.hyperliquid/api-wallet.key`. The send wrapper refuses that path.

Install the SDK only from the hashed requirements file, after Kevin asks for testnet:

```bash
sudo -u hypergrok -H bash -lc '
  python3 -m venv "$HOME/.hypergrok/venv"
  "$HOME/.hypergrok/venv/bin/python" -m pip install --require-hashes -r "$HOME/hypergrok-trading-desk/requirements/hyperliquid-sdk.txt"
'
```

Set `HYPERGROK_ENV_FILE=/etc/hypergrok/api-wallet.env` and `HYPERGROK_DESK_ROOT=/var/lib/hypergrok` for the hypergrok user's service, not in the repository. Record a daily PnL of `0` in the status file before the first send. Before any send that adds risk, refresh status with `--equity` and write each `open_positions` entry with `risk_usd` or with size, entry and stop. A new order or modify also needs `stop_px` unless `reduce_only` is true. Cancels, leverage changes and reduce-only closes skip the equity and open-risk gates so the desk can still de-risk. Every send still needs Kevin's typed `APPROVED [strategy] [coin]` line plus the ticket id, written to an approval record outside the repo, and a Risk Officer PASS.

## 5. Mainnet

No mainnet key and no live trading until Kevin types `APPROVED [strategy] [coin]` for that mainnet ticket, the approval record's `network` is `mainnet`, and the env file says `HYPERLIQUID_NETWORK=mainnet`. Use a separate mainnet API wallet. Keep the testnet key file off the box when the env file is switched, or use a second file and point `HYPERGROK_ENV_FILE` at it.

The harness must ask before every `/exchange` call, SDK write and key-loading command. The copies are `.claude/settings.json`, `.grok/settings.json` and `.cursor/hooks.json`. Transfers, withdrawals, vault, staking, sub-account, `agentSendAsset`, `borrowLend`, agent approval and builder actions are denied.

## 6. Kill switch

Create either file and every send is refused:

```bash
sudo touch /etc/hypergrok/KILL
# or, as the desk user:
touch /var/lib/hypergrok/status/KILL
```

Remove the file only when Kevin says trading may resume. `scripts/exchange_send.py` also refuses when `status/desk-status.json` has `"kill_switch": true`.

## 7. Status file

The dashboard reads `/var/lib/hypergrok/status/desk-status.json`. The copy at `status/desk-status.json` in the repo is the empty research template. Fields: `mode`, `network`, `open_positions`, `pnl`, `equity_usd`, `last_approval`, `kill_switch`. The send wrapper updates network, the last approval and the kill-switch flag. The desk writes positions, equity and PnL after it reconciles. A risk-adding send refuses when `equity_usd` is missing. Each `open_positions` entry needs `risk_usd`, or `sz`/`size`, `entry_px`/`entry` and `stop_px`/`stop`.

```bash
sudo -u hypergrok python3 "$HOME/hypergrok-trading-desk/scripts/desk_status.py" \
  --desk-root /var/lib/hypergrok --daily-pnl 0 --equity 180 --positions '[]' --show
```

## 8. What not to do

- Do not pass a trust flag to a plugin installer for code that has not been reviewed at the pinned SHA.
- Do not clone `main` or a moving tag.
- Do not put a seed phrase, a main-wallet key, or Kevin's other exchange secrets on this user.
- Do not leave a standing mandate or a standing approval in `desk.md`.
- Do not send while the kill switch exists.
