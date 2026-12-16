#!/usr/bin/env python3
"""Read and update the desk status file a dashboard can poll. Stdlib only.

The file is status data, not an approval and not a key. The send wrapper
refreshes kill-switch state, network and the last authorized ticket. Open
positions and PnL are written by the desk after it reconciles the exchange.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone


SCHEMA_VERSION = 1
MODES = ("research", "testnet", "mainnet")
NETWORKS = ("testnet", "mainnet")


def empty_status():
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "research",
        "network": "testnet",
        "open_positions": [],
        "pnl": {"daily_usd": None, "unrealized_usd": None},
        "equity_usd": None,
        "last_approval": None,
        "kill_switch": False,
        "updated_at": None,
    }


def status_path(desk_root):
    return os.path.join(desk_root, "status", "desk-status.json")


def kill_files(desk_root, extra=None):
    """Files whose presence stops every exchange write."""
    candidates = []
    if extra:
        candidates.append(extra)
    env_file = os.environ.get("HYPERGROK_KILL_FILE")
    if env_file:
        candidates.append(env_file)
    candidates.append("/etc/hypergrok/KILL")
    candidates.append(os.path.join(desk_root, "status", "KILL"))
    return [path for path in candidates if path and os.path.isfile(path)]


def kill_switch_engaged(desk_root, extra=None):
    """True when a kill-switch file exists or the status file says so."""
    if kill_files(desk_root, extra):
        return True
    try:
        return bool(read_status(desk_root).get("kill_switch"))
    except (OSError, ValueError, json.JSONDecodeError):
        return True


def read_status(desk_root):
    path = status_path(desk_root)
    if not os.path.isfile(path):
        return empty_status()
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("desk status must be a JSON object")
    base = empty_status()
    base.update(data)
    if not isinstance(base.get("pnl"), dict):
        base["pnl"] = {"daily_usd": None, "unrealized_usd": None}
    if not isinstance(base.get("open_positions"), list):
        base["open_positions"] = []
    return base


def write_status(desk_root, patch):
    current = read_status(desk_root)
    for key, value in patch.items():
        if key == "pnl" and isinstance(value, dict):
            current["pnl"].update(value)
        else:
            current[key] = value
    current["schema_version"] = SCHEMA_VERSION
    current["kill_switch"] = bool(kill_files(desk_root))
    current["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = status_path(desk_root)
    os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(current, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)
    return current


def main(argv=None):
    parser = argparse.ArgumentParser(description="Update the machine-readable desk status file")
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--network", choices=NETWORKS)
    parser.add_argument("--daily-pnl", type=float)
    parser.add_argument("--unrealized-pnl", type=float)
    parser.add_argument("--equity", type=float)
    parser.add_argument("--positions", help="JSON list of open positions")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args(argv)
    if args.show and not any(
        value is not None for value in (args.mode, args.network, args.daily_pnl, args.unrealized_pnl, args.equity, args.positions)
    ):
        print(json.dumps(read_status(args.desk_root), indent=2, sort_keys=True))
        return 0
    patch = {}
    if args.mode:
        patch["mode"] = args.mode
    if args.network:
        patch["network"] = args.network
    pnl = {}
    if args.daily_pnl is not None:
        pnl["daily_usd"] = args.daily_pnl
    if args.unrealized_pnl is not None:
        pnl["unrealized_usd"] = args.unrealized_pnl
    if pnl:
        patch["pnl"] = pnl
    if args.equity is not None:
        patch["equity_usd"] = args.equity
    if args.positions is not None:
        positions = json.loads(args.positions)
        if not isinstance(positions, list):
            parser.error("positions must be a JSON list")
        patch["open_positions"] = positions
    document = write_status(args.desk_root, patch) if patch else read_status(args.desk_root)
    print(json.dumps(document, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
