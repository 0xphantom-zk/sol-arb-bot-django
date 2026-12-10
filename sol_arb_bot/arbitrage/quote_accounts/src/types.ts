export type DexName =
  | "meteora"
  | "orca"
  | "raydium_clmm"
  | "raydium_amm_v4"
  | "raydium_cpmm";

export interface QuoteRequest {
  dex: DexName;
  pool_address: string;
  quoted_amount_in: string;
  mint_in: string;
  mint_out: string;
  slippage_bps: number;
}

export interface AccountMetaResult {
  address: string;
  role: string;
  writable: boolean;
  signer: boolean;
}

export interface QuoteResponse {
  success: true;
  dex: DexName;
  pool_address: string;
  mint_in: string;
  mint_out: string;
  quoted_amount_in: string;
  quoted_amount_out: string;
  min_amount_out: string;
  fee_amount: string | null;
  pool_accounts: Record<string, unknown>;
  instruction_accounts: AccountMetaResult[];
  quote_metadata: Record<string, unknown>;
}

export interface DexAdapter {
  quote(request: QuoteRequest): Promise<QuoteResponse>;
}
