import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { SAMPLE_LAW, buildSearchRoutes, callTool, mockFetch, pagesJson, pagesRouter, toolText } from "./helpers.mjs";

const CORPUS_CHUNKS = [
  {
    i: 0,
    law_id: "r122RG00000031",
    title: "資格基準",
    label: "別表第1",
    kind: "appendix_table",
    weight: 5,
    text: "評価点600点、契約額500万円を基準とする。",
  },
  {
    i: 1,
    law_id: "r122RG00000032",
    title: "委託規程",
    label: "第3条",
    heading: "(随意契約)",
    kind: "article",
    weight: 1,
    text: "随意契約は600万円以下の額で締結できる。",
  },
  {
    i: 2,
    law_id: "r122RG00000033",
    title: "別条例",
    label: "第2条",
    kind: "article",
    text: "随意契約の相手方は公募する。",
  },
  {
    i: 3,
    law_id: "r122RG00000034",
    title: "両建条例",
    label: "第1条",
    kind: "article",
    text: "随意契約の方法は規則で定める。",
  },
  {
    i: 4,
    law_id: "r122RG00000034",
    title: "両建条例",
    label: "第2条",
    kind: "article",
    text: "600万円を超える契約は入札による。",
  },
  {
    i: 5,
    law_id: "r122RG00000486",
    title: "農業近代化資金利子補給補助金交付要綱",
    label: "第4条",
    heading: "(貸付条件)",
    kind: "article",
    text: "貸付対象者ごとの貸付金の合計の限度額 個人 1,800万円 法人 3,600万円",
  },
  {
    i: 6,
    law_id: "r122RG00000042",
    title: "委託規程",
    label: "別表第2(第5条関係)",
    kind: "appendix_table",
    weight: 3,
    content_status: "external_resource_only",
    resource: { label: "別表第2(第5条関係)", href: "honbun_2.rtf", image_url: "" },
    text: "別表第2(第5条関係)",
  },
  {
    i: 7,
    law_id: "r122RG00000042",
    title: "委託規程",
    label: "第3条",
    heading: "(随意契約)",
    kind: "article",
    weight: 1,
    text: "随意契約の手続は市長が定める。",
  },
  {
    i: 8,
    law_id: "r122RG00000041",
    title: "文書規程",
    label: "別表第4(第21条関係)",
    kind: "appendix_table",
    content_status: "external_resource_only",
    resource: { label: "別表第4(第21条関係)", href: "word/r122FG00002360.rtf", image_url: "" },
    text: "別表第4(第21条関係)",
  },
];

const CORPUS_ROUTES = buildSearchRoutes(CORPUS_CHUNKS, {
  "/api/laws/r122RG00000032.json": {
    id: "r122RG00000032",
    title: "委託規程",
    data_version: "fx",
    content_current_date: "令和8年6月26日",
    source_url: "https://example.invalid/r122RG00000032.html",
    articles: [{ label: "第3条", heading: "(随意契約)", text: "随意契約は600万円以下の額で締結できる。" }],
    appendix_tables: [],
    supplements: [],
  },
});

const SCOPE_LAW = {
  id: "r122RG00000070",
  title: "東松島市手数料徴収条例",
  data_version: "fx",
  content_current_date: "令和8年6月26日",
  source_url: "https://example.invalid/70.html",
  articles: [
    { label: "第1条", heading: "（趣旨）", text: "手数料は別表のとおりとする。" },
    { label: "第2条", heading: "（手数料）", text: "納税証明の手数料は300円とする。" },
  ],
  appendix_tables: ["別表第1(第3条関係)\n事務 手数料の名称 金額 納税証明 300円", "別表第2(第5条関係)"],
  supplements: ["附則\n公布の日から施行する。"],
  resources: [{ label: "様式第1号", kind: "form", href: "form1.rtf", image_url: "" }, { label: "別表第2(第2条関係)", kind: "appendix", href: "honbun_2.rtf", image_url: "" }],
  appendix_table_resource_index: [null, 1],
};

test("search_laws_by_content returns bounded chunk hits and skips chunk fetches on zero hits", async () => {
  const { impl, requested } = pagesRouter(CORPUS_ROUTES);
  const restore = mockFetch(impl);
  try {
    const payload = toolText(await callTool("search_laws_by_content", { query: "公募" }));
    assert.equal(payload.count, 1);
    assert.equal(payload.results[0].law_id, "r122RG00000033");
    assert.equal(payload.results[0].label, "第2条");
    assert.ok(payload.pages_fetches <= 40);
    assert.ok(requested.every((u) => u.includes("/api/search/")));
    assert.ok(!requested.some((u) => u.endsWith("/api/laws/index.json")));
  } finally {
    restore();
  }

  const zeroRouter = pagesRouter(buildSearchRoutes([]));
  const restoreZero = mockFetch(zeroRouter.impl);
  try {
    const empty = toolText(await callTool("search_laws_by_content", { query: "存在しない規定" }));
    assert.equal(empty.count, 0);
    assert.equal(empty.completeness, "complete");
    assert.ok(!zeroRouter.requested.some((u) => u.includes("chunks-")));
  } finally {
    restoreZero();
  }
});

