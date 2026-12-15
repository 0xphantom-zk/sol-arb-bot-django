import assert from "node:assert/strict";
import test from "node:test";
import {
  meteoraPoolAccounts,
  orcaSwapV2PoolAccounts,
  raydiumAmmV4PoolAccounts,
  raydiumClmmPoolAccounts,
  raydiumCpmmPoolAccounts,
} from "../src/adapters/account-mappers.js";

test("Meteora mapper returns the DLMM builder's flat accounts", () => {
  const accounts = meteoraPoolAccounts({
    poolAddress: "pool",
    bitmapExtension: "bitmap",
    bitmapExtensionWritable: true,
    reserveX: "reserve-x",
    reserveY: "reserve-y",
    oracle: "oracle",
    binArrays: ["bin-array"],
    mintX: "mint-x",
    mintY: "mint-y",
    tokenXProgram: "token-program-x",
    tokenYProgram: "token-program-y",
    eventAuthority: "event-authority",
    hostFeeIn: "program-id-sentinel",
  });

  assert.deepEqual(accounts, {
    pool_state: "pool",
    bin_array_bitmap_ext: "bitmap",
    bin_array_bitmap_ext_writable: true,
    reserve_x: "reserve-x",
    reserve_y: "reserve-y",
    oracle: "oracle",
    bin_arrays: ["bin-array"],
    token_x_mint: "mint-x",
    token_y_mint: "mint-y",
    token_x_program: "token-program-x",
    token_y_program: "token-program-y",
    event_authority: "event-authority",
    host_fee_in: "program-id-sentinel",
  });
});

test("Orca mapper extracts the swapV2 accounts and direction", () => {
  const accounts = Array.from({ length: 17 }, (_, index) => ({
    address: `account-${index}`,
  }));
  accounts[5] = { address: "mint-a" };
  accounts[6] = { address: "mint-b" };
  const data = Buffer.concat([
    Buffer.from("2b04ed0b1ac91e62", "hex"),
    Buffer.alloc(32),
    Buffer.from([1, 1]),
    Buffer.from([1, 1, 0, 0, 0, 6, 2]),
  ]);
  const mapped = orcaSwapV2PoolAccounts(
    "pool",
    { accounts, data },
    "mint-a",
    "mint-b",
  );

  assert.deepEqual(mapped, {
    pool_state: "pool",
    a_to_b: true,
    token_program_a: "account-0",
    token_program_b: "account-1",
    memo_program: "account-2",
    token_mint_a: "mint-a",
    token_mint_b: "mint-b",
    token_vault_a: "account-8",
    token_vault_b: "account-10",
    tick_array_0: "account-11",
    tick_array_1: "account-12",
    tick_array_2: "account-13",
    oracle: "account-14",
    remaining_tick_arrays: ["account-15", "account-16"],
    swap_v2_data: data.toString("base64"),
  });
});

test("Orca mapper rejects instruction data with a different direction", () => {
  const accounts = Array.from({ length: 15 }, (_, index) => ({
    address: `account-${index}`,
  }));
  accounts[5] = { address: "mint-a" };
  accounts[6] = { address: "mint-b" };
  const data = Buffer.concat([
    Buffer.from("2b04ed0b1ac91e62", "hex"),
    Buffer.alloc(32),
    Buffer.from([1, 0]),
  ]);

  assert.throws(
    () => orcaSwapV2PoolAccounts("pool", { accounts, data }, "mint-a", "mint-b"),
    /direction does not match/,
  );
});

test("Raydium AMM v4 mapper flattens every OpenBook account", () => {
  const poolKeys = {
    openOrders: "open-orders",
    targetOrders: "target-orders",
    vault: { A: "coin-vault", B: "pc-vault" },
    marketProgramId: "market-program",
    marketId: "market",
    marketBids: "bids",
    marketAsks: "asks",
    marketEventQueue: "event-queue",
    marketBaseVault: "base-vault",
    marketQuoteVault: "quote-vault",
    marketAuthority: "market-authority",
  };

  assert.deepEqual(raydiumAmmV4PoolAccounts(poolKeys), {
    open_orders: "open-orders",
    target_orders: "target-orders",
    pool_coin_token_account: "coin-vault",
    pool_pc_token_account: "pc-vault",
    serum_program: "market-program",
    serum_market: "market",
    serum_bids: "bids",
    serum_asks: "asks",
    serum_event_queue: "event-queue",
    serum_coin_vault: "base-vault",
    serum_pc_vault: "quote-vault",
    serum_vault_signer: "market-authority",
  });
});

test("Raydium CPMM mapper selects vaults and token programs by direction", () => {
  const mapped = raydiumCpmmPoolAccounts(
    {
      vault: { A: "vault-a", B: "vault-b" },
      config: { id: "config" },
      observationId: "observation",
    },
    {
      mintA: { programId: "program-a" },
      mintB: { programId: "program-b" },
    },
    false,
  );

  assert.deepEqual(mapped, {
    amm_config: "config",
    input_vault: "vault-b",
    output_vault: "vault-a",
    input_token_program: "program-b",
    output_token_program: "program-a",
    observation_state: "observation",
  });
});

test("Raydium CLMM mapper selects direction-specific vaults", () => {
  const poolInfo = { config: { id: "config", tickSpacing: 64 } };
  const rpcData = {
    vaultA: "vault-a",
    vaultB: "vault-b",
    observationId: "observation",
  };
  const mapAccounts = (direction: boolean) =>
    raydiumClmmPoolAccounts(
      poolInfo,
      rpcData,
      direction,
      ["tick-array"],
      null,
      "token-2022",
      "memo",
    );

  const sharedAccounts = {
    amm_config: "config",
    observation_state: "observation",
    token_2022_program: "token-2022",
    memo_program: "memo",
    tick_arrays: ["tick-array"],
    tick_array_bitmap_extension: null,
  };

  assert.deepEqual(mapAccounts(false), {
    ...sharedAccounts,
    input_vault: "vault-b",
    output_vault: "vault-a",
  });
  assert.deepEqual(mapAccounts(true), {
    ...sharedAccounts,
    input_vault: "vault-a",
    output_vault: "vault-b",
  });
});
