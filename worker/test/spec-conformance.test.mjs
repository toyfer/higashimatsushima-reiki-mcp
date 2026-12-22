import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import worker, {
  bearerOk,
  consentGrantedScopes,
  grantedScopes,
  hasMcpScope,
  logEvent,
  mcpApiHandler,
} from "../src/index.js";
import { buildConfig } from "../scripts/build-wrangler-config.mjs";
import { AUTH_ENV, TEST_AUTH_TOKEN, mockFetch, pagesJson, request } from "./helpers.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WORKER_ROOT = path.resolve(HERE, "..");
const REPO_ROOT = path.resolve(WORKER_ROOT, "..");

const TOOLS_LIST = { jsonrpc: "2.0", id: 1, method: "tools/list" };

async function withCapturedLogs(fn) {
  const orig = console.log;
  const lines = [];
  console.log = (...args) => {
    lines.push(args.map(String).join(" "));
  };
  try {
    return { result: await fn(), lines };
  } finally {
    console.log = orig;
  }
}

function parsedLogs(lines) {
  return lines
    .filter((l) => l.startsWith("{"))
    .map((l) => JSON.parse(l));
}

test("SPEC §3.2 bearerOk accepts Bearer/bearer/BEARER/mixed-case and the raw token", async () => {
  for (const header of [
    `Bearer ${TEST_AUTH_TOKEN}`,
    `bearer ${TEST_AUTH_TOKEN}`,
    `BEARER ${TEST_AUTH_TOKEN}`,
    `BeArEr ${TEST_AUTH_TOKEN}`,
    TEST_AUTH_TOKEN,
  ]) {
    assert.equal(await bearerOk(header, TEST_AUTH_TOKEN), true, header);
  }
  for (const header of ["Bearer wrong-token", "wrong-token", "", "Bearer "]) {
    assert.equal(await bearerOk(header, TEST_AUTH_TOKEN), false, JSON.stringify(header));
  }
});

test("SPEC §3.2 raw token and lowercase scheme serve tools/list; wrong raw token is 401", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    for (const header of [`bearer ${TEST_AUTH_TOKEN}`, `BEARER ${TEST_AUTH_TOKEN}`, TEST_AUTH_TOKEN]) {
      const res = await worker.fetch(request("/mcp", TOOLS_LIST, "POST", { Authorization: header }), AUTH_ENV);
      assert.equal(res.status, 200, header);
    }
    const wrong = await worker.fetch(
      request("/mcp", TOOLS_LIST, "POST", { Authorization: "wrong-token" }),
      AUTH_ENV
    );
    assert.equal(wrong.status, 401);
  } finally {
    restore();
  }
});

test("SPEC §3.1 consent always grants mcp, offline_access only when requested", () => {
  assert.deepEqual(consentGrantedScopes([]), ["mcp"]);
  assert.deepEqual(consentGrantedScopes(undefined), ["mcp"]);
  assert.deepEqual(consentGrantedScopes(["offline_access"]), ["mcp", "offline_access"]);
  assert.deepEqual(consentGrantedScopes(["mcp"]), ["mcp"]);
  assert.deepEqual(consentGrantedScopes(["mcp", "offline_access"]), ["mcp", "offline_access"]);
  assert.deepEqual(consentGrantedScopes(["bogus"]), ["mcp"]);
  assert.deepEqual(consentGrantedScopes(["bogus", "offline_access"]), ["mcp", "offline_access"]);
});

test("SPEC §3.1 grantedScopes reads ctx.auth.scope and ctx.props.scope carriers", () => {
  assert.deepEqual(grantedScopes({ auth: { scope: ["offline_access"] } }), ["offline_access"]);
  assert.deepEqual(grantedScopes({ props: { userId: "toyfer", scope: ["mcp"] } }), ["mcp"]);
  assert.equal(hasMcpScope({ auth: { scope: ["mcp"] } }), true);
  assert.equal(hasMcpScope({ auth: { scope: ["offline_access"] } }), false);
  assert.equal(hasMcpScope({ props: { scope: "mcp offline_access" } }), true);
  assert.equal(hasMcpScope({}), false);
  assert.equal(hasMcpScope(null), false);
});

test("SPEC §3.1 grantedScopes treats ctx.auth.scope as authoritative over stale props scope (downscoped token)", () => {
  // A token downscoped at refresh carries no `mcp` in its token record
  // while grant props may still list it; the scopes must not be unioned.
  const downscoped = {
    auth: { scope: ["offline_access"] },
    props: { userId: "toyfer", scope: ["mcp", "offline_access"] },
  };
  assert.deepEqual(grantedScopes(downscoped), ["offline_access"]);
  assert.equal(hasMcpScope(downscoped), false);
  assert.deepEqual(
    grantedScopes({ auth: { scope: [] }, props: { scope: ["mcp"] } }),
    []
  );
  assert.equal(hasMcpScope({ auth: { scope: [] }, props: { scope: ["mcp"] } }), false);
});

