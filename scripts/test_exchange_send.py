#!/usr/bin/env python3
"""Boundary checks for the only exchange send path. No network and no real key."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import exchange_send  # noqa: E402


KEY = "0x" + "11" * 32
ACCOUNT = "0x" + "ab" * 20


def env_text(network="testnet"):
    return f"HYPERLIQUID_NETWORK={network}\nHYPERLIQUID_ACCOUNT_ADDRESS={ACCOUNT}\nHYPERLIQUID_PRIVATE_KEY={KEY}\n"


class SendBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.desk = self.root / "desk"
        (self.desk / "status").mkdir(parents=True)
        self.env = self.root / "api-wallet.env"
        self.env.write_text(env_text(), encoding="utf-8")
        os.chmod(self.env, 0o600)
        self.approval = self.root / "HG-20260816-01.json"
        self.write_approval()
        self.payload = self.root / "order.json"
        self.payload.write_text(json.dumps({
            "coin": "ETH", "is_buy": True, "sz": "0.005", "limit_px": "3000",
            "stop_px": "2900",
            "order_type": {"limit": {"tif": "Gtc"}}, "reduce_only": False,
        }), encoding="utf-8")
        self.caps = ROOT / "config" / "risk-caps.json"
        subprocess.check_call([
            sys.executable, str(ROOT / "scripts" / "desk_status.py"),
            "--desk-root", str(self.desk), "--mode", "testnet", "--network", "testnet",
            "--daily-pnl", "0", "--equity", "180",
        ], cwd=ROOT, stdout=subprocess.DEVNULL)

    def tearDown(self):
        self.tmp.cleanup()

    def write_approval(self, **overrides):
        record = {
            "line": "APPROVED worked-example ETH",
            "ticket": "HG-20260816-01",
            "strategy": "worked-example",
            "coin": "ETH",
            "network": "testnet",
            "risk_pass": True,
        }
        record.update(overrides)
        self.approval.write_text(json.dumps(record), encoding="utf-8")

    def args(self, **overrides):
        values = {
            "action": "order",
            "ticket": "HG-20260816-01",
            "strategy": "worked-example",
            "coin": "ETH",
            "network": "testnet",
            "leverage": 3,
            "payload": str(self.payload),
            "approval": str(self.approval),
            "env_file": str(self.env),
            "desk_root": str(self.desk),
            "caps": str(self.caps),
            "dry_run": True,
        }
        values.update(overrides)
        return exchange_send.argparse.Namespace(**values)

    def run_cli(self, extra):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "exchange_send.py"), *extra],
            cwd=ROOT, capture_output=True, text=True,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONUTF8": "1"},
        )
        return result

    def test_dry_run_allows_a_matching_testnet_order_without_printing_the_key(self):
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        decision = exchange_send.authorize(self.args(), payload)
        self.assertTrue(decision["ok"])
        self.assertEqual(decision["line"], "APPROVED worked-example ETH")
        self.assertNotIn(KEY, json.dumps(exchange_send.public_view(decision)))
        result = self.run_cli([
            "--action", "order", "--ticket", "HG-20260816-01", "--strategy", "worked-example",
            "--coin", "ETH", "--network", "testnet", "--leverage", "3",
            "--payload", str(self.payload), "--approval", str(self.approval),
            "--env-file", str(self.env), "--desk-root", str(self.desk), "--dry-run",
        ])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(KEY, result.stdout)
        self.assertIn("worked-example", result.stdout)
        status = json.loads((self.desk / "status" / "desk-status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["last_approval"]["ticket"], "HG-20260816-01")
        self.assertEqual(status["network"], "testnet")
        self.assertFalse(status["kill_switch"])

    def test_refuses_actions_outside_the_allowlist(self):
        for action in ("withdraw", "transfer", "agentSendAsset", "borrowLend", "approveAgent"):
            with self.subTest(action=action):
                with self.assertRaises(exchange_send.PolicyError) as caught:
                    exchange_send.authorize(self.args(action=action), {})
                self.assertEqual(caught.exception.code, "allowlist")

    def test_shipped_caps_are_incubation_safe(self):
        caps = exchange_send.load_caps(str(self.caps))
        self.assertEqual(caps["max_notional_usd"], exchange_send.Decimal("20"))
        self.assertEqual(caps["max_leverage"], 3)
        self.assertEqual(caps["max_daily_loss_usd"], exchange_send.Decimal("20"))
        self.assertEqual(caps["max_risk_per_trade_pct"], exchange_send.Decimal("1"))
        self.assertEqual(caps["max_total_open_risk_pct"], exchange_send.Decimal("3"))

    def test_refuses_notional_and_leverage_above_the_caps(self):
        payload = {"coin": "ETH", "is_buy": True, "sz": "0.1", "limit_px": "3000", "stop_px": "2900"}
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "notional")
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(leverage=4), json.loads(self.payload.read_text(encoding="utf-8")))
        self.assertEqual(caught.exception.code, "leverage")

    def test_load_caps_requires_the_percent_fields(self):
        broken = self.root / "caps.json"
        broken.write_text(json.dumps({
            "max_notional_usd": 20, "max_leverage": 3, "max_daily_loss_usd": 20,
        }), encoding="utf-8")
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.load_caps(str(broken))
        self.assertEqual(caught.exception.code, "invalid_arguments")

    def test_refuses_mainnet_without_a_matching_approval_record(self):
        self.env.write_text(env_text("mainnet"), encoding="utf-8")
        os.chmod(self.env, 0o600)
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(network="mainnet"), payload)
        self.assertEqual(caught.exception.code, "approval")
        self.write_approval(network="mainnet", line="APPROVED worked-example BTC", coin="BTC", strategy="worked-example")
        with self.assertRaises(exchange_send.PolicyError):
            exchange_send.authorize(self.args(network="mainnet"), payload)
        self.write_approval(network="mainnet")
        decision = exchange_send.authorize(self.args(network="mainnet"), payload)
        self.assertEqual(decision["network"], "mainnet")

    def test_kill_switch_file_refuses_every_send(self):
        kill = self.desk / "status" / "KILL"
        kill.write_text("stop\n", encoding="utf-8")
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "kill_switch")

    def test_daily_loss_cap_and_missing_pnl_refuse(self):
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        status = self.desk / "status" / "desk-status.json"
        document = json.loads(status.read_text(encoding="utf-8"))
        document["pnl"]["daily_usd"] = -20
        status.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "daily_loss")
        document["pnl"]["daily_usd"] = None
        status.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "daily_loss")
        document["pnl"]["daily_usd"] = 0
        document["equity_usd"] = None
        status.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "risk")

    def test_key_file_fallback_and_world_readable_env_are_refused(self):
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.load_env_file(str(Path.home() / ".hyperliquid" / "api-wallet.key"))
        self.assertEqual(caught.exception.code, "key_path")
        os.chmod(self.env, 0o644)
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.load_env_file(str(self.env))
        self.assertIn("world-accessible", caught.exception.message)
        os.chmod(self.env, stat.S_IRUSR | stat.S_IWUSR)

    def test_ambient_private_key_is_not_the_source(self):
        os.environ["HYPERLIQUID_PRIVATE_KEY"] = "0x" + "22" * 32
        try:
            loaded = exchange_send.load_env_file(str(self.env))
        finally:
            os.environ.pop("HYPERLIQUID_PRIVATE_KEY", None)
        self.assertEqual(loaded["key"], KEY)

    def test_builder_fee_and_unknown_grouping_are_refused(self):
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        payload["builder"] = {"b": ACCOUNT, "f": 10}
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "allowlist")

    def test_default_network_constant_is_testnet(self):
        self.assertEqual(exchange_send.official_base("testnet"), "https://api.hyperliquid-testnet.xyz")
        self.assertEqual(exchange_send.official_base("mainnet"), "https://api.hyperliquid.xyz")

    def test_refuses_stop_risk_above_the_percent_caps(self):
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        payload["stop_px"] = "2000"
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "risk")
        payload["stop_px"] = "2900"
        decision = exchange_send.authorize(self.args(), payload)
        self.assertTrue(decision["ok"])

    def test_refuses_open_risk_above_the_total_cap(self):
        status = self.desk / "status" / "desk-status.json"
        document = json.loads(status.read_text(encoding="utf-8"))
        document["open_positions"] = [{"risk_usd": "6"}]
        status.write_text(json.dumps(document), encoding="utf-8")
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "open_risk")

    def _write_status(self, **fields):
        status = self.desk / "status" / "desk-status.json"
        document = json.loads(status.read_text(encoding="utf-8"))
        document.update(fields)
        status.write_text(json.dumps(document), encoding="utf-8")

    def test_cancel_is_allowed_when_equity_is_missing_or_open_risk_is_over_the_cap(self):
        payload = {"coin": "ETH", "oid": 1}
        self._write_status(equity_usd=None)
        decision = exchange_send.authorize(self.args(action="cancel", leverage=None), payload)
        self.assertTrue(decision["ok"])
        self._write_status(equity_usd=180, open_positions=[{"risk_usd": "6"}])
        decision = exchange_send.authorize(self.args(action="cancel", leverage=None), payload)
        self.assertTrue(decision["ok"])

    def test_leverage_is_allowed_when_equity_is_missing_or_open_risk_is_over_the_cap(self):
        payload = {"coin": "ETH", "leverage": 3, "is_cross": True}
        self._write_status(equity_usd=None)
        decision = exchange_send.authorize(self.args(action="leverage"), payload)
        self.assertTrue(decision["ok"])
        self._write_status(equity_usd=180, open_positions=[{"risk_usd": "6"}])
        decision = exchange_send.authorize(self.args(action="leverage"), payload)
        self.assertTrue(decision["ok"])

    def test_reduce_only_order_is_not_gated_by_open_risk(self):
        self._write_status(open_positions=[{"risk_usd": "6"}])
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        payload["reduce_only"] = True
        payload["is_buy"] = False
        decision = exchange_send.authorize(self.args(), payload)
        self.assertTrue(decision["ok"])
        payload.pop("stop_px")
        decision = exchange_send.authorize(self.args(), payload)
        self.assertTrue(decision["ok"])

    def test_order_without_stop_is_refused_unless_reduce_only(self):
        payload = json.loads(self.payload.read_text(encoding="utf-8"))
        payload.pop("stop_px")
        with self.assertRaises(exchange_send.PolicyError) as caught:
            exchange_send.authorize(self.args(), payload)
        self.assertEqual(caught.exception.code, "risk")
        cancel = exchange_send.authorize(self.args(action="cancel", leverage=None), {"coin": "ETH", "oid": 1})
        self.assertTrue(cancel["ok"])


if __name__ == "__main__":
    unittest.main()
