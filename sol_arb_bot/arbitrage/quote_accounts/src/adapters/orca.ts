import { createSolanaRpc, mainnet, devnet, address, generateKeyPairSigner } from "@solana/kit";
import { setWhirlpoolsConfig, swapInstructions } from "@orca-so/whirlpools";
import { DexAdapter, QuoteRequest } from "../types.js";
import { env } from "../config.js";
import { responseBase } from "../utils.js";
import { rpcSlot, stringifyBigInts, metasFromInstructions } from "../solana.js";

export class OrcaAdapter implements DexAdapter {
  async quote(req: QuoteRequest) {
    const rpc = createSolanaRpc(
      env.NETWORK === "devnet" ? devnet(env.RPC_URL) : mainnet(env.RPC_URL)
    );

    // Ephemeral public identity used only while constructing instructions to obtain
    // the SDK quote and account metas. No signing or transaction submission occurs.
    const ephemeralSigner = await generateKeyPairSigner();

    await setWhirlpoolsConfig(
      env.ORCA_DEPLOYMENT === "devnet" ? "solanaDevnet" : "solanaMainnet"
    );

    const { instructions, quote }: any = await swapInstructions(
      rpc,
      {
        inputAmount: BigInt(req.quoted_amount_in),
        mint: address(req.mint_in)
      },
      address(req.pool_address),
      req.slippage_bps,
      ephemeralSigner
    );

    const amountOut = quote.tokenEstOut?.toString?.() ??
      quote.token_est_out?.toString?.();
    const minAmountOut = quote.tokenMinOut?.toString?.() ??
      quote.token_min_out?.toString?.();

    if (!amountOut || !minAmountOut) {
      throw new Error("Orca SDK quote did not expose tokenEstOut/tokenMinOut; check installed SDK API version");
    }

    const accountMetas = metasFromInstructions(instructions);
    const slot = await rpcSlot();

    return responseBase(
      req,
      amountOut,
      minAmountOut,
      {
        pool_state: req.pool_address,
        tick_arrays: accountMetas
          .filter((x: any) => /tick/i.test(x.role))
          .map((x: any) => x.address),
        accounts_from_swap_instructions: accountMetas.map((x: any) => x.address)
      },
      accountMetas,
      {
        source: "@orca-so/whirlpools",
        slot,
        quote: stringifyBigInts(quote),
        instruction_count: instructions.length,
        note: "Instruction account metas are extracted from the SDK-built instructions. No transaction was signed or sent."
      },
      quote.fee?.toString?.() ?? null
    );
  }
}
