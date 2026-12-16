import assert from "node:assert/strict";
import test from "node:test";
import { createRpcFallbackFetch } from "../src/rpc-fallback.js";

test("falls back after a network error and starts the next request at primary", async () => {
  const attempted: string[] = [];
  const rpcFetch = createRpcFallbackFetch(
    ["https://primary.invalid", "https://fallback.invalid"],
    async (input) => {
      const url = String(input);
      attempted.push(url);
      if (url.includes("primary")) throw new Error("connection refused");
      return new Response("{}", { status: 200 });
    },
  );

  await rpcFetch("https://primary.invalid");
  assert.deepEqual(attempted, [
    "https://primary.invalid",
    "https://fallback.invalid",
  ]);

  attempted.length = 0;
  await rpcFetch("https://primary.invalid");
  assert.deepEqual(attempted, [
    "https://primary.invalid",
    "https://fallback.invalid",
  ]);
});

test("fails over on provider auth errors, rate limits, and server errors", async () => {
  for (const failureStatus of [401, 403, 408, 425, 429, 503]) {
    const attempted: string[] = [];
    const rpcFetch = createRpcFallbackFetch(
      ["https://primary.invalid", "https://fallback.invalid"],
      async (input) => {
        const url = String(input);
        attempted.push(url);
        return new Response("{}", {
          status: url.includes("primary") ? failureStatus : 200,
        });
      },
    );

    const response = await rpcFetch("https://primary.invalid");
    assert.equal(response.status, 200);
    assert.deepEqual(attempted, [
      "https://primary.invalid",
      "https://fallback.invalid",
    ]);
  }
});

test("fails over when an endpoint hangs until its timeout", async () => {
  const attempted: string[] = [];
  const rpcFetch = createRpcFallbackFetch(
    ["https://primary.invalid", "https://fallback.invalid"],
    async (input, init) => {
      const url = String(input);
      attempted.push(url);
      if (url.includes("primary")) {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener(
            "abort",
            () => {
              reject(init.signal?.reason);
            },
            { once: true },
          );
        });
      }
      return new Response("{}", { status: 200 });
    },
    10,
  );

  const response = await rpcFetch("https://primary.invalid");
  assert.equal(response.status, 200);
  assert.deepEqual(attempted, [
    "https://primary.invalid",
    "https://fallback.invalid",
  ]);
});

test("does not fall back for non-transient client errors", async () => {
  const attempted: string[] = [];
  const rpcFetch = createRpcFallbackFetch(
    ["https://primary.invalid", "https://fallback.invalid"],
    async (input) => {
      attempted.push(String(input));
      return new Response("{}", { status: 400 });
    },
  );

  const response = await rpcFetch("https://primary.invalid");
  assert.equal(response.status, 400);
  assert.deepEqual(attempted, ["https://primary.invalid"]);
});
