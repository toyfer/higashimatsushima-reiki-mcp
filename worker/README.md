## Higashimatsushima ordinance MCP Worker

This Worker wraps the GitHub Pages static API and exposes it as a stateless MCP endpoint. For the project overview, recommended LLM query flow, and roadmap, see [`README.md`](../README.md) and [`docs/roadmap-and-llm-ux.md`](../docs/roadmap-and-llm-ux.md). It holds no database and no copy of the ordinance bodies. Every tool call reads the published JSON on GitHub Pages, so the city site remains the primary source and GitHub Pages remains the published copy.

| Endpoint | Purpose |
|---|---|
| `GET /` | Status JSON: `{server, version, status: "ok", transport, endpoint: "POST /mcp"}` |
| `GET /health` | Readiness: Worker plus published API. `ok: false` with HTTP 503 when Pages cannot be fetched or the published API reports failures |
| `GET /live` | Liveness only. Always HTTP 200 with `ok: true`; does not fetch Pages |
| `GET /mcp` | Human-readable endpoint description |
| `POST /mcp` | Stateless JSON-RPC for MCP clients |
| `GET /authorize` | OAuth consent page (password-gated, see Authentication) |
| `POST /token` | OAuth token endpoint (authorization_code / refresh_token, PKCE S256) |
| `POST /register` | OAuth dynamic client registration |
| `GET /.well-known/oauth-authorization-server` | OAuth authorization server metadata |
| `GET /.well-known/oauth-protected-resource/mcp` | OAuth protected resource metadata |

## Authentication

`POST /mcp` accepts two credentials:

- **Static Bearer token** (`AUTH_TOKEN` secret): the original scheme, still used by Muse. The token is accepted with or without the `Bearer ` prefix (prefix match is case-insensitive); the comparison is timing-safe.
- **OAuth 2.1 access token**: for clients that cannot carry a static token, such as ChatGPT. Any other `POST /mcp` request is handed to `@cloudflare/workers-oauth-provider`, which validates the access token (stored in the `OAUTH_KV` namespace) and returns a `401` with a `WWW-Authenticate` challenge when there is none. The authorization flow is: discovery via the well-known metadata above, dynamic client registration at `/register`, a password-gated consent page at `/authorize`, and code exchange at `/token` (PKCE S256; scopes `mcp` and `offline_access`).

The consent page asks for the `OAUTH_PASSWORD` secret (same value as the other toys-master MCP servers). If `OAUTH_PASSWORD` is unset, `/authorize` refuses with HTTP 503 and no tokens can be issued; the static Bearer path is unaffected. Consent always grants the `mcp` scope (`offline_access` only when requested), and the handler itself rejects OAuth tokens that do not carry `mcp` with `403 insufficient_scope`. The public endpoints (`GET /`, `/live`, `/health`, `GET /mcp`) stay unauthenticated, as before.

### Registering in ChatGPT

1. In ChatGPT (web), open **Plugins** → **Add** → **Add custom MCP server**.
2. Set the server URL to `https://higashimatsushima-reiki-mcp.toys-master.dev/mcp` and authentication to **OAuth**, then create it.
3. When prompted to log in, ChatGPT redirects to this Worker's `/authorize` page; enter the `OAUTH_PASSWORD` value and approve. ChatGPT then receives tokens and can call the tools (all read-only).

## Tools

| Tool | Arguments | Reads |
|---|---|---|
| `reiki_status` | none | `api/meta.json`, `api/health.json`, `api/search/manifest.json` |
| `search_laws_by_title` | `query`, optional `limit` | `api/search/title-index.json` |
| `search_laws_by_content` | `query`, optional `limit`, `law_id`, `operator`, `scope`, `group_by`, `exact`, `snippet_chars` | `api/search/manifest.json`, `postings-*.json`, `chunks-*.json`; with `law_id`, `api/laws/{law_id}.json` |
| `get_law` | `law_id` | `api/laws/{law_id}.json` |
| `get_article` | `law_id`, `article_label`, optional `paragraph`, optional `item`, optional `include_plain_text` | `api/laws/{law_id}.json` |
| `get_toc` | `law_id`, optional `offset`, optional `limit` | `api/laws/{law_id}.json` |
| `get_unit` | `law_id`, `kind`, `n` | `api/laws/{law_id}.json` |

