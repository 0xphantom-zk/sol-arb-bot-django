import assert from "node:assert/strict";
import test from "node:test";
import BN from "bn.js";
import {
  assertExecutableQuote,
  quoteWithBinArrayExpansion,
} from "../src/adapters/meteora-quote.js";

test("Meteora quote rejects an incomplete fill for the requested amount", () => {
  assert.throws(
    () =>
      assertExecutableQuote(
        { consumedInAmount: new BN(18), outAmount: new BN(0) },
        new BN(998511560),
      ),
    /Insufficient liquidity for full requested amount: consumed 18 of 998511560/,
  );
});

test("Meteora quote rejects zero output for a fully consumed input", () => {
  assert.throws(
    () =>
      assertExecutableQuote(
        { consumedInAmount: new BN(100), outAmount: new BN(0) },
        new BN(100),
      ),
    /zero output/,
  );
});

test("Meteora quote accepts a complete fill with positive output", () => {
  assert.doesNotThrow(() =>
    assertExecutableQuote(
      { consumedInAmount: new BN(100), outAmount: new BN(200) },
      new BN(100),
    ),
  );
});

test("Meteora quote retries with more arrays after insufficient liquidity", async () => {
  const requestedCounts: number[] = [];
  const pool = {
    async getBinArrayForSwap(_swapForY: boolean, count: number) {
      requestedCounts.push(count);
      return [count];
    },
    swapQuote(_amount: BN, _swapForY: boolean, _slippage: BN, bins: number[]) {
      if (bins[0] < 16) {
        const error = new Error("Insufficient liquidity in binArrays for swapQuote");
        error.name = "SWAP_QUOTE_INSUFFICIENT_LIQUIDITY";
        throw error;
      }
      return { binArrays: bins, consumedInAmount: new BN(10) };
    },
  };

  const result = await quoteWithBinArrayExpansion(
    pool,
    true,
    new BN(10),
    new BN(50),
    8,
  );

  assert.deepEqual(requestedCounts, [8, 16]);
  assert.equal(result.binArrayCount, 16);
  assert.equal(result.partialFill, false);
  assert.deepEqual(result.quote.binArrays, [16]);
});

test("Meteora quote does not retry unrelated SDK errors", async () => {
  const requestedCounts: number[] = [];
  const failure = new Error("RPC unavailable");
  const pool = {
    async getBinArrayForSwap(_swapForY: boolean, count: number) {
      requestedCounts.push(count);
      return [count];
    },
    swapQuote() {
      throw failure;
    },
  };

  await assert.rejects(
    quoteWithBinArrayExpansion(pool, false, new BN(10), new BN(50), 8),
    (error) => error === failure,
  );
  assert.deepEqual(requestedCounts, [8]);
});

test("Meteora quote preserves the liquidity error after the maximum count", async () => {
  const failure = new Error("Insufficient liquidity in binArrays for swapQuote");
  failure.name = "SWAP_QUOTE_INSUFFICIENT_LIQUIDITY";
  const pool = {
    async getBinArrayForSwap(_swapForY: boolean, count: number) {
      return [count];
    },
    swapQuote() {
      throw failure;
    },
  };

  await assert.rejects(
    quoteWithBinArrayExpansion(pool, true, new BN(10), new BN(50), 32),
    (error) => error === failure,
  );
});

test("Meteora quote returns the actual consumed amount as a partial fill", async () => {
  const requestedCounts: number[] = [];
  const pool = {
    async getBinArrayForSwap(_swapForY: boolean, count: number) {
      requestedCounts.push(count);
      return [count];
    },
    swapQuote(
      _amount: BN,
      _swapForY: boolean,
      _slippage: BN,
      _bins: number[],
      isPartialFill: boolean,
    ) {
      if (!isPartialFill) {
        const error = new Error("Insufficient liquidity in binArrays for swapQuote");
        error.name = "SWAP_QUOTE_INSUFFICIENT_LIQUIDITY";
        throw error;
      }
      return { consumedInAmount: new BN(7), outAmount: new BN(5) };
    },
  };

  const result = await quoteWithBinArrayExpansion(
    pool,
    true,
    new BN(10),
    new BN(50),
    32,
  );

  assert.deepEqual(requestedCounts, [32]);
  assert.equal(result.partialFill, true);
  assert.equal(result.quote.consumedInAmount.toString(), "7");
});
