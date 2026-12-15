import {
  createSolanaRpc,
  mainnet,
  devnet,
  address,
  generateKeyPairSigner,
} from "@solana/kit";
import { setWhirlpoolsConfig, swapInstructions } from "@orca-so/whirlpools";
import { DexAdapter, QuoteRequest } from "../types.js";
import { env } from "../config.js";
import { responseBase } from "../utils.js";
import { rpcSlot, stringifyBigInts, metasFromInstructions } from "../solana.js";
import { orcaSwapV2PoolAccounts } from "./account-mappers.js";

const ORCA_SWAP_V2_DISCRIMINATOR = Buffer.from("2b04ed0b1ac91e62", "hex");

export class OrcaAdapter implements DexAdapter {
  async quote(req: QuoteRequest) {
    const rpc = createSolanaRpc(
      env.NETWORK === "devnet" ? devnet(env.RPC_URL) : mainnet(env.RPC_URL),
    );

    // Ephemeral public identity used only while constructing instructions to obtain
    // the SDK quote and account metas. No signing or transaction submission occurs.
    const ephemeralSigner = await generateKeyPairSigner();

    await setWhirlpoolsConfig(
      env.ORCA_DEPLOYMENT === "devnet" ? "solanaDevnet" : "solanaMainnet",
    );

    try {
      const { instructions, quote } = await swapInstructions(
        rpc,
        {
          inputAmount: BigInt(req.quoted_amount_in),
          mint: address(req.mint_in),
        },
        address(req.pool_address),
        req.slippage_bps ?? 50,
      );

      console.log("[ORCA SUCCESS]", {
        pool: req.pool_address,
        mintIn: req.mint_in,
        mintOut: req.mint_out,
        amountIn: String(req.quoted_amount_in),
        amountOut: String(quote.tokenEstOut),
      });

      // Continue your existing instruction processing.
    } catch (error: any) {
      console.error("========== ORCA QUOTE FAILED ==========");

      if (error instanceof Error) {
        console.error("Name:", error.name);
        console.error("Message:", error.message);
        console.error("Stack:", error.stack);
      } else {
        console.error("Raw error:", error);
        console.error("Error type:", typeof error);
        console.error(
          "JSON:",
          JSON.stringify(error, Object.getOwnPropertyNames(Object(error))),
        );
        console.error("String:", String(error));
      }

      console.error("Pool:", req.pool_address);
      console.error("Mint in:", req.mint_in);
      console.error("Mint out:", req.mint_out);
      console.error("Amount:", String(req.quoted_amount_in));

      console.error("======================================");

      throw error;
    }
    const swapInstruction = instructions.find((instruction: any) =>
      Buffer.from(instruction?.data ?? [])
        .subarray(0, ORCA_SWAP_V2_DISCRIMINATOR.length)
        .equals(ORCA_SWAP_V2_DISCRIMINATOR),
    );
    if (!swapInstruction) {
      throw new Error("Orca SDK did not return a swapV2 instruction");
    }

    const amountOut =
      quote.tokenEstOut?.toString?.() ?? quote.token_est_out?.toString?.();
    const minAmountOut =
      quote.tokenMinOut?.toString?.() ?? quote.token_min_out?.toString?.();

    if (!amountOut || !minAmountOut) {
      throw new Error(
        "Orca SDK quote did not expose tokenEstOut/tokenMinOut; check installed SDK API version",
      );
    }

    const accountMetas = metasFromInstructions(instructions);
    const slot = await rpcSlot();
    const poolAccounts = orcaSwapV2PoolAccounts(
      req.pool_address,
      swapInstruction,
      address(req.mint_in),
      address(req.mint_out),
    );

    return responseBase(
      req,
      amountOut,
      minAmountOut,
      {
        ...poolAccounts,
        accounts_from_swap_instructions: accountMetas.map(
          (x: any) => x.address,
        ),
      },
      accountMetas,
      {
        source: "@orca-so/whirlpools",
        slot,
        quote: stringifyBigInts(quote),
        instruction_count: instructions.length,
        note: "Instruction account metas are extracted from the SDK-built instructions. No transaction was signed or sent.",
      },
      quote.fee?.toString?.() ?? null,
    );
  }
}