Law IDs must match `^r\d+RG\d+$`, for example `r122RG00000002`. Upper and lower case are accepted and normalised to the published spelling (`R122rg00000002` becomes `r122RG00000002`). Invalid IDs are rejected before any fetch, so the endpoint cannot be used to probe arbitrary paths on the Pages host. A well-formed ID that has no published file returns `found: false` with `reason: "not_found"`, which is distinct from a Pages 5xx or network failure (those surface as `isError: true`).

## Tool behaviour worth knowing

`search_laws_by_title` reads the small title index and returns summaries only (`id`, `title`, `ordinance_number`, `classification`, `enacted_date`, `article_count`, `source_url`). It never returns ordinance bodies, so a `limit=50` query stays small. Use `get_law` for the body.

`search_laws_by_content` runs in two stages. The bigram TF-IDF postings generate candidates, then each candidate chunk is verified against its full text, which is published in the chunk shard as `text`. Verification matters: `600万円` is `60` + `00` + `0万` + `万円`, and a chunk containing `600点` and `500万円` holds all four bigrams without containing `600万円`. With `exact: true` (the default) such a chunk is rejected and counted in `filtered_out_exact`.

| Argument | Values | Meaning |
|---|---|---|
| `query` | string | Space-separated terms, each at least 2 searchable characters |
| `limit` | 1-50 | Displayed results, default 10 |
| `law_id` | law ID | Restrict to one ordinance (reads only that JSON, one fetch) |
| `operator` | `AND` (default) / `OR` | How terms combine |
| `scope` | `chunk` (default) / `law` | `chunk`: every term must appear in the same chunk. `law`: every term must appear somewhere in the same ordinance |
| `group_by` | `chunk` / `law` | Collapse results per ordinance; `law` whenever `scope=law` |
| `exact` | `true` (default) / `false` | `false` keeps bigram-only hits and labels them `approximate` |
| `snippet_chars` | 80-800 | Snippet window size around the match (default 280) |

Each result carries `match_type` (`exact` / `approximate`), `matched_terms`, `unmatched_terms`, a query-aware `snippet` with `highlights: [{term, start, end, match_type}]` (offsets are relative to `snippet`), and `unit_id` when a result maps to an appendix table or supplement. In `scope=law` each result also has `matches[]`, one evidence entry per matched term with its own label, snippet and highlights.

Every global response reports `completeness` (`complete` / `partial`) plus `candidates`, `candidates_examined`, `filtered_out_no_term`, `filtered_out_exact`, `skipped_per_law`, `truncation_reasons` and `index_caps`. Here `partial` means only that this call reached a fetch, candidate-scan, or posting-shard budget, so a zero-result answer with `completeness: partial` is not proof the corpus lacks the phrase. The prebuilt index has a separate cap: at most 50 postings per bigram term and 3 per law per term. When any queried term reaches that cap, the response sets `index_cap_reached: true`, lists the original query strings in `capped_terms`, and explains the distinction in `completeness_note`; `completeness: complete` therefore must not be read as corpus-wide proof when `index_cap_reached` is true. In that case the response also carries `suggested_next`, recommending a `law_id`-scoped retry, a higher `limit`, or `group_by=law`, because a capped global ranking can bury the ordinance that actually governs the term. Within a `match_type` tier, results whose article heading contains a query term (`heading_match: true`) rank above body-only mentions regardless of score, so a definitional provision is not buried under incidental frequent mentions; `score` itself is normalized per call and is not comparable across calls. A `law_id` search reads the full law JSON instead, so it reports `index_cap_reached: false` and states that the global posting cap does not apply.

`scope=law` aggregates the candidates the call actually examined. With the default budgets that is complete for most queries, but when `completeness` is `partial` treat law-level absence as unproven.