test("SPEC §3.1 mcpApiHandler rejects tokens without mcp (403) and serves tools/list with mcp", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const denied = await mcpApiHandler.fetch(
      request("/mcp", TOOLS_LIST),
      {},
      { auth: { scope: ["offline_access"] }, props: { userId: "toyfer", scope: ["offline_access"] } }
    );
    assert.equal(denied.status, 403);
    assert.match(denied.headers.get("www-authenticate") || "", /insufficient_scope/);
    assert.match(denied.headers.get("www-authenticate") || "", /scope="mcp"/);
    assert.doesNotMatch(await denied.text(), /search_laws/);

    const noCtx = await mcpApiHandler.fetch(request("/mcp", TOOLS_LIST), {}, {});
    assert.equal(noCtx.status, 403);

    // Downscoped token: auth scope lacks `mcp` but stale grant props still
    // carry it. The token-record scope is authoritative, so this is 403.
    const downscoped = await mcpApiHandler.fetch(request("/mcp", TOOLS_LIST), {}, {
      auth: { scope: ["offline_access"] },
      props: { userId: "toyfer", scope: ["mcp", "offline_access"] },
    });
    assert.equal(downscoped.status, 403);
    assert.match(downscoped.headers.get("www-authenticate") || "", /insufficient_scope/);
    assert.doesNotMatch(await downscoped.text(), /search_laws|reiki_status/);

    for (const ctx of [
      { auth: { scope: ["mcp"] }, props: { userId: "toyfer" } },
      { props: { userId: "toyfer", scope: ["mcp", "offline_access"] } },
    ]) {
      const res = await mcpApiHandler.fetch(request("/mcp", TOOLS_LIST), {}, ctx);
      assert.equal(res.status, 200, JSON.stringify(Object.keys(ctx)));
      const body = await res.json();
      assert.equal(body.result.tools[0].name, "reiki_status");
    }
  } finally {
    restore();
  }
});

test("SPEC §4.1 GET / returns the exact status shape; GET / and GET /mcp with SSE Accept are 405", async () => {
  const root = await worker.fetch(new Request("http://localhost/"), {});
  assert.equal(root.status, 200);
  assert.deepEqual(await root.json(), {
    server: "higashimatsushima-reiki-mcp",
    version: "0.2.0",
    status: "ok",
    transport: "streamable-http (stateless)",
    endpoint: "POST /mcp",
  });

  const sse = await worker.fetch(
    new Request("http://localhost/mcp", { headers: { Accept: "text/event-stream" } }),
    {}
  );
  assert.equal(sse.status, 405);

  const rootSse = await worker.fetch(
    new Request("http://localhost/", { headers: { Accept: "text/event-stream" } }),
    {}
  );
  assert.equal(rootSse.status, 405);
  assert.match(rootSse.headers.get("allow") || "", /POST/);
});

test("SPEC §5.2 logEvent emits {srv, event} JSON lines, drops credentials, never throws", async () => {
  const { lines } = await withCapturedLogs(async () => {
    logEvent("upstream_failure", {
      endpoint: "/api/meta.json",
      status: 503,
      token: "DO-NOT-LOG",
      password: "DO-NOT-LOG",
      authorization: "DO-NOT-LOG",
      body: "DO-NOT-LOG",
      nested: { token: "x" },
    });
  });
  assert.equal(lines.length, 1);
  assert.doesNotMatch(lines[0], /DO-NOT-LOG/);
  const rec = JSON.parse(lines[0]);
  assert.equal(rec.srv, "higashimatsushima-reiki-mcp");
  assert.equal(rec.event, "upstream_failure");
  assert.equal(rec.endpoint, "/api/meta.json");
  assert.equal(rec.status, 503);
  assert.equal("token" in rec, false);
  assert.equal("nested" in rec, false);

  const circular = {};
  circular.self = circular;
  assert.doesNotThrow(() => logEvent("startup", circular));
  const orig = console.log;
  console.log = () => {
    throw new Error("boom");
  };
  try {
    assert.doesNotThrow(() => logEvent("startup", { status: 1 }));
  } finally {
    console.log = orig;
  }
});

