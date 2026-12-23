#!/usr/bin/env python3
"""The only Hyperliquid exchange write this desk may run. Stdlib until a live send.

Every order, cancel, modify and leverage change goes through this process.
It allowlists those four actions, applies the caps in config/risk-caps.json,
requires an approval record that matches Kevin's typed line, refuses mainnet
without that record, and refuses every send while a kill-switch file exists.

The API wallet key is read only from the env file named by --env-file or
HYPERGROK_ENV_FILE (default /etc/hypergrok/api-wallet.env). The retired
~/.hyperliquid/api-wallet.key path is refused. The key is never printed.

Exit codes: 0 authorized (and sent, unless --dry-run); 1 policy refusal;
2 invalid arguments; 3 the policy passed but the exchange send did not.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import desk_status
from cli_contract import MAINNET, TESTNET

try:
    import eth_account
    from hyperliquid.exchange import Exchange
    from hyperliquid.utils import constants as hl_constants
except ImportError:  # optional; policy checks run without the SDK
    eth_account = None
    Exchange = None
    hl_constants = None

ACTIONS = ("order", "cancel", "modify", "leverage")
TICKET_RE = re.compile(r"^HG-\d{8}-\d{2,}$")
STRATEGY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,64}$")
COIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,32}$")
LINE_RE = re.compile(r"^APPROVED ([A-Za-z0-9][A-Za-z0-9_-]{0,64}) ([A-Za-z0-9][A-Za-z0-9:_-]{0,32})$")
FORBIDDEN_KEY_NAME = "api-wallet.key"
DEFAULT_ENV_FILE = "/etc/hypergrok/api-wallet.env"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET_ENV_NAMES = (
    "HYPERLIQUID_PRIVATE_KEY",
    "HL_MAINNET_AGENT_KEY",
    "HL_TESTNET_API_KEY",
    "BLOFIN_API_KEY",
    "BLOFIN_API_SECRET",
    "BLOFIN_API_PASSPHRASE",
)


class PolicyError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def emit(payload, code):
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    return code


def _decimal(value, label):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise PolicyError("invalid_arguments", f"{label} is not a number") from exc
    if not number.is_finite():
        raise PolicyError("invalid_arguments", f"{label} must be finite")
    return number


def load_caps(path):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise PolicyError("invalid_arguments", "risk caps must be a JSON object")
    notional = _decimal(data.get("max_notional_usd"), "max_notional_usd")
    leverage = _decimal(data.get("max_leverage"), "max_leverage")
    daily = _decimal(data.get("max_daily_loss_usd"), "max_daily_loss_usd")
    per_trade = _decimal(data.get("max_risk_per_trade_pct"), "max_risk_per_trade_pct")
    open_risk = _decimal(data.get("max_total_open_risk_pct"), "max_total_open_risk_pct")
    if notional <= 0 or leverage <= 0 or daily <= 0 or per_trade <= 0 or open_risk <= 0:
        raise PolicyError("invalid_arguments", "risk caps must be positive")
    if leverage != leverage.to_integral_value():
        raise PolicyError("invalid_arguments", "max_leverage must be a whole number")
    if per_trade > 100 or open_risk > 100:
        raise PolicyError("invalid_arguments", "risk percent caps must be at most 100")
    if per_trade > open_risk:
        raise PolicyError("invalid_arguments", "max_risk_per_trade_pct cannot exceed max_total_open_risk_pct")
    return {
        "max_notional_usd": notional,
        "max_leverage": int(leverage),
        "max_daily_loss_usd": daily,
        "max_risk_per_trade_pct": per_trade,
        "max_total_open_risk_pct": open_risk,
    }


def _inside(path, root):
    real_path = os.path.realpath(path)
    real_root = os.path.realpath(root)
    return os.path.commonpath([real_root, real_path]) == real_root


def _reject_forbidden_key_path(path):
    real = os.path.realpath(os.path.expanduser(path))
    home_key = os.path.realpath(os.path.expanduser("~/.hyperliquid/api-wallet.key"))
    if os.path.basename(real) == FORBIDDEN_KEY_NAME or real == home_key:
        raise PolicyError("key_path", "the ~/.hyperliquid/api-wallet.key fallback is disabled")
    if _inside(real, REPO_ROOT):
        raise PolicyError("key_path", "the API wallet env file must live outside this repository")


def load_env_file(path):
    """Read the desk env file. Never falls back to the process environment or a key file."""
    if not path:
        raise PolicyError("key_path", "set --env-file or HYPERGROK_ENV_FILE")
    _reject_forbidden_key_path(path)
    if os.path.islink(path):
        raise PolicyError("key_path", "the env file must not be a symlink")
    try:
        info = os.stat(path)
    except OSError as exc:
        raise PolicyError("key_path", "the env file is not readable") from exc
    if not stat.S_ISREG(info.st_mode):
        raise PolicyError("key_path", "the env file must be a regular file")
    if stat.S_IMODE(info.st_mode) & 0o007:
        raise PolicyError("key_path", "the env file must not be world-accessible (use mode 0640 or 0600)")
    if info.st_uid not in (0, os.getuid()):
        raise PolicyError("key_path", "the env file must be owned by root or the desk user")
    values = {}
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    secret = values.get("HYPERLIQUID_PRIVATE_KEY", "")
    if not secret or secret.startswith("REPLACE_") or "your" in secret.lower():
        raise PolicyError("key_missing", "HYPERLIQUID_PRIVATE_KEY is missing from the env file")
    network = values.get("HYPERLIQUID_NETWORK", "testnet")
    if network not in ("testnet", "mainnet"):
        raise PolicyError("network", "HYPERLIQUID_NETWORK in the env file must be testnet or mainnet")
    account = values.get("HYPERLIQUID_ACCOUNT_ADDRESS", "")
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", account or ""):
        raise PolicyError("account", "HYPERLIQUID_ACCOUNT_ADDRESS in the env file must be a 0x address")
    return {"key": secret, "network": network, "account": account}


def load_approval(path, ticket, strategy, coin, network):
    if not path or not os.path.isfile(path):
        raise PolicyError("approval", "an approval record that matches the APPROVED line is required")
    if _inside(path, REPO_ROOT):
        raise PolicyError("approval", "the approval record must live outside this repository")
    with open(path, encoding="utf-8") as handle:
        record = json.load(handle)
    if not isinstance(record, dict):
        raise PolicyError("approval", "the approval record must be a JSON object")
    line = record.get("line")
    match = LINE_RE.fullmatch(line) if isinstance(line, str) else None
    if match is None:
        raise PolicyError("approval", "the approval record line must be exactly APPROVED [strategy] [coin]")
    if match.group(1) != strategy or match.group(2) != coin:
        raise PolicyError("approval", "the APPROVED line does not match this strategy and coin")
    if record.get("ticket") != ticket or record.get("strategy") != strategy or record.get("coin") != coin:
        raise PolicyError("approval", "the approval record does not match this ticket, strategy and coin")
    if record.get("risk_pass") is not True:
        raise PolicyError("approval", "the approval record needs risk_pass true after Risk Officer clearance")
    if record.get("network") != network:
        raise PolicyError("approval", "the approval record is for a different network")
    return record


def notional_of(action, payload):
    if action == "cancel":
        return Decimal("0")
    if action == "leverage":
        return Decimal("0")
    size = _decimal(payload.get("sz"), "sz")
    price = payload.get("limit_px", payload.get("mark_px"))
    if price is None:
        raise PolicyError("notional", "order and modify payloads need limit_px or mark_px so notional can be checked")
    mark = _decimal(price, "price")
    if size <= 0 or mark <= 0:
        raise PolicyError("notional", "size and price must be positive")
    return abs(size * mark)


def check_payload(action, payload, coin, leverage):
    if not isinstance(payload, dict):
        raise PolicyError("invalid_arguments", "payload must be a JSON object")
    for banned in ("builder", "vaultAddress", "vault_address"):
        if payload.get(banned) not in (None, False):
            raise PolicyError("allowlist", f"{banned} is not an allowlisted order field")
    grouping = payload.get("grouping")
    if isinstance(grouping, dict) or grouping not in (None, "na", "normalTpsl"):
        raise PolicyError("allowlist", "priority-fee and unknown order groupings are refused")
    payload_coin = payload.get("coin", coin)
    if payload_coin != coin:
        raise PolicyError("coin", "payload coin does not match the approved coin")
    if action == "leverage":
        chosen = _decimal(payload.get("leverage", leverage), "leverage")
        if chosen != chosen.to_integral_value() or chosen < 1:
            raise PolicyError("leverage", "leverage must be a whole number of at least 1")
        if payload.get("is_cross") is False and payload.get("isCross") is False:
            pass
        return chosen
    if action in ("order", "modify") and leverage is not None:
        chosen = _decimal(leverage, "leverage")
        if chosen != chosen.to_integral_value() or chosen < 1:
            raise PolicyError("leverage", "leverage must be a whole number of at least 1")
        return chosen
    return None


def _position_risk_usd(position):
    if not isinstance(position, dict):
        raise PolicyError("open_risk", "each open position must be a JSON object")
    if position.get("risk_usd") is not None:
        risk = _decimal(position.get("risk_usd"), "open position risk_usd")
        if risk < 0:
            raise PolicyError("open_risk", "open position risk_usd must not be negative")
        return risk
    size = position.get("sz", position.get("size"))
    entry = position.get("entry_px", position.get("entry"))
    stop = position.get("stop_px", position.get("stop"))
    if size is None or entry is None or stop is None:
        raise PolicyError("open_risk", "open positions need risk_usd or size, entry and stop so open risk can be checked")
    size_n = _decimal(size, "open position size")
    entry_n = _decimal(entry, "open position entry")
    stop_n = _decimal(stop, "open position stop")
    if size_n <= 0 or entry_n <= 0 or stop_n <= 0:
        raise PolicyError("open_risk", "open position size, entry and stop must be positive")
    return abs(size_n * (entry_n - stop_n))


def _reduce_only(payload):
    return payload.get("reduce_only") is True or payload.get("reduceOnly") is True


def require_entry_stop(action, payload):
    """New risk needs a stop. Cancels, leverage, and reduce-only closes do not."""
    if action not in ("order", "modify") or _reduce_only(payload):
        return
    if payload.get("stop_px", payload.get("stop")) is None:
        raise PolicyError("risk", "order and modify need stop_px unless reduce_only is true")


def check_pct_risk(action, payload, status, caps):
    """Refuse a risk-adding send whose stop risk exceeds the percent caps.

    Cancels, leverage changes and reduce-only orders skip this check so a desk
    that is over its open-risk cap, or missing equity, can still de-risk.
    """
    if action in ("cancel", "leverage") or (action in ("order", "modify") and _reduce_only(payload)):
        return
    equity_raw = status.get("equity_usd")
    if equity_raw is None:
        raise PolicyError("risk", "desk status has no equity_usd; record it before a send")
    equity = _decimal(equity_raw, "equity_usd")
    if equity <= 0:
        raise PolicyError("risk", "equity_usd must be positive before a send")
    open_risk = Decimal("0")
    for position in status.get("open_positions") or []:
        open_risk += _position_risk_usd(position)
    stop = payload.get("stop_px", payload.get("stop"))
    price = payload.get("limit_px", payload.get("mark_px"))
    size = _decimal(payload.get("sz"), "sz")
    trade_risk = abs(size * (_decimal(price, "price") - _decimal(stop, "stop")))
    if trade_risk > equity * caps["max_risk_per_trade_pct"] / Decimal("100"):
        raise PolicyError("risk", "this ticket exceeds the per-trade risk cap")
    if open_risk + trade_risk > equity * caps["max_total_open_risk_pct"] / Decimal("100"):
        raise PolicyError("open_risk", "open risk plus this ticket exceeds the total open risk cap")


def check_daily_loss(desk_root, cap):
    try:
        status = desk_status.read_status(desk_root)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise PolicyError("daily_loss", "desk status could not be read") from exc
    daily = status.get("pnl", {}).get("daily_usd")
    if daily is None:
        raise PolicyError("daily_loss", "desk status has no daily pnl; record it before a send")
    loss = _decimal(daily, "daily pnl")
    if loss <= -cap:
        raise PolicyError("daily_loss", "daily loss has reached the configured cap")
    return status


def authorize(args, payload):
    """Return a public decision. Raises PolicyError. The key stays out of the decision."""
    if args.action not in ACTIONS:
        raise PolicyError("allowlist", "only order, cancel, modify and leverage actions can be sent")
    if not TICKET_RE.fullmatch(args.ticket or ""):
        raise PolicyError("ticket", "ticket must look like HG-YYYYMMDD-NN")
    if not STRATEGY_RE.fullmatch(args.strategy or "") or not COIN_RE.fullmatch(args.coin or ""):
        raise PolicyError("approval", "strategy and coin must match the APPROVED line tokens")
    network = args.network or "testnet"
    if network not in ("testnet", "mainnet"):
        raise PolicyError("network", "network must be testnet or mainnet")
    if desk_status.kill_switch_engaged(args.desk_root):
        raise PolicyError("kill_switch", "a kill switch is engaged; every send is refused")
    caps = load_caps(args.caps)
    chosen_leverage = check_payload(args.action, payload, args.coin, args.leverage)
    if chosen_leverage is not None and chosen_leverage > caps["max_leverage"]:
        raise PolicyError("leverage", f"leverage {chosen_leverage} exceeds the cap of {caps['max_leverage']}")
    if args.action in ("order", "leverage") and chosen_leverage is None:
        raise PolicyError("leverage", "order and leverage actions must name a leverage at or under the cap")
    notion = notional_of(args.action, payload)
    if notion > caps["max_notional_usd"]:
        raise PolicyError("notional", f"notional {notion} exceeds the cap of {caps['max_notional_usd']}")
    status = check_daily_loss(args.desk_root, caps["max_daily_loss_usd"])
    require_entry_stop(args.action, payload)
    check_pct_risk(args.action, payload, status, caps)
    env_path = args.env_file or os.environ.get("HYPERGROK_ENV_FILE") or DEFAULT_ENV_FILE
    # Ambient secrets are ignored. A shared process environment must not supply the key.
    for name in SECRET_ENV_NAMES:
        os.environ.pop(name, None)
    loaded = load_env_file(env_path)
    if loaded["network"] != network:
        raise PolicyError("network", "the env file network does not match this send")
    if network == "mainnet" and loaded["network"] != "mainnet":
        raise PolicyError("network", "mainnet sends require HYPERLIQUID_NETWORK=mainnet in the env file")
    approval = load_approval(args.approval, args.ticket, args.strategy, args.coin, network)
    line = f"APPROVED {args.strategy} {args.coin}"
    desk_status.write_status(args.desk_root, {
        "mode": network,
        "network": network,
        "last_approval": {
            "line": line,
            "ticket": args.ticket,
            "strategy": args.strategy,
            "coin": args.coin,
            "network": network,
            "action": args.action,
        },
    })
    return {
        "ok": True,
        "action": args.action,
        "ticket": args.ticket,
        "strategy": args.strategy,
        "coin": args.coin,
        "network": network,
        "account": loaded["account"],
        "notional_usd": str(notion),
        "leverage": int(chosen_leverage) if chosen_leverage is not None else None,
        "line": line,
        "daily_pnl_usd": status.get("pnl", {}).get("daily_usd"),
        "dry_run": bool(args.dry_run),
        "dispatched": False,
        "_key": loaded["key"],
        "_payload": payload,
        "_approval_ticket": approval["ticket"],
    }


def official_base(network):
    if network == "mainnet":
        return MAINNET
    if network == "testnet":
        return TESTNET
    raise PolicyError("network", "network must be testnet or mainnet")


def perform_send(decision):
    """Sign and post one allowlisted action. The key is not copied into the result."""
    if Exchange is None or eth_account is None or hl_constants is None:
        raise PolicyError("sdk_missing", "hyperliquid-python-sdk is not installed from requirements/hyperliquid-sdk.txt")
    base = official_base(decision["network"])
    host = urlsplit(base).hostname
    if host not in ("api.hyperliquid.xyz", "api.hyperliquid-testnet.xyz"):
        raise PolicyError("network", "the send host is not an official Hyperliquid API")
    sdk_base = hl_constants.MAINNET_API_URL if decision["network"] == "mainnet" else hl_constants.TESTNET_API_URL
    if urlsplit(sdk_base).hostname != host:
        raise PolicyError("network", "the SDK host does not match the official API host")
    account = eth_account.Account.from_key(decision.pop("_key"))
    payload = decision.pop("_payload")
    exchange = Exchange(account, sdk_base, account_address=decision["account"])
    action = decision["action"]
    if action == "order":
        result = exchange.order(
            decision["coin"], bool(payload["is_buy"]), float(payload["sz"]), float(payload.get("limit_px") or payload.get("mark_px")),
            payload.get("order_type") or {"limit": {"tif": "Gtc"}},
            reduce_only=bool(payload.get("reduce_only", False)),
        )
    elif action == "cancel":
        result = exchange.cancel(decision["coin"], int(payload["oid"]))
    elif action == "modify":
        result = exchange.modify_order(
            int(payload["oid"]), decision["coin"], bool(payload["is_buy"]), float(payload["sz"]),
            float(payload.get("limit_px") or payload.get("mark_px")),
            payload.get("order_type") or {"limit": {"tif": "Gtc"}},
            reduce_only=bool(payload.get("reduce_only", False)),
        )
    elif action == "leverage":
        is_cross = payload.get("is_cross", payload.get("isCross", True))
        result = exchange.update_leverage(int(payload.get("leverage", decision["leverage"])), decision["coin"], is_cross=bool(is_cross))
    else:
        raise PolicyError("allowlist", "only order, cancel, modify and leverage actions can be sent")
    decision["dispatched"] = True
    decision["response"] = result
    return decision


def public_view(decision):
    return {key: value for key, value in decision.items() if not key.startswith("_")}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Send one allowlisted Hyperliquid action, or refuse it")
    parser.add_argument("--action", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--strategy", required=True)
    parser.add_argument("--coin", required=True)
    parser.add_argument("--network", choices=("testnet", "mainnet"), default="testnet")
    parser.add_argument("--leverage", type=int)
    parser.add_argument("--payload", help="JSON file of the action fields")
    parser.add_argument("--approval", help="JSON approval record outside this repository")
    parser.add_argument("--env-file", help="root-owned env file for the desk user; never api-wallet.key")
    parser.add_argument("--desk-root", default=os.environ.get("HYPERGROK_DESK_ROOT", "/var/lib/hypergrok"))
    parser.add_argument("--caps", default=os.path.join(REPO_ROOT, "config", "risk-caps.json"))
    parser.add_argument("--dry-run", action="store_true", help="apply every check and do not sign or post")
    args = parser.parse_args(argv)
    payload = {}
    if args.payload:
        try:
            with open(args.payload, encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            return emit({"ok": False, "code": "invalid_arguments", "error": "payload could not be read"}, 2)
    try:
        decision = authorize(args, payload)
        if args.dry_run:
            decision.pop("_key", None)
            decision.pop("_payload", None)
            return emit(public_view(decision), 0)
        decision = perform_send(decision)
        return emit(public_view(decision), 0)
    except PolicyError as exc:
        try:
            if args.desk_root and os.path.isdir(args.desk_root):
                desk_status.write_status(args.desk_root, {"network": args.network, "mode": "research" if exc.code == "kill_switch" else args.network})
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        return emit({"ok": False, "code": exc.code, "error": exc.message, "action": args.action, "network": args.network}, 1 if exc.code != "invalid_arguments" else 2)
    except Exception as exc:  # the exchange library's errors must not include the key
        return emit({"ok": False, "code": "send_failed", "error": type(exc).__name__}, 3)


if __name__ == "__main__":
    sys.exit(main())