test("search_laws_by_content caps results per law and lazily fetches only needed chunk shards", async () => {
  const manyChunks = Array.from({ length: 5 }, (_, idx) => ({
    i: idx,
    law_id: "r122RG00000010",
    title: "多条条例",
    label: `第${idx + 1}条`,
    kind: "article",
    text: `第${idx + 1}条 契約の審査を行う。`,
  }));
  const multiLawChunks = [
    { i: 0, law_id: "r122RG00000001", title: "第一", label: "第1条", kind: "article", weight: 5, text: "入札参加資格を定める。" },
    { i: 1, law_id: "r122RG00000002", title: "第二", label: "第1条", kind: "article", weight: 4, text: "入札参加資格の登録。" },
    { i: 2, law_id: "r122RG00000003", title: "第三", label: "第1条", kind: "article", weight: 3, text: "入札参加資格の審査。" },
    ...Array.from({ length: 498 }, (_, idx) => ({
      i: idx + 3,
      law_id: `r122RG9999${String(idx).padStart(4, "0")}`,
      title: "無関係",
      label: "第1条",
      kind: "article",
      text: "無関係な条文。",
    })),
    { i: 501, law_id: "r122RG00000004", title: "第四", label: "第1条", kind: "article", weight: 1, text: "入札参加資格の特例。" },
  ];

  const { impl: capImpl } = pagesRouter(buildSearchRoutes(manyChunks));
  const restoreCap = mockFetch(capImpl);
  try {
    const capped = toolText(await callTool("search_laws_by_content", { query: "契約", limit: 10 }));
    assert.equal(capped.count, 3);
    assert.equal(capped.skipped_per_law, 2);
    assert.equal(capped.truncated, true);
    assert.ok(capped.truncation_reasons.includes("max_results_per_law"));
    assert.equal(capped.completeness, "complete");
  } finally {
    restoreCap();
  }

  const { impl: lazyImpl, requested } = pagesRouter(buildSearchRoutes(multiLawChunks));
  const restoreLazy = mockFetch(lazyImpl);
  try {
    const res = toolText(await callTool("search_laws_by_content", { query: "入札参加資格", limit: 1 }));
    assert.equal(res.count, 1);
    assert.ok(requested.some((u) => u.endsWith("/chunks-000.json")));
    assert.ok(!requested.some((u) => u.endsWith("/chunks-001.json")));
  } finally {
    restoreLazy();
  }
});

test("search_laws_by_content rejects single-char queries and fails loudly on missing/stale/down index", async () => {
  const rSingle = mockFetch(pagesJson({}));
  try {
    const body = await callTool("search_laws_by_content", { query: "税" });
    assert.equal(body.error.code, -32602);
    assert.match(body.error.message, /at least 2/);
  } finally {
    rSingle();
  }

  for (const [status, pattern] of [
    [503, /Pages fetch failed: 503/],
    [404, /manifest/],
  ]) {
    const restore = mockFetch(async () => new Response("err", { status }));
    try {
      const body = await callTool("search_laws_by_content", { query: "随意契約" });
      assert.equal(body.result.isError, true);
      assert.match(body.result.content[0].text, pattern);
    } finally {
      restore();
    }
  }

  const staleRoutes = buildSearchRoutes(CORPUS_CHUNKS);
  for (const key of Object.keys(staleRoutes)) {
    if (key.includes("postings-")) staleRoutes[key] = { ...staleRoutes[key], data_version: "old" };
  }
  const restoreStale = mockFetch(pagesRouter(staleRoutes).impl);
  try {
    const body = await callTool("search_laws_by_content", { query: "随意契約" });
    assert.equal(body.result.isError, true);
    assert.match(body.result.content[0].text, /version mismatch/);
  } finally {
    restoreStale();
  }
});

test("search manifest format version 1 serves normally", async () => {
  const { impl, requested } = pagesRouter(CORPUS_ROUTES);
  const restore = mockFetch(impl);
  try {
    const payload = toolText(await callTool("search_laws_by_content", { query: "公募" }));
    assert.equal(payload.count, 1);
    assert.equal(payload.results[0].law_id, "r122RG00000033");
    assert.ok(requested.some((u) => u.includes("/api/search/manifest.json")));
    assert.ok(requested.some((u) => u.includes("postings-")));
  } finally {
    restore();
  }
});

test("search manifest format version 2 errors before fetching any shard", async () => {
  const routes = buildSearchRoutes(CORPUS_CHUNKS);
  routes["/api/search/manifest.json"] = { ...routes["/api/search/manifest.json"], version: 2 };
  const { impl, requested } = pagesRouter(routes);
  const restore = mockFetch(impl);
  try {
    const body = await callTool("search_laws_by_content", { query: "公募" });
    assert.equal(body.result.isError, true);
    const text = body.result.content[0].text;
    assert.match(text, /search index format version unsupported/);
    assert.match(text, /version=2/);
    assert.match(text, /supported versions=\[1\]/);
    assert.match(text, /Republish the search index with a supported builder/);
    assert.equal(requested.length, 1);
    assert.ok(requested.some((u) => u.includes("/api/search/manifest.json")));
    assert.ok(!requested.some((u) => u.includes("postings-")));
    assert.ok(!requested.some((u) => u.includes("chunks-")));
  } finally {
    restore();
  }
});

test("search manifest without a version errors the same way before fetching any shard", async () => {
  const routes = buildSearchRoutes(CORPUS_CHUNKS);
  const manifest = { ...routes["/api/search/manifest.json"] };
  delete manifest.version;
  routes["/api/search/manifest.json"] = manifest;
  const { impl, requested } = pagesRouter(routes);
  const restore = mockFetch(impl);
  try {
    const body = await callTool("search_laws_by_content", { query: "公募" });
    assert.equal(body.result.isError, true);
    const text = body.result.content[0].text;
    assert.match(text, /search index format version unsupported/);
    assert.match(text, /version=missing/);
    assert.match(text, /supported versions=\[1\]/);
    assert.match(text, /Republish the search index with a supported builder/);
    assert.equal(requested.length, 1);
    assert.ok(!requested.some((u) => u.includes("postings-")));
    assert.ok(!requested.some((u) => u.includes("chunks-")));
  } finally {
    restore();
  }
});

