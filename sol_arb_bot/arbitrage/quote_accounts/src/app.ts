import express from "express";
import cors from "cors";
import { timingSafeEqual } from "node:crypto";
import { z } from "zod";
import { PublicKey } from "@solana/web3.js";
import { adapters } from "./adapters/index.js";
import { get_meteora_active_bin_price } from "./adapters/meteora.js";
import { env, corsOrigins } from "./config.js";
import { connection, rpcSlot } from "./solana.js";
import { QuoteRequest } from "./types.js";
import { formatErrorMessage } from "./utils.js";

const requestSchema = z
  .object({
    dex: z.enum([
      "meteora",
      "orca",
      "raydium_clmm",
      "raydium_amm_v4",
      "raydium_cpmm",
    ]),
    pool_address: z.string(),
    quoted_amount_in: z.string().regex(/^[0-9]+$/),
    mint_in: z.string(),
    mint_out: z.string(),
    slippage_bps: z.number().int().min(0).max(10000).default(50),
  })
  .superRefine((v, ctx) => {
    for (const field of ["pool_address", "mint_in", "mint_out"] as const) {
      try {
        new PublicKey(v[field]);
      } catch {
        ctx.addIssue({
          code: "custom",
          path: [field],
          message: "Invalid Solana public key",
        });
      }
    }
    if (v.mint_in === v.mint_out) {
      ctx.addIssue({
        code: "custom",
        path: ["mint_out"],
        message: "Input and output mints must differ",
      });
    }
    try {
      if (BigInt(v.quoted_amount_in) <= 0n) {
        ctx.addIssue({
          code: "custom",
          path: ["quoted_amount_in"],
          message: "Amount must be positive",
        });
      }
    } catch {
      ctx.addIssue({
        code: "custom",
        path: ["quoted_amount_in"],
        message: "Invalid integer amount",
      });
    }
  });

function auth(
  req: express.Request,
  res: express.Response,
  next: express.NextFunction,
) {
  const supplied = req.header("x-api-key") ?? "";
  const a = Buffer.from(supplied);
  const b = Buffer.from(env.DJANGO_API_KEY);
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    res.status(401).json({ success: false, error: "Unauthorized" });
    return;
  }
  next();
}

export const app = express();
app.disable("x-powered-by");
app.use(cors({ origin: corsOrigins.length ? corsOrigins : false }));
app.use(express.json({ limit: "64kb" }));

app.get("/health", (_req, res) => {
  res.json({
    success: true,
    service: "solana-dex-service",
    status: "running",
    timestamp: new Date().toISOString(),
  });
});

app.get("/health/rpc", async (_req, res) => {
  try {
    const [slot, version] = await Promise.all([
      rpcSlot(),
      connection.getVersion(),
    ]);
    res.json({ success: true, rpc: "connected", slot, version });
  } catch (e: any) {
    res
      .status(503)
      .json({
        success: false,
        rpc: "unavailable",
        error: e?.message ?? "RPC error",
      });
  }
});

app.post("/api/v1/quote", auth, async (req, res) => {
  const parsed = requestSchema.safeParse(req.body);
  if (!parsed.success) {
    res
      .status(400)
      .json({
        success: false,
        error: "Invalid request",
        details: parsed.error.flatten(),
      });
    return;
  }

  const request = parsed.data as QuoteRequest;
  const adapter = adapters.get(request.dex);
  if (!adapter) {
    res
      .status(503)
      .json({ success: false, error: `Adapter unavailable: ${request.dex}` });
    return;
  }

  let timer: NodeJS.Timeout | undefined;
  try {
    const quote = adapter.quote(request);
    const result =
      env.QUOTE_TIMEOUT_MS === 0
        ? await quote
        : await Promise.race([
            quote,
            new Promise<never>((_, reject) => {
              timer = setTimeout(
                () => reject(new Error("Quote timeout")),
                env.QUOTE_TIMEOUT_MS,
              );
            }),
          ]);
    res.json(result);
  } catch (error: unknown) {
    const message = formatErrorMessage(error);
    console.error(
      `Quote failed for ${request.dex} pool ${request.pool_address}: ${message}`,
    );
    const status = /timeout|timed\s+out/i.test(message) ? 504 : 422;
    res
      .status(status)
      .json({ success: false, dex: request.dex, error: message });
  } finally {
    if (timer) clearTimeout(timer);
  }
});

app.post("/api/v1/meteora/active-bin-price", auth, async (req, res) => {
  const parsed = z
    .object({
      pool_info: z.object({
        pool_address: z.string(),
      }),
    })
    .safeParse(req.body);
  if (!parsed.success) {
    res
      .status(400)
      .json({
        success: false,
        error: "Invalid request",
        details: parsed.error.flatten(),
      });
    return;
  }

  const poolAddress = parsed.data.pool_info.pool_address;
  if (typeof poolAddress !== "string") {
    res
      .status(400)
      .json({
        success: false,
        error: "Invalid request",
        details: "pool_address is required",
      });
    return;
  }

  try {
    new PublicKey(poolAddress);
  } catch {
    res
      .status(400)
      .json({ success: false, error: "Invalid Solana public key" });
    return;
  }

  try {
    res.json(await get_meteora_active_bin_price({ pool_address: poolAddress }));
  } catch (e: any) {
    res
      .status(422)
      .json({
        success: false,
        dex: "meteora",
        error: e?.message ?? "Unknown price error",
      });
  }
});

app.use((_req, res) =>
  res.status(404).json({ success: false, error: "Not found" }),
);
