# Standing mandate

This fork does not honour a standing mandate or a standing approval. That includes reduce-only protective stops.

Every live exchange write (an order, cancel, modify or leverage change) needs two things after the Risk Officer clears the ticket:

1. Kevin's own typed line `APPROVED [strategy] [coin]`.
2. The ticket id, for example `HG-20260816-01`.

`scripts/standing_mandate.py` still parses a block so a leftover `## Standing mandate` section is visible, and it always reports `in_force: false`. A block that used to be valid is a doctor failure until it is removed. The desk record should say `standing mandate: none` and `standing approvals: none`.

The exchange-write hook does not go silent for a mandate. `scripts/exchange_send.py` will not send because a mandate file exists. Unattended sends are refused.

Do not write, widen or renew a mandate. Do not ask Kevin to pre-authorise a class of orders.