All seven tools declare MCP annotations `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, and `openWorldHint: false`, because they only read the closed published Higashimatsushima corpus.

`get_article` returns the whole article by default and always carries `source_url`. Its label is normalized before lookup: full-width digits, a bare number such as `1`, branch forms such as `36の3の2` or `第36条-3-2`, and kanji numerals such as `第二十三条` are accepted; a normalized match echoes the requested spelling as `requested_article_label`. `paragraph=2` narrows the returned article to that paragraph, and `item=2` (which requires `paragraph`) narrows it to that item; the response keeps the same `articles[]` shape and marks the selection with a top-level `selected: {paragraph, item}` field. Missing paragraphs or items return `found: false` with `articles: []` plus `available_paragraphs` or `available_items` instead of the full ordinance. For a missing article, `available_labels` is complete up to 20 labels; larger ordinances return a compact head/tail summary with `available_labels_truncated`, `available_label_count`, and a hint to use `get_toc`. The joined article `text` field only duplicates the structured `paragraphs`, so it is omitted by default (`include_plain_text: false`); set `include_plain_text: true` to include it. Articles without structured paragraphs always keep their `text`.

Search-result and unit `resource` objects preserve the published relative `href` and `image_url` and also carry resolved `href_url` and `image_full_url`, resolved against the ordinance `source_url`.

`get_toc` lists `source_url`, article labels and headings with `offset` / `limit`, plus `supplement_count`, `appendix_table_count`, `appendix_style_count`, and their labels. Supplement labels carry the amendment date and ordinance number where the supplement states them (for example `附則24（令和7年12月4日規則第59号）`), and a `history` array lists every amendment as `{date, number}`, so the amendment trail is browsable without fetching each supplement with `get_unit`. Its `resources` use the same relative-plus-resolved URL shape described above. It also reports whether the ordinance carries body text at all: `has_body_text`, `body_text_chars`, `preamble_count` (preambles after dropping the title, number and date placeholders) and `body_text_preview` (the first 120 characters). A 要綱 or ガイドライン with `article_count: 0` therefore looks different from an empty ordinance, and `get_law` is the call that returns the text. Sections the city marks as deleted are listed separately in `deleted_headings`, because they keep a heading but have no body to return. Each article's `chapter` / `section` comes from the body headings the parser assigns, not from the page table of contents, and a section keeps its parent chapter. `get_unit` returns one appendix table (`kind=appendix_table`, aliases `beppyo` / `table`), one supplement (`kind=supplement`, alias `suppl`), or one appendix style/form (`kind=appendix_style`, aliases `style` / `form`) with a 1-based `n`, each with a stable `unit_id` such as `r122RG00000070#appendix_table-1` or `#appendix_style-1`. A heading-only style follows the matching form resource and reports `external_resource_only`, just like a heading-only appendix table. Single-ordinance content search also includes appendix styles as searchable units.

An appendix table or style also reports `content_status` and, when the published body is only its heading, the external document as `resource` (`label`, `href`, `href_url`, `image_url`, `image_full_url`). `content_status: external_resource_only` means the text lives in that RTF or PNG; `complete` means the body is in the response. The pairing follows `appendix_table_resource_index`, so table n is never matched to `resources[n - 1]`. When the mapping is absent, as in JSON published before the parser fix, the lookup falls back to the positional entry rather than returning `null` for every table.

Only the currently published version is served. `asof` is accepted by the schema so the request is understood, but it is rejected with `-32602` rather than silently returning today's text as if it were historical. Read `reiki_status` or any law response for `content_current_date` and `data_version`.

## Index versions

Before touching a posting or chunk shard, the Worker reads `manifest.json` and compares each shard's `data_version` with the manifest. A shard that disagrees is refetched with a version query (`?v=<data_version>`) to bypass the edge cache. If it still disagrees, the tool fails with an explicit version-mismatch error instead of joining old postings with new chunks, which would return unrelated ordinances for a chunk number. If `manifest.json` is missing, `search_laws_by_content` returns a tool error naming `full_build=true`; it does not pretend the corpus has no matches.

