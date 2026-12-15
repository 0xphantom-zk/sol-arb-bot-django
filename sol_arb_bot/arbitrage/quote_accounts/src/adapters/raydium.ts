import {
  Raydium,
  TxVersion,
  getPdaExBitmapAccount,
  TickArrayBitmapExtensionLayout,
  swapInternal,
  CurveCalculator,
  FeeOn,
} from "@raydium-io/raydium-sdk-v2";
import BN from "bn.js";
import { PublicKey } from "@solana/web3.js";
import { TOKEN_2022_PROGRAM_ID } from "@solana/spl-token";
import {
  connection,
  rpcSlot,
  stringifyBigInts,
  metasFromInstructions,
} from "../solana.js";
import { env } from "../config.js";
import { DexAdapter, QuoteRequest } from "../types.js";
import { amountBN, minOut, responseBase } from "../utils.js";
import {
  raydiumAmmV4PoolAccounts,
  raydiumClmmPoolAccounts,
  raydiumCpmmPoolAccounts,
} from "./account-mappers.js";

let raydiumPromise: Promise<any> | undefined;
const MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr";

async function getRaydium() {
  if (!raydiumPromise) {
    raydiumPromise = Raydium.load({
      connection,
      owner: PublicKey.default,
      disableLoadToken: true,
      blockhashCommitment: env.RPC_COMMITMENT,
    } as any);
  }
  return raydiumPromise;
}

function publicKeysDeep(
  value: any,
  path = "",
  out: Record<string, string> = {},
  seen = new Set<any>(),
) {
  if (!value || typeof value !== "object" || seen.has(value)) return out;
  seen.add(value);
  if (typeof value.toBase58 === "function") {
    out[path || "account"] = value.toBase58();
    return out;
  }
  if (Array.isArray(value)) {
    value.forEach((v, i) => publicKeysDeep(v, `${path}[${i}]`, out, seen));
    return out;
  }
  for (const [k, v] of Object.entries(value)) {
    if (v && typeof v === "object")
      publicKeysDeep(v, path ? `${path}.${k}` : k, out, seen);
  }
  return out;
}

export class RaydiumAmmV4Adapter implements DexAdapter {
  async quote(req: QuoteRequest) {
    const raydium = await getRaydium();
    const poolId = req.pool_address;
    const data = await raydium.liquidity.getPoolInfoFromRpc({ poolId });
    const poolInfo = data.poolInfo;
    const poolKeys = data.poolKeys;
    const rpcData = data.poolRpcData;

    if (
      poolInfo.mintA.address !== req.mint_in &&
      poolInfo.mintB.address !== req.mint_in
    ) {
      throw new Error("Input mint is not in Raydium AMM v4 pool");
    }
    const baseIn = req.mint_in === poolInfo.mintA.address;
    const mintOut = baseIn ? poolInfo.mintB.address : poolInfo.mintA.address;
    if (mintOut !== req.mint_out)
      throw new Error("Output mint does not match Raydium AMM v4 pool");

    const out = raydium.liquidity.computeAmountOut({
      poolInfo: {
        ...poolInfo,
        baseReserve: rpcData.baseReserve,
        quoteReserve: rpcData.quoteReserve,
        status: rpcData.status.toNumber(),
        version: 4,
      },
      amountIn: amountBN(req.quoted_amount_in),
      mintIn: req.mint_in,
      mintOut: req.mint_out,
      slippage: req.slippage_bps / 10000,
    });

    const poolAccounts = {
      pool_state: poolId,
      ...raydiumAmmV4PoolAccounts(poolKeys),
      pool_keys: publicKeysDeep(poolKeys),
      pool_info_accounts: publicKeysDeep(poolInfo),
      reserve_accounts: publicKeysDeep(rpcData),
    };

    return responseBase(
      req,
      out.amountOut.toString(),
      out.minAmountOut.toString(),
      poolAccounts,
      [],
      {
        source: "raydium-sdk-v2-amm-v4",
        slot: await rpcSlot(),
        fee_amount: out.fee?.toString?.() ?? null,
        price_impact: out.priceImpact?.toString?.() ?? null,
        quote: stringifyBigInts(out),
      },
      out.fee?.toString?.() ?? null,
    );
  }
}

