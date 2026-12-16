import { Connection, PublicKey } from "@solana/web3.js";
import { AccountRole, createSolanaRpcFromTransport } from "@solana/kit";
import { env, rpcUrls } from "./config.js";
import { createRpcFallbackFetch } from "./rpc-fallback.js";

const rpcFetch = createRpcFallbackFetch(
  rpcUrls,
  globalThis.fetch,
  env.RPC_REQUEST_TIMEOUT_MS,
);

export const connection = new Connection(env.RPC_URL, {
  commitment: env.RPC_COMMITMENT,
  fetch: rpcFetch,
  ...(env.WS_URL ? { wsEndpoint: env.WS_URL } : {}),
});

export const orcaRpc = createSolanaRpcFromTransport(
  async ({ payload, signal }) => {
    const response = await rpcFetch(rpcUrls[0], {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    });
    return response.json();
  },
);

export function pubkey(value: string): PublicKey {
  try {
    return new PublicKey(value);
  } catch {
    throw new Error(`Invalid Solana public key: ${value}`);
  }
}

export async function rpcSlot(): Promise<number> {
  return connection.getSlot(env.RPC_COMMITMENT);
}

export async function accountSnapshot(addresses: string[]) {
  const unique = [...new Set(addresses.filter(Boolean))];
  const keys = unique.map(pubkey);
  const infos = await connection.getMultipleAccountsInfo(
    keys,
    env.RPC_COMMITMENT,
  );
  return infos.map((info, i) => ({
    address: unique[i],
    exists: Boolean(info),
    owner: info?.owner.toBase58() ?? null,
    lamports: info ? info.lamports.toString() : null,
    data_length: info?.data.length ?? null,
  }));
}

export function publicKeyString(value: any): string | undefined {
  if (!value) return undefined;
  if (typeof value === "string") return value;
  if (typeof value.toBase58 === "function") return value.toBase58();
  if (typeof value.address === "string") return value.address;
  if (typeof value.toString === "function") {
    const s = value.toString();
    if (s && s !== "[object Object]") return s;
  }
  return undefined;
}

export function stringifyBigInts(value: any): any {
  if (typeof value === "bigint") return value.toString();
  if (value === null || value === undefined) return value;
  if (Array.isArray(value)) return value.map(stringifyBigInts);
  if (typeof value === "object") {
    if (typeof value.toBase58 === "function") return value.toBase58();
    if (
      typeof value.toString === "function" &&
      (value.constructor?.name === "BN" ||
        value.constructor?.name === "Decimal")
    ) {
      return value.toString();
    }
    const out: Record<string, any> = {};
    for (const [k, v] of Object.entries(value)) {
      if (typeof v !== "function") out[k] = stringifyBigInts(v);
    }
    return out;
  }
  return value;
}

export function metasFromInstructions(instructions: any[]) {
  const result = new Map<
    string,
    { address: string; role: string; writable: boolean; signer: boolean }
  >();
  for (const ix of instructions ?? []) {
    for (const meta of ix.keys ?? ix.accounts ?? []) {
      const account = meta.pubkey ?? meta.address;
      const address = account?.toBase58?.() ?? String(account);
      const old = result.get(address);
      const writable =
        meta.isWritable ??
        (meta.role === AccountRole.WRITABLE ||
          meta.role === AccountRole.WRITABLE_SIGNER);
      const signer =
        meta.isSigner ??
        (meta.role === AccountRole.READONLY_SIGNER ||
          meta.role === AccountRole.WRITABLE_SIGNER);
      result.set(address, {
        address,
        role: old?.role ?? "instruction_account",
        writable: Boolean(writable || old?.writable),
        signer: Boolean(signer || old?.signer),
      });
    }
  }
  return [...result.values()];
}