test("unsupported manifest version does not fail reiki_status or law_id-scoped search", async () => {
  const routes = buildSearchRoutes(
    CORPUS_CHUNKS,
    {
      "/api/meta.json": { data_version: "fx", law_count: 1 },
      "/api/health.json": { ok: true, law_count: 1, expected_count: 1, failure_count: 0 },
      "/api/laws/r122RG00000070.json": SCOPE_LAW,
    }
  );
  routes["/api/search/manifest.json"] = { ...routes["/api/search/manifest.json"], version: 2 };
  const { impl, requested } = pagesRouter(routes);
  const restore = mockFetch(impl);
  try {
    const status = toolText(await callTool("reiki_status", {}));
    assert.equal(status.search.published, true);
    assert.equal(status.search.version, 2);
    assert.equal(status.search.data_version, "fx");

    requested.length = 0;
    const scoped = toolText(await callTool("search_laws_by_content", { query: "手数料", law_id: "r122RG00000070", limit: 5 }));
    assert.ok(scoped.count > 0);
    assert.equal(scoped.pages_fetches, 1);
    assert.ok(!requested.some((u) => u.includes("/api/search/")));
  } finally {
    restore();
  }
});

test("exact verification blocks number-boundary false hits, ranks exact above approximate, and exposes counters", async () => {
  const { impl } = pagesRouter(CORPUS_ROUTES);
  const restore = mockFetch(impl);
  try {
    const exact = toolText(await callTool("search_laws_by_content", { query: "600万円", exact: true }));
    assert.deepEqual(exact.results.map((r) => r.law_id).sort(), ["r122RG00000032", "r122RG00000034"]);
    assert.ok(!exact.results.some((r) => r.law_id === "r122RG00000486"));
    assert.ok(!exact.results.some((r) => r.law_id === "r122RG00000031"));
    assert.ok(exact.filtered_out_exact >= 2);
    assert.equal(exact.completeness, "complete");

    const approx = toolText(await callTool("search_laws_by_content", { query: "600万円", exact: false, limit: 5 }));
    assert.equal(approx.exact, false);
    assert.equal(approx.results[0].match_type, "exact");
    const types = approx.results.map((row) => row.match_type);
    const lastExact = types.lastIndexOf("exact");
    const firstApprox = types.indexOf("approximate");
    assert.ok(firstApprox === -1 || firstApprox > lastExact, `exact must precede approximate: ${types}`);
    assert.equal(approx.results.find((r) => r.law_id === "r122RG00000031")?.match_type, "approximate");

    const noCommon = toolText(await callTool("search_laws_by_content", { query: "随意契約 600万円", scope: "chunk", operator: "AND" }));
    assert.deepEqual(noCommon.results.map((r) => r.law_id), ["r122RG00000032"]);
    assert.equal(noCommon.index_caps.pages_fetch_limit, 46);
    assert.equal(noCommon.index_caps.candidate_scan_limit, 300);
    assert.equal(noCommon.index_caps.snippet_window_chars, 280);

    const zeroAnd = toolText(await callTool("search_laws_by_content", { query: "公募 3600万円", operator: "AND", scope: "chunk" }));
    assert.equal(zeroAnd.count, 0);
    assert.equal(zeroAnd.completeness, "complete");
    assert.ok(zeroAnd.filtered_out_no_term + zeroAnd.filtered_out_exact >= 1);
    // Uncapped zero-hit AND still gets loosening advice.
    assert.match(zeroAnd.suggested_next, /drop a term/);
    assert.match(zeroAnd.suggested_next, /law_id/);
    assert.match(zeroAnd.suggested_next, /scope=law/);
  } finally {
    restore();
  }
});