test("SPEC §5.2 Pages fetch failure logs upstream_failure with endpoint+status only", async () => {
  const restore = mockFetch(async () => new Response("down", { status: 503 }));
  try {
    const { result, lines } = await withCapturedLogs(() =>
      worker.fetch(
        request("/mcp", {
          jsonrpc: "2.0",
          id: 4,
          method: "tools/call",
          params: { name: "reiki_status", arguments: {} },
        }),
        AUTH_ENV
      )
    );
    assert.equal(result.status, 200);
    const logs = parsedLogs(lines).filter((l) => l.event === "upstream_failure");
    assert.ok(logs.length >= 1, JSON.stringify(lines));
    assert.equal(logs[0].srv, "higashimatsushima-reiki-mcp");
    assert.equal(logs[0].status, 503);
    assert.match(String(logs[0].endpoint), /^\/api\//);
    for (const line of lines) assert.doesNotMatch(line, /DO-NOT-LOG|test-secret/);
  } finally {
    restore();
  }
});

test("SPEC §5.2/§3.3 unset AUTH_TOKEN logs auth_configuration_error and stays fail-closed (503)", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const { result, lines } = await withCapturedLogs(() =>
      worker.fetch(
        new Request("http://localhost/mcp", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(TOOLS_LIST),
        }),
        {}
      )
    );
    assert.equal(result.status, 503);
    const logs = parsedLogs(lines);
    assert.ok(
      logs.some((l) => l.event === "auth_configuration_error" && l.config === "AUTH_TOKEN"),
      JSON.stringify(logs)
    );
  } finally {
    restore();
  }
});

test("SPEC §5.2 missing OAUTH_KV on the OAuth fallback logs config_missing", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const { result, lines } = await withCapturedLogs(() =>
      worker.fetch(request("/mcp", TOOLS_LIST, "POST", { Authorization: "Bearer wrong-token" }), AUTH_ENV)
    );
    assert.equal(result.status, 401);
    const logs = parsedLogs(lines);
    assert.ok(logs.some((l) => l.event === "config_missing" && l.config === "OAUTH_KV"), JSON.stringify(logs));
  } finally {
    restore();
  }
});

test("SPEC §1 wrangler template is JSONC with no env IDs and complete secrets.required", () => {
  const template = JSON.parse(fs.readFileSync(path.join(WORKER_ROOT, "wrangler.jsonc"), "utf8"));
  assert.equal(template.compatibility_date, "2026-07-01");
  assert.equal(template.workers_dev, false);
  assert.equal(template.preview_urls, false);
  assert.deepEqual(template.observability, {
    enabled: true,
    logs: { invocation_logs: true, head_sampling_rate: 1 },
  });
  assert.deepEqual(template.secrets.required.sort(), ["AUTH_TOKEN", "OAUTH_PASSWORD"]);
  assert.equal("account_id" in template, false);
  assert.equal("kv_namespaces" in template, false);
  assert.equal("routes" in template, false);
  assert.equal(fs.existsSync(path.join(WORKER_ROOT, "wrangler.toml")), false);
});

test("SPEC §2.3 buildConfig injects account/KV/domain and fails loudly when missing", () => {
  const base = { name: "higashimatsushima-reiki-mcp" };
  const config = buildConfig(base, {
    CLOUDFLARE_ACCOUNT_ID: "acct",
    OAUTH_KV_ID: "kv",
    WORKER_DOMAIN: "example.test",
  });
  assert.equal(config.account_id, "acct");
  assert.deepEqual(config.kv_namespaces, [{ binding: "OAUTH_KV", id: "kv" }]);
  assert.deepEqual(config.routes, [{ pattern: "example.test", custom_domain: true }]);
  assert.throws(() => buildConfig(base, { OAUTH_KV_ID: "kv", WORKER_DOMAIN: "example.test" }), /CLOUDFLARE_ACCOUNT_ID/);
  assert.throws(() => buildConfig(base, { CLOUDFLARE_ACCOUNT_ID: "a", WORKER_DOMAIN: "example.test" }), /OAUTH_KV_ID/);
  assert.throws(() => buildConfig(base, { CLOUDFLARE_ACCOUNT_ID: "a", OAUTH_KV_ID: "kv" }), /WORKER_DOMAIN/);
});

test("SPEC §2 deploy workflow has no secrets-file AUTH_TOKEN and keeps the Pages index gate", () => {
  const deploy = fs.readFileSync(
    path.join(REPO_ROOT, ".github/workflows/deploy-worker.yml"),
    "utf8"
  );
  assert.doesNotMatch(deploy, /secrets\.AUTH_TOKEN/);
  assert.doesNotMatch(deploy, /--secrets-file/);
  assert.doesNotMatch(deploy, /\.secrets\b/);
  assert.match(deploy, /build-wrangler-config\.mjs/);
  assert.match(deploy, /vars\.OAUTH_KV_ID/);
  assert.match(deploy, /vars\.WORKER_DOMAIN/);
  assert.match(deploy, /secrets\.CLOUDFLARE_ACCOUNT_ID/);
  const indexGate = deploy.indexOf("Check published search index");
  const deployStep = deploy.indexOf("npx wrangler deploy");
  assert.ok(indexGate !== -1 && deployStep !== -1 && indexGate < deployStep, "Pages index gate must precede deploy");
});
