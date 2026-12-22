import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { AUTH_ENV, mockFetch, pagesJson, request } from "./helpers.mjs";

test("notifications return 202 with empty body and do not execute tools", async () => {
  let called = false;
  const restore = mockFetch(async () => {
    called = true;
    return new Response("{}", { status: 200 });
  });
  try {
    const notifications = [
      { jsonrpc: "2.0", method: "ping" },
      { jsonrpc: "2.0", method: "initialize" },
      { jsonrpc: "2.0", method: "tools/list" },
      { jsonrpc: "2.0", method: "notifications/initialized" },
      { jsonrpc: "2.0", method: "tools/call", params: { name: "reiki_status", arguments: {} } },
    ];
    for (const message of notifications) {
      const res = await worker.fetch(request("/mcp", message), AUTH_ENV);
      assert.equal(res.status, 202, JSON.stringify(message));
      assert.equal(await res.text(), "");
    }
    assert.equal(called, false);
  } finally {
    restore();
  }
});

test("mixed batch returns only non-notification responses and rejects empty batch", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const mixed = await worker.fetch(
      request("/mcp", [
        { jsonrpc: "1.0", method: "ping" },
        { jsonrpc: "2.0", method: "ping" },
        { jsonrpc: "2.0", id: 11, method: "ping" },
      ]),
      AUTH_ENV
    );
    assert.equal(mixed.status, 200);
    const body = await mixed.json();
    assert.equal(body.length, 2);
    assert.equal(body[0].error.code, -32600);
    assert.deepEqual(body[1], { jsonrpc: "2.0", id: 11, result: {} });

    const empty = await worker.fetch(request("/mcp", []), AUTH_ENV);
    const emptyBody = await empty.json();
    assert.equal(emptyBody.error.code, -32600);
    assert.equal(emptyBody.id, null);
  } finally {
    restore();
  }
});

test("invalid JSON-RPC envelopes and bad id types return -32600 with id null and no execution", async () => {
  let called = false;
  const restore = mockFetch(async () => {
    called = true;
    return new Response("{}", { status: 200 });
  });
  try {
    const validIdInvalid = await worker.fetch(request("/mcp", { id: 5, method: "ping" }), AUTH_ENV);
    const validIdBody = await validIdInvalid.json();
    assert.equal(validIdBody.error.code, -32600);
    assert.equal(validIdBody.id, 5);

    const badEnvelopes = [
      { jsonrpc: "1.0", method: "ping" },
      {},
      { jsonrpc: "2.0", id: true, method: "tools/call", params: { name: "reiki_status", arguments: {} } },
      { jsonrpc: "2.0", id: [], method: "tools/call", params: { name: "reiki_status", arguments: {} } },
      { jsonrpc: "2.0", id: {}, method: "tools/call", params: { name: "reiki_status", arguments: {} } },
    ];
    for (const badId of [true, [], {}]) {
      for (const malformed of [
        { jsonrpc: "1.0", method: "ping" },
        { jsonrpc: "2.0", method: 42 },
        { jsonrpc: "2.0", method: "" },
        { method: "ping" },
      ]) {
        badEnvelopes.push({ ...malformed, id: badId });
      }
    }
    for (const envelope of badEnvelopes) {
      const res = await worker.fetch(request("/mcp", envelope), AUTH_ENV);
      const body = await res.json();
      assert.equal(body.error.code, -32600, JSON.stringify(envelope));
      assert.equal(body.id, null, JSON.stringify(envelope));
    }
    assert.equal(called, false);
  } finally {
    restore();
  }
});

test("valid ids echo on ping and malformed envelope with valid id echoes id", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    for (const goodId of ["req-1", 42, null]) {
      const res = await worker.fetch(request("/mcp", { jsonrpc: "2.0", id: goodId, method: "ping" }), AUTH_ENV);
      assert.deepEqual(await res.json(), { jsonrpc: "2.0", id: goodId, result: {} });
    }
    const malformed = await worker.fetch(request("/mcp", { jsonrpc: "1.0", id: "keep-me", method: "ping" }), AUTH_ENV);
    const body = await malformed.json();
    assert.equal(body.error.code, -32600);
    assert.equal(body.id, "keep-me");
  } finally {
    restore();
  }
});

test("parse error returns -32700 with HTTP 400", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const res = await worker.fetch(request("/mcp", "{not json"), AUTH_ENV);
    assert.equal(res.status, 400);
    assert.equal((await res.json()).error.code, -32700);
  } finally {
    restore();
  }
});