test("scope and group_by combinations (law/AND, law/OR, chunk/group_by=law) and resource propagation", async () => {
  const { impl } = pagesRouter(CORPUS_ROUTES);
  const restore = mockFetch(impl);
  try {
    const lawAnd = toolText(await callTool("search_laws_by_content", { query: "随意契約 600万円", scope: "law", operator: "AND" }));
    assert.deepEqual(lawAnd.results.map((r) => r.law_id).sort(), ["r122RG00000032", "r122RG00000034"]);
    const twoProof = lawAnd.results.find((r) => r.law_id === "r122RG00000034");
    assert.equal(twoProof.matches.length, 2);
    assert.deepEqual(twoProof.matched_terms.sort(), ["600万円", "随意契約"]);
    assert.equal(lawAnd.group_by, "law");

    // scope=law must not ship the representative snippet twice: the
    // top-level snippet duplicates a matches[] entry byte-for-byte, so it
    // is omitted and the evidence lives only in matches[] (unit_id points
    // at the representative entry).
    assert.ok(!("snippet" in twoProof));
    assert.ok(twoProof.matches.some((m) => m.unit_id === twoProof.unit_id && m.snippet));

    const lawOr = toolText(await callTool("search_laws_by_content", { query: "随意契約 600万円", scope: "law", operator: "OR", limit: 20 }));
    const partialLaw = lawOr.results.find((r) => r.law_id === "r122RG00000033");
    assert.ok(partialLaw);
    assert.deepEqual(partialLaw.matched_terms, ["随意契約"]);
    assert.deepEqual(partialLaw.unmatched_terms, ["600万円"]);

    const chunkGroupedByLaw = toolText(
      await callTool("search_laws_by_content", { query: "随意契約 600万円", scope: "chunk", group_by: "law" })
    );
    assert.equal(chunkGroupedByLaw.scope, "chunk");
    assert.equal(chunkGroupedByLaw.group_by, "law");
    assert.deepEqual(chunkGroupedByLaw.results.map((r) => r.law_id), ["r122RG00000032"]);

    const appResource = toolText(await callTool("search_laws_by_content", { query: "別表第2 随意契約", scope: "law" }));
    assert.equal(appResource.count, 1);
    assert.equal(appResource.results[0].kind, "appendix_table");
    assert.equal(appResource.results[0].content_status, "external_resource_only");
    assert.equal(appResource.results[0].resource?.href, "honbun_2.rtf");
    assert.equal(appResource.results[0].matches.length, 2);
    assert.ok(
      !("snippet" in appResource.results[0]) ||
        !appResource.results[0].matches.some((m) => m.snippet === appResource.results[0].snippet)
    );

    for (const result of [...lawAnd.results, ...lawOr.results, ...appResource.results]) {
      assert.ok(Array.isArray(result.matches) && result.matches.length > 0);
      assert.ok(
        !("snippet" in result) || !result.matches.some((m) => m.snippet === result.snippet),
        `duplicated snippet for ${result.law_id}`
      );
      assert.ok(result.matches.some((m) => m.unit_id === result.unit_id && m.snippet));
    }

    const headingOnly = toolText(await callTool("search_laws_by_content", { query: "別表第4" }));
    assert.equal(headingOnly.results[0].snippet, "別表第4(第21条関係)");
    assert.equal(headingOnly.results[0].resource?.href, "word/r122FG00002360.rtf");
  } finally {
    restore();
  }
});

test("NFKC expansion, full-width digits, punctuation symbols, and label boundary preserve highlight offsets (#78/#99/#100)", async () => {
  const nfkcChunks = [
    { i: 0, law_id: "r122RG00000051", title: "記号規則", label: "第2条", kind: "article", text: "㍻元年の規定により、第2条 対象とする。" },
    { i: 1, law_id: "r122RG00000052", title: "交付要綱", label: "第7条", kind: "article", text: "交付額は６００万円とする。" },
    { i: 2, law_id: "r122RG00000053", title: "記号規則2", label: "第3条", kind: "article", text: "㈱東松島および⑴号は、⒈の例による。" },
    { i: 3, law_id: "r122RG00000054", title: "事務規程", label: "別表第1", kind: "appendix_table", text: "別表第10(第2条関係)" },
  ];
  const { impl } = pagesRouter(buildSearchRoutes(nfkcChunks));
  const restore = mockFetch(impl);
  try {
    const era = toolText(await callTool("search_laws_by_content", { query: "第2条" }));
    const [hl1] = era.results[0].highlights;
    assert.equal(era.results[0].snippet.slice(hl1.start, hl1.end), "第2条");

    const fw = toolText(await callTool("search_laws_by_content", { query: "600万円" }));
    const [hl2] = fw.results[0].highlights;
    assert.equal(fw.results[0].snippet.slice(hl2.start, hl2.end), "６００万円");

    for (const [query, expected] of [["㈱東松島", "㈱東松島"], ["株東松島", "㈱東松島"], ["⑴号", "⑴号"], ["1号", "⑴号"]]) {
      const sym = toolText(await callTool("search_laws_by_content", { query, exact: true }));
      assert.equal(sym.count, 1, query);
      const [hl] = sym.results[0].highlights;
      assert.equal(sym.results[0].snippet.slice(hl.start, hl.end), expected, query);
    }

    const labelBoundary = toolText(await callTool("search_laws_by_content", { query: "別表第10" }));
    assert.ok(labelBoundary.results[0].snippet.includes("別表第10(第2条関係)"));
    assert.ok(!labelBoundary.results[0].snippet.includes("別表第1 0"));
  } finally {
    restore();
  }
});

test("law_id scoped search searches only that ordinance, preserves resource/unit_id, and avoids duplicate labels", async () => {
  const { impl, requested } = pagesRouter({
    "/api/laws/r122RG00000070.json": SCOPE_LAW,
    "/api/laws/r122RG00000002.json": SAMPLE_LAW,
  });
  const restore = mockFetch(impl);
  try {
    const payload = toolText(await callTool("search_laws_by_content", { query: "手数料", law_id: "r122RG00000070", limit: 5 }));
    assert.ok(payload.count > 0);
    assert.equal(payload.pages_fetches, 1);
    assert.equal(payload.scope, "chunk");
    assert.equal(payload.group_by, "chunk");
    assert.equal(payload.content_current_date, "令和8年6月26日");
    assert.ok(payload.results.some((row) => row.kind === "appendix_table"));
    assert.ok(payload.results.some((row) => row.unit_id === "r122RG00000070#article-第2条"));
    assert.ok(!requested.some((url) => url.includes("/api/search/")));

    const scopedLaw = toolText(
      await callTool("search_laws_by_content", { query: "別表第2", law_id: "r122RG00000070", scope: "law" })
    );
    const row = scopedLaw.results[0];
    assert.equal(row.content_status, "external_resource_only");
    assert.equal(row.resource?.href, "honbun_2.rtf");
    assert.equal(row.matches[0].resource?.href, "honbun_2.rtf");
    // The law_id-scoped scope=law path de-duplicates the same way: no
    // top-level snippet byte-identical to a matches[] entry.
    assert.ok(!("snippet" in row) || !row.matches.some((m) => m.snippet === row.snippet));

    const headingDedup = toolText(await callTool("search_laws_by_content", { query: "別表第2", law_id: "r122RG00000002" }));
    const appRow = headingDedup.results.find((item) => item.kind === "appendix_table");
    assert.equal(appRow.snippet.match(/別表第2/g).length, 1);

    const unknown = toolText(await callTool("search_laws_by_content", { query: "手数料", law_id: "r999RG99999999" }));
    assert.equal(unknown.found, false);
    assert.equal(unknown.count, 0);
  } finally {
    restore();
  }
});