The manifest also carries `"version"`, the search index format version (a separate axis from `data_version`; see DESIGN D3). Global `search_laws_by_content` enforces it in `loadSearchManifest` before any shard fetch: only version `1` (`SUPPORTED_SEARCH_MANIFEST_VERSIONS`) is supported today, and a missing or unsupported version fails the tool with an error naming the found version and the supported set, directing the operator to republish the index with a supported builder. There is no silent degrade and no partial results. `reiki_status` deliberately does not enforce it — it fetches no shards and reports the published `version`/`data_version` so an operator can diagnose a mismatch — and the `law_id`-scoped content search likewise does not read the manifest at all (it reads only that ordinance's JSON), so it is not gated by the search format version.

Tool results are returned as MCP text content containing pretty-printed JSON. Unknown methods return JSON-RPC error `-32601`. Unknown tools and invalid arguments return JSON-RPC error `-32602` (protocol error). Failures while executing a tool, such as a GitHub Pages fetch failure, are returned as a normal result with `isError: true`. Requests without an `id` are notifications and never receive a response, including in batches.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PAGES_BASE` | `https://toyfer.github.io/higashimatsushima-reiki-mcp` | Base URL of the published static API, without a trailing slash |

Responses are cached at the edge for 300 seconds through the `cf` fetch options. After a Pages redeploy, allow up to five minutes for the Worker view to converge, or check `api/health.json` directly for the newest `data_version`.

## Deploy order

Publish Pages first, then the Worker. `deploy-worker.yml` enforces this by checking `api/search/manifest.json` against `api/health.json` before `wrangler deploy`, and it refuses to publish a Worker whose search endpoint would answer with a Pages 404.

```bash
# 1. publish the index (Pages workflow, workflow_dispatch)
#    full_build=true, allow_sample_overwrite=false, delay_seconds=0.35
# 2. confirm the published index
curl -fsS "https://toyfer.github.io/higashimatsushima-reiki-mcp/api/search/manifest.json" | head -20
# 3. deploy the Worker
#    push to worker/** or run the Deploy Worker workflow
```

## Local check

```bash
cd worker
npm install
npm run dev
```

```bash
curl -s http://localhost:8787/health
curl -s http://localhost:8787/mcp
curl -s -X POST http://localhost:8787/mcp \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $AUTH_TOKEN" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
curl -s -X POST http://localhost:8787/mcp \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $AUTH_TOKEN" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"reiki_status","arguments":{}}}'
```

## Deploy

Deployment needs a Cloudflare account and an authenticated Wrangler session. This repository work does not deploy the Worker by itself. CI (`deploy-worker.yml`) is the standard path: it runs the tests, checks the published Pages index, generates the deploy config with `scripts/build-wrangler-config.mjs` (from the committed `wrangler.jsonc` template plus the `OAUTH_KV_ID` and `WORKER_DOMAIN` GitHub Variables and the `CLOUDFLARE_ACCOUNT_ID` GitHub Secret), and deploys with `wrangler deploy -c wrangler.deploy.jsonc`. The committed template carries no environment-specific IDs.

```bash
cd worker
npx wrangler login
# required, or the config build fails loudly: CLOUDFLARE_ACCOUNT_ID, OAUTH_KV_ID, WORKER_DOMAIN
npm run deploy
```

After deployment, point the MCP client at `https://<worker-host>/mcp`. `POST /mcp` requires `Authorization: Bearer <AUTH_TOKEN>` (the raw token without the prefix is also accepted). Worker secrets are set once, never by CI: `wrangler secret put AUTH_TOKEN` and `wrangler secret put OAUTH_PASSWORD`; `secrets.required` in `wrangler.jsonc` makes a deploy fail loudly if one is missing. `GET /`, `GET /live`, `GET /health`, `GET /mcp` and `OPTIONS` stay unauthenticated. Local development uses `worker/.dev.vars` (see `worker/.dev.vars.example`; the real file is git-ignored) and `npm run dev` (`wrangler.dev.jsonc`).

## Auth note

Only `POST /mcp` is authenticated, because the Worker consumes the account's Workers quota while the underlying GitHub Pages data is already public. The check fails closed: when `AUTH_TOKEN` is unset, `POST /mcp` returns `503` instead of serving tools (including on the legacy fallback taken when the OAuth layer or its KV binding is unavailable).

## Fleet SPEC conformance

Worker-half conformance with SPEC v0.2 (MCP fleet common standard), recorded 2026-12-22: §1 wrangler template and shape, §2 deploy-from-GitHub, §3 dual-mode auth, §4 status surface, §5.2 logging, §6 secrets custody shape, and §7 tests (run in CI on pull requests via `test.yml` and gating deploy). Exceptions claimed: the Pages data pipeline remains a named exception (§9) — `pages.yml` and the data-layer scripts are not the Worker deploy and are unchanged by this conformance work.
