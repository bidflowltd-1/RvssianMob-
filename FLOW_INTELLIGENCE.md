# Aurum Flow Intelligence

Independent research for the desktop workspace. Start and stop it on the local host from Research > Flow Intelligence. It has no access to MT5, strategy control, account credentials, order submission, or risk controls. It starts disabled on each host session. 

Bitcoin uses Coinbase Exchange public REST level-2 book and trades responses, polled no faster than every five seconds. The order book metric compares available bid and ask volume near the midprice (within ten basis points, bounded to fifty levels per side). The trade metric compares aggressive buy and sell size in the previous thirty seconds using the documented maker-side convention. Incomplete pages, missing trades, invalid or stale quotes cannot qualify. This is a single-venue sample and cannot identify institutions or represent the whole BTC market. The initial alignment threshold is experimental, not fitted. 

The local SQLite scorecard records non-overlapping 90-second forward quote outcomes after the sampled spread and before other costs. Missing or stale future quotes do not manufacture outcomes. The scorecard retains thirty days of evidence. It is not MT5 account history and does not automatically train or modify a trading model.

Gold is explicitly unavailable until a verified source is connected. No simulated Gold depth, money flow or institutional activity is shown. A licensed real-time COMEX feed or verified depth provider would be a separate integration. 

Coinbase specifications: https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-book and https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades.

Standard verification: compared the current merged PR 51 to PR 46, the baseline before Superficial Mode. Eighteen thousand deterministic synthetic quote evaluations across Gold and Bitcoin (bull, bear, chop, reversal, gaps and widening spread) matched, including 11,742 qualifying candidates, original feature checks, and original observation and model records. Thirty-two mock execution cases for both directions, both symbols, standard and runner exits, one- and three-position groups, and fixed and automatic sizing yielded sixty-four identical broker requests. This confirms parity in tested scenarios, not live broker availability or profitability.