test("completeness becomes partial when candidate_scan_limit or pages_fetch_budget is reached", async () => {
  const scanChunks = Array.from({ length: 305 }, (_, i) => ({
    i,
    law_id: "r122RG00000001",
    title: "大量規定条例",
    label: `第${i + 1}条`,
    kind: "article",
    text: `第${i + 1}条 監査の実施基準に関する事項。`,
  }));
  const restoreScan = mockFetch(pagesRouter(buildSearchRoutes(scanChunks)).impl);
  try {
    const scanLimited = toolText(await callTool("search_laws_by_content", { query: "監査", limit: 10 }));
    assert.equal(scanLimited.candidates_examined, 300);
    assert.equal(scanLimited.completeness, "partial");
    assert.equal(scanLimited.truncated, true);
    assert.ok(scanLimited.truncation_reasons.includes("candidate_scan_limit"));
  } finally {
    restoreScan();
  }

  const budgetChunks = Array.from({ length: 50 }, (_, i) => ({
    i,
    law_id: `r122RG${String(i).padStart(8, "0")}`,
    title: `条例${i}`,
    label: "第1条",
    kind: "article",
    text: "随意契約の締結手続に関する規定。",
  }));
  const restoreBudget = mockFetch(pagesRouter(buildSearchRoutes(budgetChunks, {}, { chunkShardSize: 1 })).impl);
  try {
    const budgetLimited = toolText(
      await callTool("search_laws_by_content", { query: "随意契約 存在しない語", operator: "AND", scope: "chunk" })
    );
    assert.equal(budgetLimited.pages_fetches, 46);
    assert.equal(budgetLimited.completeness, "partial");
    assert.equal(budgetLimited.truncated, true);
    assert.ok(budgetLimited.truncation_reasons.includes("pages_fetch_budget"));
  } finally {
    restoreBudget();
  }
});

test("scope=law OR aggregates later-chunk terms, higher scores, and exact upgrades (#111)", async () => {
  const laterChunks = [
    {
      i: 0,
      law_id: "r122RG00000901",
      title: "契約規則",
      label: "第1条",
      kind: "article",
      weight: 1,
      text: "随意契約の締結手続を定める。60万点と1万円で計算する。",
    },
    {
      i: 1,
      law_id: "r122RG00000901",
      title: "契約規則",
      label: "別表第1",
      kind: "appendix_table",
      unit_index: 1,
      weight: 5,
      text: "要領に基づく限度額は600万円とする。",
    },
  ];
  const { impl } = pagesRouter(buildSearchRoutes(laterChunks, {}, { chunkShardSize: 1 }));
  const restore = mockFetch(impl);
  try {
    const orRes = toolText(
      await callTool("search_laws_by_content", {
        query: "随意契約 要領 600万円",
        operator: "OR",
        scope: "law",
        exact: false,
        limit: 10,
      })
    );
    assert.equal(orRes.count, 1);
    const hit = orRes.results[0];
    assert.deepEqual(hit.matched_terms.slice().sort(), ["600万円", "随意契約", "要領"].sort());
    assert.deepEqual(hit.unmatched_terms, []);
    assert.equal(hit.match_type, "exact");
    assert.equal(hit.matches.length, 3);
    const amountProof = hit.matches.find((m) => m.term === "600万円");
    assert.equal(amountProof.match_type, "exact");
    assert.equal(amountProof.unit_id, "r122RG00000901#appendix_table-1");
  } finally {
    restore();
  }
});

test("scope=chunk with group_by=law picks best single matching chunk per law without mixing terms (#111)", async () => {
  const splitChunks = [
    {
      i: 0,
      law_id: "r122RG00000902",
      title: "契約要綱",
      label: "第1条",
      kind: "article",
      weight: 1,
      text: "随意契約の基準を示す。",
    },
    {
      i: 1,
      law_id: "r122RG00000902",
      title: "契約要綱",
      label: "第2条",
      kind: "article",
      weight: 5,
      text: "要領により実施する。",
    },
  ];
  const { impl } = pagesRouter(buildSearchRoutes(splitChunks, {}, { chunkShardSize: 1 }));
  const restore = mockFetch(impl);
  try {
    const res = toolText(
      await callTool("search_laws_by_content", {
        query: "随意契約 要領",
        operator: "OR",
        scope: "chunk",
        group_by: "law",
        limit: 10,
      })
    );
    assert.equal(res.count, 1);
    assert.equal(res.truncated, false);
    assert.deepEqual(res.truncation_reasons, []);
    assert.equal(res.results[0].label, "第2条");
    assert.deepEqual(res.results[0].matched_terms, ["要領"]);
    assert.deepEqual(res.results[0].unmatched_terms, ["随意契約"]);
  } finally {
    restore();
  }
});

