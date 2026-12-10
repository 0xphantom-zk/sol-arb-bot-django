import { DexAdapter, DexName } from "../types.js";
import { MeteoraAdapter } from "./meteora.js";
import { OrcaAdapter } from "./orca.js";
import {
  RaydiumAmmV4Adapter,
  RaydiumClmmAdapter,
  RaydiumCpmmAdapter
} from "./raydium.js";

export const adapters = new Map<DexName, DexAdapter>([
  ["meteora", new MeteoraAdapter()],
  ["orca", new OrcaAdapter()],
  ["raydium_clmm", new RaydiumClmmAdapter()],
  ["raydium_amm_v4", new RaydiumAmmV4Adapter()],
  ["raydium_cpmm", new RaydiumCpmmAdapter()]
]);