export class RaydiumCpmmAdapter implements DexAdapter {
  async quote(req: QuoteRequest) {
    const raydium = await getRaydium();
    const data = await raydium.cpmm.getPoolInfoFromRpc(req.pool_address);
    const poolInfo = data.poolInfo;
    const poolKeys = data.poolKeys;
    const rpcData = data.rpcData;

    if (
      req.mint_in !== poolInfo.mintA.address &&
      req.mint_in !== poolInfo.mintB.address
    ) {
      throw new Error("Input mint is not in Raydium CPMM pool");
    }
    const baseIn = req.mint_in === poolInfo.mintA.address;
    const expectedOutMint = baseIn
      ? poolInfo.mintB.address
      : poolInfo.mintA.address;
    if (expectedOutMint !== req.mint_out)
      throw new Error("Output mint does not match Raydium CPMM pool");

    const inputAmount = amountBN(req.quoted_amount_in);
    const swapResult = CurveCalculator.swapBaseInput(
      inputAmount,
      baseIn ? rpcData.baseReserve : rpcData.quoteReserve,
      baseIn ? rpcData.quoteReserve : rpcData.baseReserve,
      rpcData.configInfo.tradeFeeRate,
      rpcData.configInfo.creatorFeeRate,
      rpcData.configInfo.protocolFeeRate,
      rpcData.configInfo.fundFeeRate,
      rpcData.feeOn === FeeOn.BothToken || rpcData.feeOn === FeeOn.OnlyTokenB,
    );

    const out = swapResult.outputAmount;
    const minimum = minOut(out, req.slippage_bps);

    return responseBase(
      req,
      out.toString(),
      minimum,
      {
        pool_state: req.pool_address,
        ...raydiumCpmmPoolAccounts(poolKeys, poolInfo, baseIn),
        pool_keys: publicKeysDeep(poolKeys),
        pool_info_accounts: publicKeysDeep(poolInfo),
        rpc_accounts: publicKeysDeep(rpcData),
      },
      [],
      {
        source: "raydium-sdk-v2-cpmm",
        slot: await rpcSlot(),
        fee_amount: swapResult.tradeFee?.toString?.() ?? null,
        quote: stringifyBigInts(swapResult),
      },
      swapResult.tradeFee?.toString?.() ?? null,
    );
  }
}

export class RaydiumClmmAdapter implements DexAdapter {
  async quote(req: QuoteRequest) {
    const raydium = await getRaydium();
    const zeroForOne = req.mint_in === req.mint_out ? false : undefined;
    const preliminary = await raydium.clmm.getSwapPoolInfo(
      req.pool_address,
      true,
    );

    const poolInfo = preliminary.poolInfo;

    const mintA = new PublicKey(poolInfo.mintA.address).toBase58();
    const mintB = new PublicKey(poolInfo.mintB.address).toBase58();

    const requestedMintIn = new PublicKey(req.mint_in.trim()).toBase58();
    const requestedMintOut = new PublicKey(req.mint_out.trim()).toBase58();

    console.log("========== RAYDIUM CLMM MINT CHECK ==========");
    console.log("Pool:", req.pool_address);
    console.log("Pool mint A:", JSON.stringify(mintA));
    console.log("Pool mint B:", JSON.stringify(mintB));
    console.log("Requested mint in:", JSON.stringify(requestedMintIn));
    console.log("Requested mint out:", JSON.stringify(requestedMintOut));
    console.log("A == In:", mintA === requestedMintIn);
    console.log("B == Out:", mintB === requestedMintOut);
    console.log("B == In:", mintB === requestedMintIn);
    console.log("A == Out:", mintA === requestedMintOut);
    console.log("=============================================");

    const direction =
      requestedMintIn === mintA && requestedMintOut === mintB
        ? true
        : requestedMintIn === mintB && requestedMintOut === mintA
          ? false
          : null;

    if (direction === null) {
      throw new Error(
        [
          "Raydium CLMM mint mismatch.",
          `Pool: ${req.pool_address}`,
          `Pool mint A: ${mintA}`,
          `Pool mint B: ${mintB}`,
          `Requested input: ${requestedMintIn}`,
          `Requested output: ${requestedMintOut}`,
        ].join("\n"),
      );
    }

    const {
      poolInfo: pInfo,
      rpcData,
      configInfo,
      tickArrays,
    } = await raydium.clmm.getSwapPoolInfo(req.pool_address, direction);

    const poolIdPub = new PublicKey(pInfo.id);
    const programId = new PublicKey(pInfo.programId);
    const bitmapPda = getPdaExBitmapAccount(programId, poolIdPub).publicKey;
    const bitmapAccount = await connection.getAccountInfo(bitmapPda);

    let bitmapDecoded: any = undefined;
    if (bitmapAccount) {
      bitmapDecoded = TickArrayBitmapExtensionLayout.decode(bitmapAccount.data);
    }

    const simulation = swapInternal({
      programId,
      poolId: poolIdPub,
      poolInfo: rpcData,
      tickArrays,
      configInfo,
      tickarrayBitmapExtension: bitmapDecoded,
      amountSpecified: amountBN(req.quoted_amount_in),
      sqrtPriceLimitX64: new BN(0),
      zeroForOne: direction,
      isBaseInput: true,
      blockTimestamp: Math.floor(Date.now() / 1000),
      includeExtraTickArrays: true,
    });

    const out = simulation.amountCalculated;
    const tickArrayAddresses = (simulation.accounts ?? []).map(
      (x: any) =>
        x.pubkey?.toBase58?.() ?? x.address?.toBase58?.() ?? String(x),
    );

    return responseBase(
      req,
      out.toString(),
      minOut(out, req.slippage_bps),
      {
        pool_state: req.pool_address,
        ...raydiumClmmPoolAccounts(
          pInfo,
          rpcData,
          direction,
          tickArrayAddresses,
          bitmapAccount ? bitmapPda.toBase58() : null,
          TOKEN_2022_PROGRAM_ID.toBase58(),
          MEMO_PROGRAM_ID,
        ),
        pool_info_accounts: publicKeysDeep(pInfo),
        rpc_pool_accounts: publicKeysDeep(rpcData),
      },
      [],
      {
        source: "raydium-sdk-v2-clmm-swapInternal",
        slot: await rpcSlot(),
        direction: direction ? "A_TO_B" : "B_TO_A",
        tick_arrays: tickArrayAddresses,
        quote: stringifyBigInts(simulation),
      },
    );
  }
}
