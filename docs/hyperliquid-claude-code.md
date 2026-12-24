# Hyperliquid trading desk for Claude Code

HyperGrok turns Claude Code into a Hyperliquid trading desk: seven roles as subagents and seventeen agent skills for research, risk, execution and review. It is open source (MIT), starts read-only on public market data, and sends an order only for a ticket Kevin approves with his typed `APPROVED [strategy] [coin]` line and the ticket id, with an API wallet you provide, which cannot withdraw. This fork has [no standing mandate](STANDING_MANDATE.md).

## Install

In Claude Code:

```
/plugin marketplace add ktnolesman78-inContact/hypergrok-trading-desk
/plugin install hypergrok@hypergrok
```

Then start with the desk's operating model:

```
/hypergrok:desk-operating-model
```

## What loads

+ **Seventeen skills**: the bootstrap, Hyperliquid setup, market data, account state, orders, positions, WebSocket feeds, advanced actions and a compact API reference, plus the desk skills for the operating model, the trade lifecycle, risk limits and sizing, execution, monitoring, post-trade review, incidents and the strategy lab.
+ **Seven roles as subagents** from `agents/`: Desk Lead, Market Analyst, Research Analyst, Strategist, Risk Manager, Execution Trader and Trade Reviewer. Only the Execution Trader writes to the exchange.
+ **The desk process** from `desk-operating-model`: load it before delegating work. The repository's `rules/` directory is declared for Cursor; Claude Code does not automatically load it as a plugin component.
+ **An exchange-write hook.** Claude Code asks for confirmation when a Bash command or a named script matches a Hyperliquid write. The hook does not follow imports or cover every possible route, and it cannot bind a send to a ticket. It supplements the ticket process and verified native approval coverage.
+ **No standing mandate.** This fork does not honour a [standing mandate](STANDING_MANDATE.md) or a standing approval, protective stops included. The hook never goes silent for a mandate, and `scripts/exchange_send.py` refuses unattended sends.

## First run, no keys

Ask the desk for a market brief, for example "Brief me on ETH". The reads use Hyperliquid's public `/info` endpoint, with no wallet or account. The same read works from a terminal:

```bash
git clone https://github.com/ktnolesman78-inContact/hypergrok-trading-desk.git
cd hypergrok-trading-desk && git checkout 97a2948beac6d2c567bc410e34fac6fe86593f1c && git rev-parse --verify HEAD
python3 scripts/opening_bell.py --coin ETH
```
This fork's read tools use Hyperliquid **testnet** unless told otherwise, and the report's second line names the network. Testnet prices, funding and depth are not the real market. Add `--mainnet` for a real-market read: `python3 scripts/opening_bell.py --coin ETH --mainnet`. It is still read-only and needs no key.

## When you want to trade

Add a testnet API wallet first and practise with play money; add a mainnet one when you decide to trade real money. The desk only ever asks for an API wallet key from your own secret store, never a seed phrase or main-wallet key; see [`hyperliquid-setup`](../skills/hyperliquid-setup/SKILL.md). Every trade goes idea, evidence, Risk Manager sign-off, Kevin's typed `APPROVED [strategy] [coin]` line plus the ticket id, one send, reconciliation, review. Runs nobody is watching (`claude -p` from a scheduler, or `/loop`) cannot send: every live write needs Kevin's typed approval line and the ticket id. See [Standing mandate](STANDING_MANDATE.md).

Perpetual futures can liquidate an account. HyperGrok is documentation and instructions, not financial advice.

## More

+ [README](../README.md) and [how the desk works](ARCHITECTURE.md)
+ Other tools: [Cursor](hyperliquid-cursor.md) · [Codex](hyperliquid-codex.md) · [Gemini CLI](hyperliquid-gemini-cli.md) · [Grok Build](hyperliquid-grok-build.md) · Grok Bot: [README Start](../README.md#start)
+ [FAQ](FAQ.md)
+ [Claude Code plugin reference](https://code.claude.com/docs/en/plugins-reference)