test("multi-term queries containing a single-character term are rejected with -32602 and zero fetches (#111)", async () => {
  const { impl, requested } = pagesRouter(CORPUS_ROUTES);
  const restore = mockFetch(impl);
  try {
    for (const badQuery of ["税 条例", "「税」 条例", "随意契約 税"]) {
      const body = await callTool("search_laws_by_content", { query: badQuery, operator: "AND" });
      assert.equal(body.error.code, -32602, badQuery);
      assert.match(body.error.message, /at least 2/, badQuery);
    }
    assert.equal(requested.length, 0);
  } finally {
    restore();
  }
});

test("law_id scoped search ranks exact above approximate and upgrades law-scope approximate hits (#111)", async () => {
  const rankLaw = {
    id: "r122RG00000903",
    title: "検証規則",
    data_version: "fx",
    content_current_date: "令和8年6月26日",
    source_url: "https://example.invalid/903.html",
    articles: [
      {
        label: "第1条",
        heading: "(近似)",
        text: "60万円と1万円と60万円と1万円と60万円と1万円と600点がある。",
      },
      {
        label: "第2条",
        heading: "(厳密)",
        text: "上限は600万円とする。",
      },
    ],
    appendix_tables: [],
    supplements: [],
  };
  const { impl } = pagesRouter({ "/api/laws/r122RG00000903.json": rankLaw });
  const restore = mockFetch(impl);
  try {
    const chunked = toolText(
      await callTool("search_laws_by_content", {
        query: "600万円",
        law_id: "r122RG00000903",
        scope: "chunk",
        exact: false,
      })
    );
    assert.equal(chunked.count, 2);
    assert.equal(chunked.results[0].label, "第2条");
    assert.equal(chunked.results[0].match_type, "exact");
    assert.equal(chunked.results[1].label, "第1条");
    assert.equal(chunked.results[1].match_type, "approximate");

    const lawScoped = toolText(
      await callTool("search_laws_by_content", {
        query: "600万円",
        law_id: "r122RG00000903",
        scope: "law",
        exact: false,
      })
    );
    assert.equal(lawScoped.count, 1);
    assert.equal(lawScoped.results[0].label, "第2条");
    assert.equal(lawScoped.results[0].match_type, "exact");
  } finally {
    restore();
  }
});


test("index posting cap is visible and makes completeness partial (#115)", async () => {
  const chunks = [
    { i: 0, law_id: "r122RG00000911", title: "上限検証条例", label: "第1条", kind: "article", text: "随意契約の手続を定める。" },
    { i: 1, law_id: "r122RG00000912", title: "上限検証規則", label: "第1条", kind: "article", text: "随意契約の基準を定める。" },
    { i: 2, law_id: "r122RG00000913", title: "参考条例", label: "第1条", kind: "article", text: "公募の手続を定める。" },
  ];
  const cappedRoutes = buildSearchRoutes(chunks, {}, { maxPostingsPerTerm: 2 });
  const restoreCapped = mockFetch(pagesRouter(cappedRoutes).impl);
  try {
    const capped = toolText(await callTool("search_laws_by_content", { query: "随意契約", limit: 10 }));
    assert.equal(capped.completeness, "partial");
    assert.equal(capped.index_cap_reached, true);
    assert.deepEqual(capped.capped_terms, ["随意契約"]);
    assert.match(capped.completeness_note, /max_postings_per_term=2/);
    assert.match(capped.completeness_note, /do not treat absence as corpus-wide proof/);
    assert.match(capped.suggested_next, /law_id/);
    assert.match(capped.suggested_next, /group_by=law/);

    // Capped zero-hit AND: completeness must not claim "complete" while the
    // note warns absence is not proof, and both advice shapes are present.
    const cappedZero = toolText(
      await callTool("search_laws_by_content", { query: "随意契約 公募", operator: "AND", scope: "chunk", limit: 10 })
    );
    assert.equal(cappedZero.count, 0);
    assert.equal(cappedZero.index_cap_reached, true);
    assert.equal(cappedZero.completeness, "partial");
    assert.match(cappedZero.suggested_next, /posting cap/);
    assert.match(cappedZero.suggested_next, /drop a term/);
    assert.match(cappedZero.suggested_next, /scope=law/);
  } finally {
    restoreCapped();
  }

  const openRoutes = buildSearchRoutes(chunks, {}, { maxPostingsPerTerm: 50 });
  const restoreOpen = mockFetch(pagesRouter(openRoutes).impl);
  try {
    const open = toolText(await callTool("search_laws_by_content", { query: "随意契約", limit: 10 }));
    assert.equal(open.completeness, "complete");
    assert.equal(open.index_cap_reached, false);
    assert.deepEqual(open.capped_terms, []);
    assert.match(open.completeness_note, /no queried term reached/);
    assert.ok(!("suggested_next" in open));
  } finally {
    restoreOpen();
  }

});

test("heading matches outrank higher-frequency body mentions in global search", async () => {
  const chunks = [
    // The governing provision: the term lives in the heading, mentioned once.
    { i: 0, law_id: "r122RG00000921", title: "財務検証規則", label: "第114条", kind: "article", heading: "(随意契約の範囲)", text: "市長は、次に掲げる場合に限り、随意契約によることができる。", weight: 1 },
    // An incidental mention repeated often, with a much higher posting score.
    { i: 1, law_id: "r122RG00000922", title: "雑則検証要綱", label: "第3条", kind: "article", heading: "(雑則)", text: "随意契約 随意契約 随意契約の取扱いは随意契約の例による。随意契約については別に定める。", weight: 5 },
  ];
  const routes = buildSearchRoutes(chunks);
  const restore = mockFetch(pagesRouter(routes).impl);
  try {
    const payload = toolText(await callTool("search_laws_by_content", { query: "随意契約", limit: 10 }));
    assert.equal(payload.count, 2);
    assert.equal(payload.results[0].law_id, "r122RG00000921");
    assert.equal(payload.results[0].heading_match, true);
    assert.equal(payload.results[1].law_id, "r122RG00000922");
    assert.equal(payload.results[1].heading_match, false);
    assert.ok(payload.results[1].score > payload.results[0].score, "the body hit must keep the higher raw score for this test to prove the tier");
  } finally {
    restore();
  }
});