test("initialize returns protocol version and server info", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const res = await worker.fetch(request("/mcp", { jsonrpc: "2.0", id: "init-1", method: "initialize", params: {} }), AUTH_ENV);
    const body = await res.json();
    assert.equal(body.id, "init-1");
    assert.equal(body.result.protocolVersion, "2024-11-05");
    assert.equal(body.result.serverInfo.name, "higashimatsushima-reiki-mcp");
    assert.ok(body.result.capabilities.tools);
  } finally {
    restore();
  }
});

test("invalid tools/call params and unknown tools return -32602", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const cases = [
      undefined,
      { name: 42, arguments: {} },
      { name: "reiki_status", arguments: [] },
      { name: "reiki_status", arguments: null },
      { name: "nope", arguments: {} },
      { name: "search_laws_by_title", arguments: {} },
      { name: "get_law", arguments: { law_id: "../bad" } },
    ];
    for (const [idx, params] of cases.entries()) {
      const msg = { jsonrpc: "2.0", id: idx + 1, method: "tools/call" };
      if (params !== undefined) msg.params = params;
      const body = await (await worker.fetch(request("/mcp", msg), AUTH_ENV)).json();
      assert.equal(body.error.code, -32602, JSON.stringify(params));
    }
  } finally {
    restore();
  }
});

test("Pages failure in tools/call is a tool execution error", async () => {
  const restore = mockFetch(async () => new Response("down", { status: 503 }));
  try {
    const res = await worker.fetch(
      request("/mcp", { jsonrpc: "2.0", id: 4, method: "tools/call", params: { name: "reiki_status", arguments: {} } }),
      AUTH_ENV
    );
    const body = await res.json();
    assert.equal(body.error, undefined);
    assert.equal(body.result.isError, true);
    assert.match(body.result.content[0].text, /Pages fetch failed: 503/);
  } finally {
    restore();
  }
});

test("AUTH_TOKEN enforces Bearer auth on POST /mcp while keeping GET/live/health open", async () => {
  const restore = mockFetch(pagesJson({ ok: true, law_count: 7, expected_count: 7, failure_count: 0 }));
  try {
    const env = { AUTH_TOKEN: "test-secret" };
    const payload = { jsonrpc: "2.0", id: 1, method: "tools/list" };

    // Raw Requests: helpers.request() now sends a valid Bearer by default, so
    // the missing-header case must be built without it to stay missing.
    for (const headers of [{}, { Authorization: "Bearer wrong-token" }, { Authorization: "wrong-token" }]) {
      const res = await worker.fetch(
        new Request("http://localhost/mcp", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...headers },
          body: JSON.stringify(payload),
        }),
        env
      );
      assert.equal(res.status, 401, JSON.stringify(headers));
      assert.equal((await res.json()).error.code, -32001);
    }

    for (const scheme of ["Bearer", "bearer", "BEARER"]) {
      const res = await worker.fetch(request("/mcp", payload, "POST", { Authorization: `${scheme} test-secret` }), env);
      assert.equal(res.status, 200, scheme);
      const body = await res.json();
      assert.deepEqual(body.result.tools.map((t) => t.name), [
        "reiki_status",
        "search_laws_by_title",
        "search_laws_by_content",
        "get_law",
        "get_article",
        "get_toc",
        "get_unit",
      ]);
    }

    // SPEC §3.2: the raw token (no Bearer prefix) is accepted too.
    const raw = await worker.fetch(
      new Request("http://localhost/mcp", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "test-secret" },
        body: JSON.stringify(payload),
      }),
      env
    );
    assert.equal(raw.status, 200, "raw token without Bearer prefix");

    for (const path of ["/live", "/mcp", "/health"]) {
      const res = await worker.fetch(new Request(`http://localhost${path}`), env);
      assert.equal(res.status, 200, path);
    }
  } finally {
    restore();
  }
});

test("POST /mcp fails closed with no OAUTH_KV and no AUTH_TOKEN (SPEC §3.3)", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const payload = { jsonrpc: "2.0", id: 1, method: "tools/list" };
    // No OAUTH_KV binding and no AUTH_TOKEN secret: oauthFetch falls back to
    // the legacy handler, which must refuse instead of serving tools/list.
    // Raw Requests (not helpers.request) so no Authorization header sneaks in;
    // an empty-string token counts as unset configuration, not as a secret.
    for (const [env, headers] of [
      [{}, {}],
      [{}, { Authorization: "Bearer anything" }],
      [{ AUTH_TOKEN: "" }, {}],
    ]) {
      const res = await worker.fetch(
        new Request("http://localhost/mcp", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...headers },
          body: JSON.stringify(payload),
        }),
        env
      );
      assert.equal(res.status, 503, JSON.stringify({ env, headers }));
      const body = await res.json();
      assert.equal(body.result, undefined);
      assert.equal(body.error.code, -32001);
    }
    // The public surfaces stay open on the same tokenless env.
    for (const path of ["/live", "/mcp"]) {
      const res = await worker.fetch(new Request(`http://localhost${path}`), {});
      assert.equal(res.status, 200, path);
    }
  } finally {
    restore();
  }
});

