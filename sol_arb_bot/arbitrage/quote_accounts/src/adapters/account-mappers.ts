const ORCA_SWAP_V2_DISCRIMINATOR = Buffer.from("2b04ed0b1ac91e62", "hex");

function requiredAddress(value: any, field: string): string {
  const address = value?.toBase58?.() ?? value?.address ?? value;
  if (typeof address !== "string" || !address) {
    throw new Error(`Missing or invalid pool account: ${field}`);
  }
  return address;
}

export function meteoraPoolAccounts(accounts: {
  poolAddress: string;
  bitmapExtension: string;
  bitmapExtensionWritable: boolean;
  reserveX: unknown;
  reserveY: unknown;
  oracle: unknown;
  binArrays: string[];
  mintX: string;
  mintY: string;
  tokenXProgram: unknown;
  tokenYProgram: unknown;
  eventAuthority: unknown;
  hostFeeIn: unknown;
}) {
  return {
    pool_state: accounts.poolAddress,
    bin_array_bitmap_ext: accounts.bitmapExtension,
    bin_array_bitmap_ext_writable: accounts.bitmapExtensionWritable,
    reserve_x: requiredAddress(accounts.reserveX, "reserve_x"),
    reserve_y: requiredAddress(accounts.reserveY, "reserve_y"),
    oracle: requiredAddress(accounts.oracle, "oracle"),
    bin_arrays: accounts.binArrays,
    token_x_mint: accounts.mintX,
    token_y_mint: accounts.mintY,
    token_x_program: requiredAddress(accounts.tokenXProgram, "token_x_program"),
    token_y_program: requiredAddress(accounts.tokenYProgram, "token_y_program"),
    event_authority: requiredAddress(accounts.eventAuthority, "event_authority"),
    host_fee_in: requiredAddress(accounts.hostFeeIn, "host_fee_in"),
  };
}

export function orcaSwapV2PoolAccounts(
  poolAddress: string,
  instruction: any,
  mintIn: string,
  mintOut: string,
) {
  const accounts = instruction?.accounts;
  const data = Buffer.from(instruction?.data ?? []);
  if (!Array.isArray(accounts) || accounts.length < 15) {
    throw new Error("Orca swapV2 instruction is missing required accounts");
  }
  if (
    data.length < 42 ||
    !data.subarray(0, 8).equals(ORCA_SWAP_V2_DISCRIMINATOR)
  ) {
    throw new Error("Orca SDK did not return a valid swapV2 instruction");
  }

  const accountAt = (index: number, field: string) =>
    requiredAddress(accounts[index]?.address ?? accounts[index]?.pubkey, field);
  const tokenMintA = accountAt(5, "token_mint_a");
  const tokenMintB = accountAt(6, "token_mint_b");
  const aToB = mintIn === tokenMintA && mintOut === tokenMintB;
  if (!aToB && !(mintIn === tokenMintB && mintOut === tokenMintA)) {
    throw new Error("Requested mints do not match Orca Whirlpool pool");
  }
  if (data[40] !== 1 || data[41] !== Number(aToB)) {
    throw new Error("Orca swapV2 data direction does not match requested mints");
  }

  return {
    pool_state: poolAddress,
    a_to_b: aToB,
    token_program_a: accountAt(0, "token_program_a"),
    token_program_b: accountAt(1, "token_program_b"),
    memo_program: accountAt(2, "memo_program"),
    token_mint_a: tokenMintA,
    token_mint_b: tokenMintB,
    token_vault_a: accountAt(8, "token_vault_a"),
    token_vault_b: accountAt(10, "token_vault_b"),
    tick_array_0: accountAt(11, "tick_array_0"),
    tick_array_1: accountAt(12, "tick_array_1"),
    tick_array_2: accountAt(13, "tick_array_2"),
    oracle: accountAt(14, "oracle"),
    remaining_tick_arrays: accounts
      .slice(15)
      .map((account: any, index: number) =>
        requiredAddress(
          account?.address ?? account?.pubkey,
          `remaining_tick_arrays[${index}]`,
        ),
      ),
    swap_v2_data: data.toString("base64"),
  };
}

export function raydiumAmmV4PoolAccounts(poolKeys: any) {
  return {
    open_orders: requiredAddress(poolKeys?.openOrders, "open_orders"),
    target_orders: requiredAddress(poolKeys?.targetOrders, "target_orders"),
    pool_coin_token_account: requiredAddress(poolKeys?.vault?.A, "pool_coin_token_account"),
    pool_pc_token_account: requiredAddress(poolKeys?.vault?.B, "pool_pc_token_account"),
    serum_program: requiredAddress(poolKeys?.marketProgramId, "serum_program"),
    serum_market: requiredAddress(poolKeys?.marketId, "serum_market"),
    serum_bids: requiredAddress(poolKeys?.marketBids, "serum_bids"),
    serum_asks: requiredAddress(poolKeys?.marketAsks, "serum_asks"),
    serum_event_queue: requiredAddress(poolKeys?.marketEventQueue, "serum_event_queue"),
    serum_coin_vault: requiredAddress(poolKeys?.marketBaseVault, "serum_coin_vault"),
    serum_pc_vault: requiredAddress(poolKeys?.marketQuoteVault, "serum_pc_vault"),
    serum_vault_signer: requiredAddress(poolKeys?.marketAuthority, "serum_vault_signer"),
  };
}

export function raydiumCpmmPoolAccounts(
  poolKeys: any,
  poolInfo: any,
  baseIn: boolean,
) {
  const vaultA = requiredAddress(poolKeys?.vault?.A, "vault.A");
  const vaultB = requiredAddress(poolKeys?.vault?.B, "vault.B");
  const tokenProgramA = requiredAddress(poolInfo?.mintA?.programId, "mintA.programId");
  const tokenProgramB = requiredAddress(poolInfo?.mintB?.programId, "mintB.programId");
  return {
    amm_config: requiredAddress(poolKeys?.config?.id, "amm_config"),
    input_vault: baseIn ? vaultA : vaultB,
    output_vault: baseIn ? vaultB : vaultA,
    input_token_program: baseIn ? tokenProgramA : tokenProgramB,
    output_token_program: baseIn ? tokenProgramB : tokenProgramA,
    observation_state: requiredAddress(poolKeys?.observationId, "observation_state"),
  };
}

export function raydiumClmmPoolAccounts(
  poolInfo: { config: { id: unknown } },
  rpcData: {
    vaultA: unknown;
    vaultB: unknown;
    observationId: unknown;
  },
  direction: boolean,
  tickArrays: string[],
  bitmapExtension: string | null,
  token2022Program: string,
  memoProgram: string,
) {
  return {
    amm_config: requiredAddress(poolInfo.config.id, "amm_config"),
    input_vault: requiredAddress(
      direction ? rpcData.vaultA : rpcData.vaultB,
      "input_vault",
    ),
    output_vault: requiredAddress(
      direction ? rpcData.vaultB : rpcData.vaultA,
      "output_vault",
    ),
    observation_state: requiredAddress(rpcData.observationId, "observation_state"),
    token_2022_program: token2022Program,
    memo_program: memoProgram,
    tick_arrays: tickArrays,
    tick_array_bitmap_extension: bitmapExtension,
  };
}
