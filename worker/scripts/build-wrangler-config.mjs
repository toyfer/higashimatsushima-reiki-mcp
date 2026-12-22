// Builds the deploy-time wrangler config by injecting environment-specific
// values into the committed base config (wrangler.jsonc). Real values never
// live in this repository: they come from the environment.
//
//   CLOUDFLARE_ACCOUNT_ID  (required)  Cloudflare account id
//   OAUTH_KV_ID            (required)  KV namespace id for the OAUTH_KV binding
//   WORKER_DOMAIN          (required)  custom domain route, e.g. example.com
//                                      (required so a deploy that would go out
//                                      without its production route fails loudly
//                                      instead of exiting green, SPEC §2.1)
//
// Usage: node scripts/build-wrangler-config.mjs [output-path]
// Default output: wrangler.deploy.jsonc (gitignored).
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

export function buildConfig(base, env) {
  const accountId = env.CLOUDFLARE_ACCOUNT_ID;
  const kvId = env.OAUTH_KV_ID;
  const domain = env.WORKER_DOMAIN;
  if (!accountId) throw new Error("CLOUDFLARE_ACCOUNT_ID is not set");
  if (!kvId) throw new Error("OAUTH_KV_ID is not set");
  if (!domain) throw new Error("WORKER_DOMAIN is not set");
  const config = { ...base, account_id: accountId };
  config.kv_namespaces = [{ binding: "OAUTH_KV", id: kvId }];
  config.routes = [{ pattern: domain, custom_domain: true }];
  return config;
}

function main() {
  const output = process.argv[2] ?? "wrangler.deploy.jsonc";
  const base = JSON.parse(readFileSync("wrangler.jsonc", "utf8"));
  const config = buildConfig(base, process.env);
  writeFileSync(output, JSON.stringify(config, null, 2) + "\n");
  console.log(`wrote ${output}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main();
}
