# Solana DEX Quote Service

HTTP quote service for:

- Meteora DLMM
- Orca Whirlpools
- Raydium CLMM
- Raydium AMM v4
- Raydium CPMM

## Install

```bash
npm install
cp .env.example .env
```

Set `RPC_URL` to a reliable Solana mainnet RPC endpoint and set a random `DJANGO_API_KEY`.
Set `RPC_URL` to the primary endpoint and set a random `DJANGO_API_KEY`. Optional `RPC_FALLBACK_URLS` accepts comma-separated HTTP endpoints, attempted in order after the primary. For Helius primary with Alchemy fallback:

```env
RPC_URL=https://mainnet.helius-rpc.com/?api-key=YOUR_HELIUS_API_KEY
RPC_FALLBACK_URLS=https://solana-mainnet.g.alchemy.com/v2/YOUR_ALCHEMY_API_KEY
```

Network errors, HTTP 401/403/408/425/429, HTTP 5xx responses, and provider request timeouts trigger failover. Each HTTP attempt is limited by `RPC_REQUEST_TIMEOUT_MS` (default 10000). Check provider API keys and endpoint URLs if all configured RPCs fail. Keep provider API keys in `.env`, not source control. `WS_URL` is a separate, single WebSocket endpoint.

```bash
npm run build
npm run dev
```

## API

`POST /api/v1/quote`

Header:
`x-api-key: <DJANGO_API_KEY>`

Body:

```json
{
  "dex": "raydium_clmm",
  "pool_address": "POOL_ADDRESS",
  "quoted_amount_in": "1000000",
  "mint_in": "INPUT_MINT",
  "mint_out": "OUTPUT_MINT",
  "slippage_bps": 50
}
```

Amounts are raw integer token units, represented as decimal strings.

`POST /api/v1/meteora/active-bin-price`

Header:
`x-api-key: <DJANGO_API_KEY>`

Body:

```json
{
  "pool_info": {
    "pool_address": "METEORA_DLMM_POOL_ADDRESS"
  }
}
```

Returns the active bin ID, its token-decimal-adjusted price, the raw price per lamport, and the observed RPC slot. Run the Python example with a Meteora DLMM pool address: `python examples/get_meteora_active_bin_price.py <METEORA_DLMM_POOL_ADDRESS>`.

## Important operational notes

1. Quotes are point-in-time estimates. The returned slot is a freshness indicator, not a guarantee that the pool will remain unchanged.
2. The service does not sign or submit transactions.
3. `pool_accounts` are the pool-side account addresses discovered from the SDK and on-chain pool state. A transaction builder must still add user token accounts, token program IDs, memo/compute-budget instructions, transfer-hook accounts, and any other accounts required by the exact DEX instruction version.
4. For Orca, the service constructs SDK swap instructions with an ephemeral, never-funded signer solely to obtain the SDK quote and instruction account metas. It never signs or submits them.
5. SDK APIs evolve. Keep the lockfile and run `npm run build` after installation. Some SDK versions may require small import/type adjustments.
6. Validate every adapter against a known pool and compare the quote with a second independent source before using it for live arbitrage.
7. Do not use public RPC for high-frequency production scanning.
8. Each run of the Python client starts an independent poller process. It refreshes the on-chain quote every second by default and emits the most recently cached quote, including `pool_accounts`, every 10 ms. Repeated outputs are cached and do not represent fresh on-chain data; check `quote_refreshed_at` and `slot`. Change the intervals with `DEX_SERVICE_REFRESH_INTERVAL_SECONDS` and `DEX_SERVICE_OUTPUT_INTERVAL_MS`. The launcher prints a PID and stop command for each poller. A 10 ms RPC refresh is not supported or advisable because RPC providers will rate-limit or reject the requests.

## Response

Amounts are strings to preserve u64/u128 precision. The response includes the SDK quote, minimum output, account metas extracted from the built instruction when available, pool account addresses, and the observed RPC slot.