test("heading matches outrank higher-frequency body mentions in law_id scoped search", async () => {
  const law = {
    id: "r122RG00000923",
    title: "財務検証規則",
    data_version: "fx",
    content_current_date: "令和8年6月26日",
    source_url: "https://example.invalid/923.html",
    articles: [
      {
        label: "第1条",
        heading: "（雑則）",
        paragraphs: [{ number: 1, text: "随意契約 随意契約 随意契約の取扱いは随意契約の例による。随意契約については別に定める。", items: [] }],
      },
      {
        label: "第2条",
        heading: "（随意契約の範囲）",
        paragraphs: [{ number: 1, text: "市長は、次に掲げる場合に限り、随意契約によることができる。", items: [] }],
      },
    ],
    appendix_tables: [],
    supplements: [],
  };
  const { impl } = pagesRouter({ "/api/laws/r122RG00000923.json": law });
  const restore = mockFetch(impl);
  try {
    const payload = toolText(await callTool("search_laws_by_content", { query: "随意契約", law_id: law.id, limit: 20 }));
    assert.equal(payload.count, 2);
    assert.equal(payload.results[0].label, "第2条");
    assert.equal(payload.results[0].heading_match, true);
    assert.equal(payload.results[1].label, "第1条");
    assert.equal(payload.results[1].heading_match, false);
    assert.ok(payload.results[1].score > payload.results[0].score, "the body hit must keep the higher raw score for this test to prove the tier");
  } finally {
    restore();
  }
});

test("heading match wins the per-law evidence slot in group_by=law and scope=law", async () => {
  const chunks = [
    // Same law: a high-score body-only chunk and a low-score heading chunk.
    { i: 0, law_id: "r122RG00000924", title: "財務検証規則", label: "第1条", kind: "article", heading: "(雑則)", text: "随意契約 随意契約 随意契約の取扱いは随意契約の例による。随意契約については別に定める。", weight: 5 },
    { i: 1, law_id: "r122RG00000924", title: "財務検証規則", label: "第2条", kind: "article", heading: "(随意契約の範囲)", text: "市長は、次に掲げる場合に限り、随意契約によることができる。", weight: 1 },
  ];
  const routes = buildSearchRoutes(chunks);
  const restore = mockFetch(pagesRouter(routes).impl);
  try {
    const grouped = toolText(await callTool("search_laws_by_content", { query: "随意契約", group_by: "law", limit: 10 }));
    assert.equal(grouped.count, 1);
    assert.equal(grouped.results[0].label, "第2条");
    assert.equal(grouped.results[0].heading_match, true);

    const lawScope = toolText(await callTool("search_laws_by_content", { query: "随意契約", scope: "law", limit: 10 }));
    assert.equal(lawScope.count, 1);
    assert.equal(lawScope.results[0].label, "第2条");
    assert.equal(lawScope.results[0].heading_match, true);
    assert.equal(lawScope.results[0].matches.length, 1);
    assert.equal(lawScope.results[0].matches[0].heading_match, true);
    assert.equal(lawScope.results[0].matches[0].label, "第2条");
  } finally {
    restore();
  }
});

test("law_id search reports that the global posting cap does not apply (#115)", async () => {
  const law = {
    id: "r122RG00000914",
    title: "単一例規検証条例",
    data_version: "fx",
    content_current_date: "令和8年6月26日",
    source_url: "https://example.invalid/914.html",
    articles: [{ label: "第1条", heading: "", text: "随意契約の手続を定める。", paragraphs: [] }],
    appendix_tables: [],
    supplements: [],
    appendix_styles: ["様式第1号(第1条関係)"],
    resources: [{ label: "様式第1号(第1条関係)", kind: "form", href: "word/form914.rtf", image_url: "" }],
  };
  const { impl } = pagesRouter({ "/api/laws/r122RG00000914.json": law });
  const restore = mockFetch(impl);
  try {
    const payload = toolText(await callTool("search_laws_by_content", { query: "様式第1号", law_id: law.id }));
    assert.equal(payload.index_cap_reached, false);
    assert.deepEqual(payload.capped_terms, []);
    assert.match(payload.completeness_note, /global bigram posting cap does not apply/);
    const styleHit = payload.results.find((row) => row.kind === "appendix_style");
    assert.ok(styleHit, JSON.stringify(payload.results));
    assert.equal(styleHit.unit_id, "r122RG00000914#appendix_style-1");
    assert.equal(styleHit.resource.href_url, "https://example.invalid/word/form914.rtf");
  } finally {
    restore();
  }
});

