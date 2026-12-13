import { createRequire } from "node:module";
import BN from "bn.js";
import { Connection, PublicKey } from "@solana/web3.js";
import { connection, rpcSlot, stringifyBigInts } from "../solana.js";
import { env } from "../config.js";
import { DexAdapter, QuoteRequest } from "../types.js";
import { amountBN, minOut, responseBase } from "../utils.js";

const require = createRequire(import.meta.url);
const meteoraSdk = require("@meteora-ag/dlmm") as {
  create?: (connection: Connection, poolKey: PublicKey, options: { cluster: "mainnet-beta" | "devnet" }) => Promise<any>;
  default?: {
    create?: (connection: Connection, poolKey: PublicKey, options: { cluster: "mainnet-beta" | "devnet" }) => Promise<any>;
  };
};

export interface MeteoraPoolInfo {
  pool_address: string;
}

export async function get_meteora_active_bin_price(pool_info: MeteoraPoolInfo) {
  const poolKey = new PublicKey(pool_info.pool_address);
  const createPool = meteoraSdk.create ?? meteoraSdk.default?.create;
  if (!createPool) throw new Error("Installed Meteora SDK does not expose DLMM.create");
  const pool: any = await createPool(connection, poolKey, {
    cluster: env.NETWORK
  });

  await pool.refetchStates?.();
  const activeBin = await pool.getActiveBin();
  const activeBinPrice = pool.fromPricePerLamport(Number(activeBin.price));

  return {
    success: true as const,
    dex: "meteora" as const,
    pool_address: poolKey.toBase58(),
    active_bin_id: activeBin.binId,
    active_bin_price: activeBinPrice,
    active_bin_price_per_lamport: activeBin.price,
    slot: await rpcSlot()
  };
}

export class MeteoraAdapter implements DexAdapter {
  async quote(req: QuoteRequest) {
    const poolKey = new PublicKey(req.pool_address);
    const createPool = meteoraSdk.create ?? meteoraSdk.default?.create;
    if (!createPool) throw new Error("Installed Meteora SDK does not expose DLMM.create");
    const pool: any = await createPool(connection, poolKey, {
      cluster: env.NETWORK
    });

    await pool.refetchStates?.();

    const mintX = pool.tokenX?.publicKey?.toBase58?.() ??
      pool.tokenX?.mint?.address?.toBase58?.() ??
      pool.lbPair?.tokenXMint?.toBase58?.();
    const mintY = pool.tokenY?.publicKey?.toBase58?.() ??
      pool.tokenY?.mint?.address?.toBase58?.() ??
      pool.lbPair?.tokenYMint?.toBase58?.();

    if (!mintX || !mintY) throw new Error("Could not read Meteora pool token mints");

    const input = new PublicKey(req.mint_in).toBase58();
    const output = new PublicKey(req.mint_out).toBase58();
    const x = new PublicKey(mintX).toBase58();
    const y = new PublicKey(mintY).toBase58();

    const swapForY = input === x && output === y;
    if (!swapForY && !(input === y && output === x)) {
      throw new Error("Requested mints do not match Meteora DLMM pool");
    }

    const bins = await pool.getBinArrayForSwap(
      swapForY,
      env.METEORA_BIN_ARRAY_COUNT
    );

    const quote = pool.swapQuote(
      amountBN(req.quoted_amount_in),
      swapForY,
      new BN(req.slippage_bps),
      bins,
      false
    );

    const binArrayAddresses = (quote.binArraysPubkey ?? bins.map((b: any) => b.publicKey ?? b.pubkey))
      .map((v: any) => v?.toBase58?.() ?? String(v));

    const pair = pool.lbPair ?? {};
    const accounts = {
      pool_state: req.pool_address,
      reserve_x: pair.reserveX?.toBase58?.() ?? null,
      reserve_y: pair.reserveY?.toBase58?.() ?? null,
      oracle: pair.oracle?.toBase58?.() ?? null,
      bin_arrays: binArrayAddresses,
      token_x_mint: x,
      token_y_mint: y
    };

    const slot = await rpcSlot();
    return responseBase(
      req,
      quote.outAmount.toString(),
      quote.minOutAmount.toString(),
      accounts,
      [],
      {
        source: "meteora-dlmm-sdk",
        slot,
        consumed_in_amount: quote.consumedInAmount?.toString?.() ?? null,
        fee_amount: quote.fee?.toString?.() ?? null,
        protocol_fee: quote.protocolFee?.toString?.() ?? null,
        price_impact: quote.priceImpact?.toString?.() ?? null,
        end_price: quote.endPrice?.toString?.() ?? null,
        bin_arrays: binArrayAddresses,
        quote: stringifyBigInts(quote)
      },
      quote.fee?.toString?.() ?? null
    );
  }
}
