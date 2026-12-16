export function createRpcFallbackFetch(
  urls: string[],
  fetcher: typeof fetch = globalThis.fetch,
  timeoutMs = 10000,
): typeof fetch {
  return async (input, init) => {
    const errors: string[] = [];
    for (const url of urls) {
      const request = input instanceof Request ? input : undefined;
      const callerSignal = init?.signal ?? request?.signal;
      if (callerSignal?.aborted) {
        throw callerSignal.reason ?? new DOMException("Aborted", "AbortError");
      }

      const controller = new AbortController();
      const abortFromCaller = () => controller.abort(callerSignal?.reason);
      callerSignal?.addEventListener("abort", abortFromCaller, { once: true });
      const timer = setTimeout(
        () =>
          controller.abort(
            new DOMException("RPC endpoint timed out", "TimeoutError"),
          ),
        timeoutMs,
      );
      try {
        const response = await fetcher(url, {
          ...init,
          signal: controller.signal,
        });
        if (
          ![401, 403, 408, 425, 429].includes(response.status) &&
          response.status < 500
        ) {
          return response;
        }
        errors.push(`HTTP ${response.status}`);
      } catch (error) {
        if (callerSignal?.aborted) throw error;
        errors.push(error instanceof Error ? error.message : String(error));
      } finally {
        clearTimeout(timer);
        callerSignal?.removeEventListener("abort", abortFromCaller);
      }
    }

    throw new Error(
      `All configured Solana RPC endpoints failed: ${errors.join("; ")}`,
    );
  };
}