test("live returns 200 without touching Pages", async () => {
  let called = false;
  const restore = mockFetch(async () => {
    called = true;
    return new Response("down", { status: 503 });
  });
  try {
    const res = await worker.fetch(new Request("http://localhost/live"), {});
    assert.equal(res.status, 200);
    assert.equal((await res.json()).ok, true);
    assert.equal(called, false);
  } finally {
    restore();
  }
});

test("health returns 200 when healthy and 503 on failure states", async () => {
  const healthy = mockFetch(pagesJson({ ok: true, law_count: 1192, expected_count: 1192, failure_count: 0, data_version: "v1" }));
  try {
    const res = await worker.fetch(new Request("http://localhost/health"), {});
    assert.equal(res.status, 200);
    assert.equal((await res.json()).ok, true);
  } finally {
    healthy();
  }

  const unhealthyResponses = [
    async () => new Response("down", { status: 503 }),
    async () => new Response("not json", { status: 200, headers: { "Content-Type": "application/json" } }),
    pagesJson({ ok: false, law_count: 10, expected_count: 10, failure_count: 0 }),
    pagesJson({ ok: true, law_count: 5, selected_count: 5, failure_count: 0 }),
    pagesJson({ ok: true, law_count: 5, expected_count: 1192, selected_count: 5, failure_count: 0 }),
    pagesJson({ ok: true, law_count: 10, expected_count: 10, failure_count: 1 }),
  ];
  for (const [idx, responder] of unhealthyResponses.entries()) {
    const restore = mockFetch(responder);
    try {
      const res = await worker.fetch(new Request("http://localhost/health"), {});
      assert.equal(res.status, 503, `case ${idx}`);
      assert.equal((await res.json()).ok, false, `case ${idx}`);
    } finally {
      restore();
    }
  }
});

test("tools/list exposes complete input schemas for all 7 tools", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const res = await worker.fetch(request("/mcp", { jsonrpc: "2.0", id: "tl-1", method: "tools/list" }), AUTH_ENV);
    assert.equal(res.status, 200);
    const body = await res.json();
    const tools = body.result?.tools || [];
    assert.equal(tools.length, 7);
    for (const tool of tools) {
      assert.equal(typeof tool.name, "string");
      assert.ok(tool.description && tool.description.length > 10, `${tool.name} needs a description`);
      assert.equal(tool.inputSchema?.type, "object", tool.name);
      assert.equal(tool.inputSchema?.additionalProperties, false, tool.name);
      assert.deepEqual(
        tool.annotations,
        { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
        `${tool.name} must declare read-only MCP annotations`
      );
      const props = Object.keys(tool.inputSchema?.properties || {});
      for (const req of tool.inputSchema?.required || []) {
        assert.ok(props.includes(req), `${tool.name} required key ${req} missing from properties`);
      }
    }
  } finally {
    restore();
  }
});

test("HTTP routing handles OPTIONS preflight, discovery JSON, 405, and 404", async () => {
  const restore = mockFetch(pagesJson({}));
  try {
    const preflight = await worker.fetch(new Request("http://localhost/mcp", { method: "OPTIONS" }), {});
    assert.equal(preflight.status, 204);
    assert.equal(preflight.headers.get("Access-Control-Allow-Origin"), "*");

    const root = await worker.fetch(new Request("http://localhost/"), {});
    assert.equal(root.status, 200);
    const rootJson = await root.json();
    assert.deepEqual(rootJson, {
      server: "higashimatsushima-reiki-mcp",
      version: "0.2.0",
      status: "ok",
      transport: "streamable-http (stateless)",
      endpoint: "POST /mcp",
    });

    const mcpGet = await worker.fetch(new Request("http://localhost/mcp"), {});
    assert.equal(mcpGet.status, 200);
    assert.equal((await mcpGet.json()).tools.length, 7);

    const methodNotAllowed = await worker.fetch(new Request("http://localhost/mcp", { method: "PUT" }), {});
    assert.equal(methodNotAllowed.status, 405);

    const notFound = await worker.fetch(new Request("http://localhost/nonexistent"), {});
    assert.equal(notFound.status, 404);
  } finally {
    restore();
  }
});
