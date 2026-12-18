import { createRequire } from "node:module";
import BN from "bn.js";
import { Connection, PublicKey } from "@solana/web3.js";
import { connection, rpcSlot, stringifyBigInts } from "../solana.js";
import { env } from "../config.js";
import { DexAdapter, QuoteRequest } from "../types.js";
import { amountBN, minOut, responseBase } from "../utils.js";
import { meteoraPoolAccounts } from "./account-mappers.js";
import {
  assertExecutableQuote,
  quoteWithBinArrayExpansion,
} from "./meteora-quote.js";

const require = createRequire(import.meta.url);
const METEORA_DLMM_PROGRAM_ID = new PublicKey(
  "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
);
const meteoraSdk = require("@meteora-ag/dlmm") as {
  create?: (connection: Connection, poolKey: PublicKey, options: { cluster: "mainnet-beta" | "devnet" }) => Promise<any>;
  deriveBinArrayBitmapExtension?: (lbPair: PublicKey, programId: PublicKey) => [PublicKey, number];
  deriveEventAuthority?: (programId: PublicKey) => [PublicKey, number];
  getTokenProgramId?: (lbPair: any) => { tokenXProgram: PublicKey; tokenYProgram: PublicKey };
  default?: {
    create?: (connection: Connection, poolKey: PublicKey, options: { cluster: "mainnet-beta" | "devnet" }) => Promise<any>;
    deriveBinArrayBitmapExtension?: (lbPair: PublicKey, programId: PublicKey) => [PublicKey, number];
    deriveEventAuthority?: (programId: PublicKey) => [PublicKey, number];
    getTokenProgramId?: (lbPair: any) => { tokenXProgram: PublicKey; tokenYProgram: PublicKey };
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

    const requestedAmount = amountBN(req.quoted_amount_in);
    const { bins, quote, binArrayCount, partialFill } =
      await quoteWithBinArrayExpansion<any, any>(
        pool,
        swapForY,
        requestedAmount,
        new BN(req.slippage_bps),
        env.METEORA_BIN_ARRAY_COUNT,
      );
    assertExecutableQuote(quote, requestedAmount);

    const binArrayAddresses = (quote.binArraysPubkey ?? bins.map((b: any) => b.publicKey ?? b.pubkey))
      .map((v: any) => v?.toBase58?.() ?? String(v));

    const pair = pool.lbPair;
    const deriveBitmapExtension =
      meteoraSdk.deriveBinArrayBitmapExtension ??
      meteoraSdk.default?.deriveBinArrayBitmapExtension;
    const deriveEventAuthority =
      meteoraSdk.deriveEventAuthority ?? meteoraSdk.default?.deriveEventAuthority;
    const getTokenProgramId =
      meteoraSdk.getTokenProgramId ?? meteoraSdk.default?.getTokenProgramId;
    if (!deriveBitmapExtension || !deriveEventAuthority || !getTokenProgramId) {
      throw new Error("Installed Meteora SDK is missing required account derivation helpers");
    }

    const [bitmapExtensionPda] = deriveBitmapExtension(
      poolKey,
      METEORA_DLMM_PROGRAM_ID,
    );
    const bitmapExtensionExists = Boolean(
      await connection.getAccountInfo(bitmapExtensionPda, env.RPC_COMMITMENT),
    );
    const [eventAuthority] = deriveEventAuthority(METEORA_DLMM_PROGRAM_ID);
    const tokenPrograms = getTokenProgramId(pair);
    const accounts = meteoraPoolAccounts({
      poolAddress: poolKey.toBase58(),
      bitmapExtension: bitmapExtensionExists
        ? bitmapExtensionPda.toBase58()
        : METEORA_DLMM_PROGRAM_ID.toBase58(),
      bitmapExtensionWritable: bitmapExtensionExists,
      reserveX: pair.reserveX,
      reserveY: pair.reserveY,
      oracle: pair.oracle,
      binArrays: binArrayAddresses,
      mintX: x,
      mintY: y,
      tokenXProgram: tokenPrograms.tokenXProgram,
      tokenYProgram: tokenPrograms.tokenYProgram,
      eventAuthority,
      hostFeeIn: METEORA_DLMM_PROGRAM_ID,
    });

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
        requested_amount_in: req.quoted_amount_in,
        partial_fill: partialFill,
        consumed_in_amount: quote.consumedInAmount?.toString?.() ?? null,
        fee_amount: quote.fee?.toString?.() ?? null,
        protocol_fee: quote.protocolFee?.toString?.() ?? null,
        price_impact: quote.priceImpact?.toString?.() ?? null,
        end_price: quote.endPrice?.toString?.() ?? null,
        bin_array_count: binArrayCount,
        bin_arrays: binArrayAddresses,
        quote: stringifyBigInts(quote)
      },
      quote.fee?.toString?.() ?? null,
    );
  }
}
