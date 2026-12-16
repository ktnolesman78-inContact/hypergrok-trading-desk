"""Shared read-only command diagnostics and explicit network selection."""

import argparse
import json
import math
import os
import re
import socket
import urllib.error
from decimal import Decimal
from urllib.parse import urlsplit

MAINNET = "https://api.hyperliquid.xyz"
TESTNET = "https://api.hyperliquid-testnet.xyz"
SCHEMA_VERSION = 1


def emit_error(code, message):
    print(json.dumps({"schema_version": SCHEMA_VERSION, "mode": "read-only",
                      "error": {"code": code, "message": message}}, sort_keys=True))


class ReadOnlyParser(argparse.ArgumentParser):
    def __init__(self, *args, machine_readable=False, **kwargs):
        self.machine_readable = machine_readable
        super().__init__(*args, **kwargs)

    def error(self, message):
        if self.machine_readable:
            emit_error("invalid_arguments", message)
            self.exit(2)
        super().error(message)


def add_network_arguments(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--base-url", help="official Hyperliquid API origin only: api.hyperliquid.xyz or api.hyperliquid-testnet.xyz")
    group.add_argument("--testnet", action="store_true", help="use the Hyperliquid testnet public API (also the default)")
    group.add_argument("--mainnet", action="store_true", help="use the Hyperliquid mainnet public API")
    parser.add_argument("--timeout", type=float, default=15.0, help="finite positive request timeout in seconds")
    parser.add_argument("--schema", action="store_true", help="describe the JSON output and exit without network access")


def _origin_parts(base):
    url = urlsplit((base or "").strip().rstrip("/"))
    url.port  # Reject a port that is not an integer.
    return url


def _loopback_origin(url):
    """Test journeys may use http://127.0.0.1:<port> only when they opt in."""
    if os.environ.get("HYPERGROK_TEST_LOOPBACK") != "1":
        return None
    if (url.scheme == "http" and url.hostname == "127.0.0.1" and url.port
            and url.username is None and url.password is None
            and not url.path and not url.query and not url.fragment):
        return f"http://127.0.0.1:{url.port}", "loopback"
    return None


def require_origin(base):
    """Return (canonical URL, label) for an official host, or a journey loopback.

    Every other origin, including plain http to an official host and any custom
    host, is refused. The send wrapper does not call this for writes; it uses
    the two HTTPS constants only.
    """
    try:
        url = _origin_parts(base)
    except ValueError as exc:
        raise ValueError("base-url must be an official Hyperliquid API origin") from exc
    loopback = _loopback_origin(url)
    if loopback:
        return loopback
    official = (
        url.scheme == "https" and url.port in (None, 443) and bool(url.hostname)
        and url.username is None and url.password is None
        and not url.path and not url.query and not url.fragment
    )
    if official:
        for canonical, label in ((MAINNET, "mainnet"), (TESTNET, "testnet")):
            if url.hostname == urlsplit(canonical).hostname:
                return canonical, label
    raise ValueError("base-url must be https://api.hyperliquid.xyz or https://api.hyperliquid-testnet.xyz")


def network_settings(args, parser):
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("timeout must be finite and positive")
    if getattr(args, "base_url", None):
        try:
            return require_origin(args.base_url)
        except ValueError as exc:
            parser.error(str(exc))
    if getattr(args, "mainnet", False):
        return MAINNET, "mainnet"
    return TESTNET, "testnet"


def network_label(base_url):
    try:
        return require_origin(base_url)[1]
    except ValueError:
        return "refused"


def failure_text(exc):
    """One plain sentence for a failed public read, without urllib's wrapper text."""
    if isinstance(exc, urllib.error.HTTPError):
        hint = "; it does that for a coin or DEX it does not list" if exc.code == 500 else ""
        return f"the API answered HTTP {exc.code}{hint}"
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "the request timed out; check the connection or raise --timeout"
    if isinstance(exc, urllib.error.URLError):
        detail = reason.strerror if isinstance(reason, OSError) and reason.strerror else reason
        return f"cannot reach the API: {detail}"
    return str(exc)


def price(value: Decimal) -> str:
    """Two decimals from 1 up; four significant figures, never an exponent, below."""
    if value == 0:
        return "0.00"
    if abs(value) >= 1:
        return f"{value:,.2f}"
    rounded = value.quantize(Decimal(1).scaleb(value.adjusted() - 3)).normalize()
    return f"{rounded:.2f}" if rounded.as_tuple().exponent > -2 else f"{rounded:f}"


def market_selection(parser, coin, dex):
    """Validate a perp coin and optional HIP-3 DEX; a prefixed coin selects its DEX."""
    coin = coin.strip()
    if not coin or not re.fullmatch(r"[A-Za-z0-9@_-]+(?::[A-Za-z0-9@_-]+)?", coin):
        parser.error("coin contains unsupported characters")
    prefix = coin.split(":", 1)[0] if ":" in coin else None
    selected = dex or prefix
    if selected and not re.fullmatch(r"[a-z][a-z0-9_-]*", selected):
        parser.error("dex must be a lowercase DEX name")
    if dex and prefix and dex != prefix:
        parser.error("coin prefix and dex must match")
    return coin, selected


def describe(command, success):
    return {
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "mode": "read-only",
        "network_access": "POST /info only; none for --schema or offline fixtures",
        "exit_codes": {"0": "success (inspect completeness, WARN and SKIP fields)",
                       "1": "unavailable data or failed checks", "2": "invalid arguments"},
        "success": success,
        "error": {"schema_version": 1, "mode": "read-only",
                  "error": {"code": "invalid_arguments | source_unavailable", "message": "string"}},
    }
