import assert from "node:assert/strict";
import test from "node:test";
import { formatErrorMessage } from "../src/utils.js";

test("formats Error and non-Error quote failures", () => {
  assert.equal(formatErrorMessage(new Error("RPC unavailable")), "RPC unavailable");
  assert.equal(formatErrorMessage({ message: "Pool state unavailable" }), "Pool state unavailable");
  assert.equal(
    formatErrorMessage({ code: "NO_QUOTE", amount: 0n }),
    '{"code":"NO_QUOTE","amount":"0"}',
  );
});

test("redacts credentials in structured quote errors", () => {
  assert.equal(
    formatErrorMessage({
      reason: "upstream failure",
      apiKey: "sensitive",
    }),
    '{"reason":"upstream failure","apiKey":"[REDACTED]"}',
  );
});
