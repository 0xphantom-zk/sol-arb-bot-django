import assert from "node:assert/strict";
import test from "node:test";
import { responseBase } from "../src/utils.js";

test("responseBase keeps the requested input amount", () => {
  const request = {
    dex: "meteora" as const,
    pool_address: "HULPH39ikTov5n4AKVCbrPTG1rStXCcsdvu7Q1QpuayK",
    quoted_amount_in: "998511560",
    mint_in: "So11111111111111111111111111111111111111112",
    mint_out: "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
    slippage_bps: 100,
  };

  const result = responseBase(
    request,
    "0",
    "0",
    {},
    [],
    {
      consumed_in_amount: "18",
      partial_fill: true,
    },
  );

  assert.equal(result.quoted_amount_in, "998511560");
  assert.equal(result.quote_metadata.consumed_in_amount, "18");
});
