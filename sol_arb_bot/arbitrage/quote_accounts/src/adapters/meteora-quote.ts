import BN from "bn.js";

const MAX_BIN_ARRAY_COUNT = 32;
const INSUFFICIENT_LIQUIDITY_ERROR = "SWAP_QUOTE_INSUFFICIENT_LIQUIDITY";

interface MeteoraQuotePool<TBin, TQuote> {
  getBinArrayForSwap(swapForY: boolean, count: number): Promise<TBin[]>;
  swapQuote(
    amount: BN,
    swapForY: boolean,
    slippage: BN,
    bins: TBin[],
    isPartialFill: boolean,
  ): TQuote & { consumedInAmount: BN };
}

export function assertExecutableQuote(
  quote: { consumedInAmount: BN; outAmount: BN },
  requestedAmount: BN,
) {
  if (quote.consumedInAmount.lt(requestedAmount)) {
    throw new Error(
      `Insufficient liquidity for full requested amount: consumed ${quote.consumedInAmount.toString()} of ${requestedAmount.toString()}`,
    );
  }
  if (quote.outAmount.isZero()) {
    throw new Error(
      "No executable liquidity: Meteora quote returned zero output",
    );
  }
}

export async function quoteWithBinArrayExpansion<TBin, TQuote>(
  pool: MeteoraQuotePool<TBin, TQuote>,
  swapForY: boolean,
  amount: BN,
  slippage: BN,
  initialCount: number,
) {
  if (
    !Number.isInteger(initialCount) ||
    initialCount < 1 ||
    initialCount > MAX_BIN_ARRAY_COUNT
  ) {
    throw new RangeError(
      `initial bin array count must be between 1 and ${MAX_BIN_ARRAY_COUNT}`,
    );
  }

  let count = initialCount;
  while (true) {
    const bins = await pool.getBinArrayForSwap(swapForY, count);
    try {
      return {
        bins,
        quote: pool.swapQuote(amount, swapForY, slippage, bins, false),
        binArrayCount: count,
        partialFill: false,
      };
    } catch (error) {
      if ((error as { name?: string })?.name !== INSUFFICIENT_LIQUIDITY_ERROR) {
        throw error;
      }
      if (count === MAX_BIN_ARRAY_COUNT) {
        try {
          const quote = pool.swapQuote(amount, swapForY, slippage, bins, true);
          if (quote.consumedInAmount.isZero()) throw error;
          return { bins, quote, binArrayCount: count, partialFill: true };
        } catch (partialError) {
          if (
            (partialError as { name?: string })?.name ===
            INSUFFICIENT_LIQUIDITY_ERROR
          ) {
            throw error;
          }
          throw partialError;
        }
      }
      count = Math.min(count * 2, MAX_BIN_ARRAY_COUNT);
    }
  }
}
