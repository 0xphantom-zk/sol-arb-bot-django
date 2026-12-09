import { app } from "./app.js";
import { env } from "./config.js";

const server = app.listen(env.PORT, () => {
  console.log(`[solana-dex-service] listening on :${env.PORT}`);
  console.log(`[solana-dex-service] network=${env.NETWORK}`);
});

function shutdown(signal: string) {
  console.log(`${signal} received; closing server`);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(1), 10000).unref();
}
process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));
