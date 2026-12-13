import BN from "bn.js";
import { PublicKey } from "@solana/web3.js";
import { QuoteRequest, QuoteResponse } from "./types.js";

export function amountBN(value: string): BN {
  if (!/^[0-9]+$/.test(value)) throw new Error("quoted_amount_in must be an unsigned integer string");
  const bn = new BN(value, 10);
  if (bn.isZero()) throw new Error("quoted_amount_in must be greater than zero");
  return bn;
}

export function validateMints(poolMintA: string, poolMintB: string, request: QuoteRequest) {
  const a = new PublicKey(poolMintA).toBase58();
  const b = new PublicKey(poolMintB).toBase58();
  const input = new PublicKey(request.mint_in).toBase58();
  const output = new PublicKey(request.mint_out).toBase58();

  if (input === output) throw new Error("mint_in and mint_out must be different");
  if (!((input === a && output === b) || (input === b && output === a))) {
    throw new Error("Requested mint direction does not match this pool");
  }
  return { aToB: input === a, baseIn: input === a };
}

export function minOut(out: BN | bigint | string, bps: number): string {
  const n = BigInt(out.toString());
  return (n * BigInt(10000 - bps) / 10000n).toString();
}

export function responseBase(
  request: QuoteRequest,
  amountOut: string,
  minimumOut: string,
  poolAccounts: Record<string, unknown>,
  instructionAccounts: any[],
  metadata: Record<string, unknown>,
  fee: string | null = null,
  amountIn: string = request.quoted_amount_in
): QuoteResponse {
  return {
    success: true,
    dex: request.dex,
    pool_address: request.pool_address,
    mint_in: request.mint_in,
    mint_out: request.mint_out,
    quoted_amount_in: amountIn,
    quoted_amount_out: amountOut,
    min_amount_out: minimumOut,
    fee_amount: fee,
    pool_accounts: poolAccounts,
    instruction_accounts: instructionAccounts,
    quote_metadata: metadata
  };
}
