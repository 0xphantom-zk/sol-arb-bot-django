import dotenv from "dotenv";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";

const repoRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../../..",
);
dotenv.config({ path: path.join(repoRoot, ".env") });

const schema = z.object({
  NODE_ENV: z
    .enum(["development", "production", "test"])
    .default("development"),
  PORT: z.coerce.number().int().min(1).max(65535).default(3001),
  RPC_URL: z.string().url(),
  RPC_REQUEST_TIMEOUT_MS: z.coerce
    .number()
    .int()
    .min(1)
    .max(120000)
    .default(10000),
  RPC_FALLBACK_URLS: z
    .string()
    .default("")
    .transform((value) =>
      value
        .split(",")
        .map((url) => url.trim())
        .filter(Boolean),
    )
    .pipe(z.array(z.string().url())),
  WS_URL: z.string().optional().default(""),
  RPC_COMMITMENT: z
    .enum(["processed", "confirmed", "finalized"])
    .default("confirmed"),
  DJANGO_API_KEY: z.string().min(32),
  CORS_ORIGINS: z.string().default(""),
  QUOTE_TIMEOUT_MS: z.coerce.number().int().min(0).max(120000).default(20000),
  NETWORK: z.enum(["mainnet-beta", "devnet"]).default("mainnet-beta"),
  ORCA_DEPLOYMENT: z.enum(["mainnet", "devnet"]).default("mainnet"),
  METEORA_BIN_ARRAY_COUNT: z.coerce.number().int().min(1).max(32).default(8),
});

const result = schema.safeParse(process.env);
if (!result.success) {
  console.error(result.error.flatten());
  throw new Error("Invalid environment configuration");
}
export const env = result.data;
export const rpcUrls = [env.RPC_URL, ...env.RPC_FALLBACK_URLS];
export const corsOrigins = env.CORS_ORIGINS.split(",")
  .map((x) => x.trim())
  .filter(Boolean);