test("supplementary-plane phrases match by bigram and exact verification with unsplit highlights (#126)", async () => {
  const chunks = [
    { i: 0, law_id: "r122RG00000931", title: "地名規則", label: "第1条", kind: "article", text: "対象地域は𠮷町であることを定める。" },
    { i: 1, law_id: "r122RG00000932", title: "地名規則二", label: "第1条", kind: "article", text: "対象地域は𠮟文であることを定める。" },
    { i: 2, law_id: "r122RG00000933", title: "地名規則三", label: "第1条", kind: "article", text: "対象地域は𠮷町" },
  ];
  const { impl } = pagesRouter(buildSearchRoutes(chunks));
  const restore = mockFetch(impl);
  try {
    for (const [query, expectedLaws] of [
      ["𠮷町", ["r122RG00000931", "r122RG00000933"]],
      ["𠮟文", ["r122RG00000932"]],
    ]) {
      const payload = toolText(await callTool("search_laws_by_content", { query, exact: true }));
      assert.deepEqual(payload.results.map((r) => r.law_id).sort(), [...expectedLaws].sort(), query);
      for (const row of payload.results) {
        assert.equal(row.match_type, "exact", query);
        const [hl] = row.highlights;
        assert.equal(row.snippet.slice(hl.start, hl.end), query, `${query} highlight must not split a surrogate pair`);
        assert.equal(hl.end - hl.start, query.length, query);
      }
    }
  } finally {
    restore();
  }
});

test("law_id scoped supplementary phrases verify exactly, including at the end of the text (#126)", async () => {
  const law = {
    id: "r122RG00000934",
    title: "地名条例",
    data_version: "fx",
    content_current_date: "令和8年6月26日",
    source_url: "https://example.invalid/934.html",
    articles: [
      { label: "第1条", heading: "", text: "住所は𠮷町の𠮟文である。" },
      { label: "第2条", heading: "", text: "対象は𠮷町" },
    ],
    appendix_tables: [],
    supplements: [],
  };
  const { impl } = pagesRouter({ "/api/laws/r122RG00000934.json": law });
  const restore = mockFetch(impl);
  try {
    const mid = toolText(await callTool("search_laws_by_content", { query: "𠮟文", law_id: law.id, exact: true }));
    assert.equal(mid.count, 1);
    assert.equal(mid.results[0].label, "第1条");
    const [hlMid] = mid.results[0].highlights;
    assert.equal(mid.results[0].snippet.slice(hlMid.start, hlMid.end), "𠮟文");

    const tail = toolText(await callTool("search_laws_by_content", { query: "𠮷町", law_id: law.id, exact: true }));
    assert.deepEqual(tail.results.map((r) => r.label).sort(), ["第1条", "第2条"]);
    for (const row of tail.results) {
      const [hl] = row.highlights;
      assert.equal(row.snippet.slice(hl.start, hl.end), "𠮷町", row.label);
    }
  } finally {
    restore();
  }
});

test("shared unicode bigram fixture agrees with Python text_bigrams and finds every input (#126)", async () => {
  const fixture = JSON.parse(readFileSync(new URL("./fixtures/unicode-bigrams.json", import.meta.url), "utf8"));
  const localBigrams = (value) => {
    const compact = String(value || "").normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    const chars = Array.from(compact);
    if (chars.length < 2) return chars.length ? [compact] : [];
    const out = [];
    for (let i = 0; i < chars.length - 1; i += 1) out.push(chars[i] + chars[i + 1]);
    return out;
  };
  for (const { input, expected_bigrams: expected } of fixture.cases) {
    assert.deepEqual(localBigrams(input), expected, input);
  }

  const searchableCases = fixture.cases.filter(({ input }) => Array.from(input).length >= 2);
  const lawIdFor = (idx) => `r122RG${String(940 + idx).padStart(8, "0")}`;
  const chunks = searchableCases.map(({ input }, idx) => ({
    i: idx,
    law_id: lawIdFor(idx),
    title: "共通fixture規則",
    label: "第9条",
    kind: "article",
    text: `${input}に関する規定を定める。`,
  }));
  const { impl } = pagesRouter(buildSearchRoutes(chunks));
  const restore = mockFetch(impl);
  try {
    for (const [idx, { input }] of searchableCases.entries()) {
      const payload = toolText(await callTool("search_laws_by_content", { query: input, exact: true }));
      const row = payload.results.find((r) => r.law_id === lawIdFor(idx));
      assert.ok(row, `${input}: expected a hit in ${lawIdFor(idx)}, got ${JSON.stringify(payload.results.map((r) => r.law_id))}`);
      const hl = row.highlights.find((h) => h.term === input);
      assert.ok(hl, `${input}: no highlight for its own term`);
      assert.equal(row.snippet.slice(hl.start, hl.end), input, input);
    }
  } finally {
    restore();
  }
});

test("a supplementary digit neighbouring the term still counts as glued to a larger number (#126)", async () => {
  const chunks = [
    { i: 0, law_id: "r122RG00000942", title: "金額規則", label: "第1条", kind: "article", text: "金額は𝟏600万円とする。" },
    { i: 1, law_id: "r122RG00000943", title: "金額規則二", label: "第1条", kind: "article", text: "金額は600万円とする。" },
    { i: 2, law_id: "r122RG00000944", title: "金額規則三", label: "第1条", kind: "article", text: "金額は600𝟏万円とする。" },
  ];
  const { impl } = pagesRouter(buildSearchRoutes(chunks));
  const restore = mockFetch(impl);
  try {
    const amount = toolText(await callTool("search_laws_by_content", { query: "600万円", exact: true }));
    assert.deepEqual(amount.results.map((r) => r.law_id), ["r122RG00000943"]);
    const bare = toolText(await callTool("search_laws_by_content", { query: "600", exact: true }));
    assert.deepEqual(bare.results.map((r) => r.law_id), ["r122RG00000943"]);
  } finally {
    restore();
  }
});
