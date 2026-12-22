const DEFAULT_PAGES_BASE = "https://toyfer.github.io/higashimatsushima-reiki-mcp";
const PREAMBLE_PREVIEW_CHARS = 120;
const LAW_ID_RE = /^r\d+RG\d+$/i;
const CANONICAL_ID_RE = /^r(\d+)rg(\d+)$/i;
const CACHE_TTL_SECONDS = 300;
const PROTOCOL_VERSION = "2024-11-05";
const SERVER_NAME = "higashimatsushima-reiki-mcp";
const SERVER_VERSION = "0.2.0";

// SPEC §5.2 JSON-line logger: one console.log(JSON.stringify({srv, event, ...}))
// per event, snake_case event names. Never throws, and never logs credential
// values or request bodies: denylisted keys and non-primitive values are
// dropped structurally, so a caller cannot leak them by accident.
const LOG_DENY_KEY = /token|password|secret|authorization|credential|body|text|header/i;
export function logEvent(event, fields) {
  try {
    const rec = { srv: SERVER_NAME, event: String(event) };
    if (fields) {
      for (const key of Object.keys(fields)) {
        if (key === "srv" || key === "event" || LOG_DENY_KEY.test(key)) continue;
        const v = fields[key];
        if (v === null || typeof v === "string" || typeof v === "number" || typeof v === "boolean") {
          rec[key] = v;
        }
      }
    }
    console.log(JSON.stringify(rec));
  } catch {
    // Logging must never throw into request handling.
  }
}
logEvent("startup", {});

const POSTING_SHARD_COUNT = 16;
// Search index format versions this Worker can interpret (DESIGN D3).
// Distinct from manifest.data_version, which is build consistency and is
// checked separately against each shard. Additive chunk kinds do not bump
// the format version; breaking chunk-shape changes do.
const SUPPORTED_SEARCH_MANIFEST_VERSIONS = new Set([1]);
const CHUNK_SHARD_SIZE = 500;
const MAX_RESULTS_PER_LAW = 3;
const MAX_PAGES_FETCHES = 46;
const MAX_CANDIDATES_WALKED = 300;
const MAX_POSTING_SHARDS = 10;
const MIN_QUERY_CHARS = 2;
const SNIPPET_CHARS = 280;
const SNIPPET_WINDOW = SNIPPET_CHARS;
const MIN_SNIPPET_CHARS = 80;
const MAX_SNIPPET_CHARS = 800;
const MAX_INLINE_AVAILABLE_LABELS = 20;

const READ_ONLY_ANNOTATIONS = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };

class ProtocolError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "ProtocolError";
    this.code = code;
  }
}

class ToolExecutionError extends Error {
  constructor(message) {
    super(message);
    this.name = "ToolExecutionError";
  }
}

class PagesNotFoundError extends ToolExecutionError {
  constructor(url) {
    super(`Pages fetch failed: 404 ${url}`);
    this.name = "PagesNotFoundError";
    this.status = 404;
    this.url = url;
  }
}

function jsonResponse(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, Authorization",
      ...extraHeaders,
    },
  });
}

async function sha256Bytes(value) {
  const buffer = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(value || "")));
  return new Uint8Array(buffer);
}

function bytesEqual(left, right) {
  if (!left || !right || left.length !== right.length) return false;
  if (typeof globalThis.crypto.subtle.timingSafeEqual === "function") return globalThis.crypto.subtle.timingSafeEqual(left, right);
  let difference = 0;
  for (let index = 0; index < left.length; index += 1) difference |= left[index] ^ right[index];
  return difference === 0;
}

export async function bearerOk(authHeader, token) {
  // SPEC §3.2: accept the token with or without a `Bearer ` prefix (prefix
  // match is case-insensitive). The comparison below stays timing-safe.
  const prefix = "Bearer ";
  const value = String(authHeader || "");
  const presented =
    value.length >= prefix.length && value.slice(0, prefix.length).toLowerCase() === prefix.toLowerCase()
      ? value.slice(prefix.length)
      : value;
  if (!presented) return false;
  const hashes = await Promise.all([sha256Bytes(presented), sha256Bytes(token)]);
  return bytesEqual(hashes[0], hashes[1]);
}

function textResult(text) {
  return { content: [{ type: "text", text }] };
}

function errorTextResult(text) {
  return { content: [{ type: "text", text }], isError: true };
}

function pagesBase(env) {
  const raw = (env && env.PAGES_BASE) || DEFAULT_PAGES_BASE;
  return String(raw).replace(/\/+$/, "");
}

async function fetchPagesJson(env, path, options = {}) {
  const suffix = options.cacheBust ? `${path.includes("?") ? "&" : "?"}v=${encodeURIComponent(options.cacheBust)}` : "";
  const url = `${pagesBase(env)}${path}${suffix}`;
  let response;
  try {
    response = await fetch(url, {
      headers: { "User-Agent": "higashimatsushima-reiki-mcp-worker/0.2" },
      cf: { cacheTtl: CACHE_TTL_SECONDS, cacheEverything: true },
    });
  } catch (error) {
    logEvent("upstream_failure", { endpoint: path, status: 0, reason: "network" });
    throw new ToolExecutionError(`Pages fetch failed: network ${error instanceof Error ? error.message : String(error)} ${url}`);
  }
  if (response.status === 404) {
    if (options.allowNotFound) return null;
    logEvent("upstream_failure", { endpoint: path, status: response.status });
    throw new PagesNotFoundError(url);
  }
  if (!response.ok) {
    logEvent("upstream_failure", { endpoint: path, status: response.status });
    throw new ToolExecutionError(`Pages fetch failed: ${response.status} ${url}`);
  }
  try {
    return await response.json();
  } catch {
    logEvent("upstream_failure", { endpoint: path, status: response.status, reason: "invalid_json" });
    throw new ToolExecutionError(`Pages fetch failed: invalid JSON ${url}`);
  }
}

function normalize(value) {
  return String(value || "").normalize("NFKC").toLowerCase().replace(/\s+/g, "");
}

// Title queries are split on whitespace so that non-contiguous words still match.
// NFKC folds full-width digits and the ideographic space, so "条例第１号" and
// "東松島　契約" behave like their half-width equivalents (issue #94).
function titleTerms(query) {
  return String(query || "")
    .normalize("NFKC")
    .toLowerCase()
    .split(/\s+/)
    .map((term) => term.replace(/\s+/g, ""))
    .filter(Boolean);
}

function scoreLaw(law, query) {
  const terms = titleTerms(query);
  if (!terms.length) return 0;
  const title = normalize(law.title);
  const number = normalize(law.ordinance_number);
  const lawId = normalize(law.id);
  const classification = normalize(law.classification);
  if (terms.length === 1) {
    const q = terms[0];
    if (title === q || number === q || lawId === q) return 100;
    if (title.includes(q)) return 80;
    if (number.includes(q) || lawId.includes(q)) return 70;
    if (classification.includes(q)) return 40;
    return 0;
  }
  const joined = terms.join("");
  if (title === joined) return 100;
  let titleHits = 0;
  for (const term of terms) {
    const inTitle = title.includes(term);
    const inMeta = number.includes(term) || lawId.includes(term) || classification.includes(term);
    if (!inTitle && !inMeta) return 0;
    if (inTitle) titleHits += 1;
  }
  if (titleHits === terms.length) return title.includes(joined) ? 90 : 85;
  return 50 + Math.round((10 * titleHits) / terms.length);
}

// Ordinances without 第N条 keep their whole text in body_text / preamble, so a
// table of contents can look empty even though the body exists (issue #92).
function preambleSummary(law) {
  const skip = new Set([law.enacted_date, law.ordinance_number, law.title].map((value) => normalize(value)).filter(Boolean));
  const parts = Array.isArray(law.preamble) ? law.preamble : typeof law.preamble === "string" ? [law.preamble] : [];
  const kept = parts.map((part) => String(part || "")).filter((part) => part.trim() && !skip.has(normalize(part)));
  const bodyText = String(law.body_text || "").replace(/\s+/g, " ").trim();
  const text = bodyText || kept.join(" ").replace(/\s+/g, " ").trim();
  const chars = text.length;
  return {
    has_body_text: chars > 0,
    body_text_chars: chars,
    preamble_count: kept.length,
    body_text_preview: chars > 0 ? text.slice(0, PREAMBLE_PREVIEW_CHARS) : "",
  };
}

function fnv1a32(value) {
  let result = 2166136261;
  for (const char of String(value)) {
    result ^= char.codePointAt(0);
    result = Math.imul(result, 16777619) >>> 0;
  }
  return result >>> 0;
}

function normalizeSearchText(value) {
  return String(value || "").normalize("NFKC").toLowerCase();
}

function searchableText(value) {
  return normalizeSearchText(value).replace(/[^\p{L}\p{N}]/gu, "");
}

function searchBigrams(value) {
  const normalized = searchableText(value);
  // Bigrams are codepoint pairs, exactly as in Python's text_bigrams()
  // (len()/slicing there count codepoints). Slicing by UTF-16 units splits
  // surrogate pairs: "𠮷町" would yield the lone low surrogate + "町" instead
  // of the single gram "𠮷町" the published index stores (issue #126).
  const chars = Array.from(normalized);
  if (chars.length < 2) return chars.length ? [normalized] : [];
  const grams = [];
  for (let i = 0; i < chars.length - 1; i += 1) grams.push(chars[i] + chars[i + 1]);
  return grams;
}

function parseSearchTerms(query) {
  return String(query || "")
    .split(/\s+/)
    .map((raw) => raw.trim())
    .filter(Boolean)
    .map((raw) => ({ raw, normalized: searchableText(raw), bigrams: [...new Set(searchBigrams(raw))] }))
    .filter((term) => term.normalized.length > 0);
}

const WORD_CHAR_RE = /[\p{L}\p{N}]/u;
// Folding every character with normalize("NFKC") plus a per-character regex was
// the dominant cost while verifying hundreds of candidates, and Japanese
// ordinance text repeats the same few thousand characters. Cache the folded
// form per character instead (issue #78).
const FOLDED_CHAR_CACHE = new Map();
const FOLDED_CHAR_CACHE_LIMIT = 20000;

function foldedWordChar(char) {
  const cached = FOLDED_CHAR_CACHE.get(char);
  if (cached !== undefined) return cached;
  const folded = char.normalize("NFKC").toLowerCase();
  // NFKC expands some symbols into several characters that include punctuation
  // (㈱ into "(株)", ⒈ into "1."). Keeping the brackets would make the folded
  // text disagree with searchableText(), which drops every non-word character,
  // so the exact match would miss (issue #99).
  const value = WORD_CHAR_RE.test(folded) ? folded.replace(/[^\p{L}\p{N}]/gu, "") : "";
  if (FOLDED_CHAR_CACHE.size >= FOLDED_CHAR_CACHE_LIMIT) FOLDED_CHAR_CACHE.clear();
  FOLDED_CHAR_CACHE.set(char, value);
  return value;
}

function normalizeWithMap(text) {
  const original = String(text || "");
  let normalized = "";
  const map = [];
  // Walk codepoints, not UTF-16 units: a supplementary character is one
  // character, and folding each surrogate half separately dropped it from
  // the normalized text entirely (issue #126). Map values stay UTF-16
  // indices into `original`, because buildSearchWindow() slices the
  // original string by them, and the map stays indexed by UTF-16 unit of
  // `normalized`, because phraseMatchIn() searches it with indexOf().
  let utf16Index = 0;
  for (const char of original) {
    const folded = foldedWordChar(char);
    if (folded) {
      normalized += folded;
      // NFKC can expand one character into several (㍻ into 平成), so every
      // output unit points back at the original index it came from.
      for (let offset = 0; offset < folded.length; offset += 1) map.push(utf16Index);
    }
    utf16Index += char.length;
  }
  return { original, normalized, map };
}

// The original character a normalized position came from may occupy two
// UTF-16 units (a supplementary character itself, or an NFKC expansion of
// one), so the exclusive highlight end is that character's start plus its
// full width. `map[end - 1] + 1` would cut a surrogate pair in half (#126).
function mapStartOrig(haystack, normalizedStart) {
  if (!haystack || normalizedStart < 0) return -1;
  return haystack.map[normalizedStart] ?? -1;
}

function mapEndOrig(haystack, normalizedEnd) {
  if (!haystack || normalizedEnd <= 0) return -1;
  const lastStart = haystack.map[normalizedEnd - 1];
  if (lastStart === undefined) return -1;
  return lastStart + (haystack.original.codePointAt(lastStart) > 0xffff ? 2 : 1);
}

const DIGIT_RE = /[0-9]/;

// "600万円" must not match inside "3,600万円" (issue #62). The compact search
// text drops punctuation, so the digit chain has to be judged on the original
// characters, allowing one thousands separator to stay inside the number.
function gluedToNumberLeft(original, startIndex) {
  let index = startIndex - 1;
  let separators = 0;
  while (index >= 0 && separators <= 1) {
    // Step by codepoint: judging a lone surrogate half would miss a
    // supplementary character that NFKC folds to a digit (e.g. 𝟏 -> 1),
    // while an ordinary supplementary letter still correctly reads as
    // "not a digit" either way (issue #126).
    let charStart = index;
    const unit = original.charCodeAt(index);
    if (unit >= 0xdc00 && unit <= 0xdfff && index > 0) {
      const high = original.charCodeAt(index - 1);
      if (high >= 0xd800 && high <= 0xdbff) charStart = index - 1;
    }
    const folded = original.slice(charStart, index + 1).normalize("NFKC");
    if (folded === "," || folded === ".") {
      separators += 1;
      index = charStart - 1;
      continue;
    }
    return DIGIT_RE.test(folded);
  }
  return false;
}

function gluedToNumberRight(original, endIndex) {
  let index = endIndex;
  let separators = 0;
  while (index < original.length && separators <= 1) {
    const codePoint = original.codePointAt(index);
    if (codePoint === undefined) return false;
    const char = String.fromCodePoint(codePoint);
    const folded = char.normalize("NFKC");
    if (folded === "," || folded === ".") {
      separators += 1;
      index += char.length;
      continue;
    }
    return DIGIT_RE.test(folded);
  }
  return false;
}

function numericBoundaryOk(original, startOrig, endOrig, termNormalized) {
  if (!original) return true;
  if (DIGIT_RE.test(termNormalized[0] || "") && gluedToNumberLeft(original, startOrig)) return false;
  if (DIGIT_RE.test(termNormalized[termNormalized.length - 1] || "") && gluedToNumberRight(original, endOrig)) return false;
  return true;
}

function phraseMatchIn(haystack, termNormalized) {
  if (!haystack || !termNormalized) return { found: false, start: -1, end: -1, startOrig: -1, endOrig: -1, boundaryRejected: false };
  const compact = haystack.normalized;
  let from = 0;
  let boundaryRejected = false;
  while (from + termNormalized.length <= compact.length) {
    const start = compact.indexOf(termNormalized, from);
    if (start < 0) break;
    const end = start + termNormalized.length;
    const startOrig = mapStartOrig(haystack, start);
    const endOrig = mapEndOrig(haystack, end);
    if (numericBoundaryOk(haystack.original, startOrig, endOrig, termNormalized)) {
      return { found: true, start, end, startOrig, endOrig, boundaryRejected: false };
    }
    // The characters are there but the term sits inside a larger number
    // (3,600万円 for 600万円), which matters for the exact:false counters.
    boundaryRejected = true;
    from = start + 1;
  }
  return { found: false, start: -1, end: -1, startOrig: -1, endOrig: -1, boundaryRejected };
}

function bestWindowStart(originals, size) {
  let best = originals[0];
  let bestDistinct = -1;
  for (const candidate of originals) {
    const from = candidate - 40;
    const to = from + size;
    const distinct = new Set(originals.filter((value) => value >= from && value < to)).size;
    if (distinct > bestDistinct) {
      bestDistinct = distinct;
      best = candidate;
    }
  }
  return Math.max(0, best - 40);
}

function unitHaystackText(label, heading, body) {
  const labelText = String(label || "");
  const headingText = String(heading || "");
  const bodyText = String(body || "");
  // A heading-only appendix table is published with its text equal to its own
  // label, so prefixing the label again puts the same string twice in the
  // snippet. Trim the repeated prefix instead of duplicating it (issue #49).
  let rest = bodyText;
  if (labelText && bodyText.startsWith(labelText)) {
    // Only strip the label when it stands on its own: "別表第1" must not swallow
    // the "0" of "別表第10(第2条関係)" (issue #100).
    const next = bodyText.slice(labelText.length, labelText.length + 1);
    if (bodyText.length === labelText.length || !/[\p{L}\p{N}]/u.test(next)) {
      rest = bodyText.slice(labelText.length).trim();
    } else {
      return headingText ? `${headingText} ${bodyText}`.trim() : bodyText;
    }
  }
  return `${labelText} ${headingText} ${rest}`.trim();
}

function buildSearchWindow(haystack, termMatches, size) {
  const original = haystack && haystack.original ? haystack.original : "";
  const matches = (termMatches || []).filter((match) => match && match.startOrig >= 0);
  if (!original) return { snippet: "", highlights: [] };
  const start = matches.length ? bestWindowStart(matches.map((match) => match.startOrig), size) : 0;
  const end = Math.min(original.length, start + size);
  const prefix = start > 0 ? "…" : "";
  const suffix = end < original.length ? "…" : "";
  const snippet = `${prefix}${original.slice(start, end)}${suffix}`;
  const highlights = matches
    .filter((match) => match.startOrig >= start && match.startOrig < end)
    .map((match) => ({
      term: match.term,
      start: match.startOrig - start + prefix.length,
      end: Math.min(end, Math.max(match.endOrig, match.startOrig + 1)) - start + prefix.length,
      match_type: match.approximate ? "approximate" : "exact",
    }));
  return { snippet, highlights };
}

function invalidParams(message) {
  return new ProtocolError(-32602, message);
}

function canonicalLawId(value) {
  const match = CANONICAL_ID_RE.exec(String(value || "").trim());
  if (!match) return null;
  return `r${match[1]}RG${match[2]}`;
}

function requireCanonicalLawId(value) {
  const canonical = canonicalLawId(value);
  if (!canonical) throw invalidParams("law_id must match ^r\\d+RG\\d+$");
  return canonical;
}

function toPositiveInt(value) {
  const digits = String(value === undefined || value === null ? "" : value).normalize("NFKC").replace(/[^0-9]/g, "");
  if (!digits) return null;
  const number = Number(digits);
  return Number.isInteger(number) && number > 0 ? number : null;
}

function rejectAsof(input) {
  const value = input.asof;
  if (value === undefined || value === null || String(value).trim() === "") return;
  throw invalidParams(
    "asof is not supported. This MCP serves only the currently published version of every ordinance. Read reiki_status for content_current_date and data_version; historical snapshots are not published."
  );
}

function snippetFor(text, grams, limit = SNIPPET_CHARS) {
  const flat = String(text || "").replace(/\s+/g, " ").trim();
  if (flat.length <= limit) return flat;
  let at = -1;
  for (const gram of grams) {
    const index = flat.indexOf(gram);
    if (index >= 0 && (at < 0 || index < at)) at = index;
  }
  const start = Math.max(0, (at < 0 ? 0 : at) - 40);
  return flat.slice(start, start + limit);
}

function countOccurrences(haystack, needle) {
  if (!needle) return 0;
  let count = 0;
  let index = haystack.indexOf(needle);
  while (index >= 0) {
    count += 1;
    index = haystack.indexOf(needle, index + needle.length);
  }
  return count;
}

function scoreUnit(text, grams) {
  const haystack = normalizeSearchText(text);
  let matched = 0;
  let hits = 0;
  for (const gram of grams) {
    const found = countOccurrences(haystack, gram);
    if (found > 0) {
      matched += 1;
      hits += found;
    }
  }
  if (!matched) return 0;
  const coverage = matched / grams.length;
  return Math.round((coverage * 100 + Math.min(hits, 30)) * 100) / 100;
}

function paragraphText(paragraph) {
  const parts = [String(paragraph.text || "")];
  for (const item of paragraph.items || []) {
    if (item && typeof item === "object") parts.push(String(item.text || ""));
  }
  return parts.join(" ").replace(/\s+/g, " ").trim();
}

function articleText(article) {
  const text = String(article.text || "").replace(/\s+/g, " ").trim();
  if (text) return text;
  const paragraphs = Array.isArray(article.paragraphs) ? article.paragraphs : [];
  return paragraphs.map((paragraph) => paragraphText(paragraph)).join(" ").replace(/\s+/g, " ").trim();
}

// Predicate spec is fixed in reiki-129-figure-resource DESIGN §2 (lead-revised).
// Do not change one side only: the Python and JS copies must stay identical.
function isExternalResourceOnly(text, resource, allowCaption, figureCount = 1) {
  if (!resource) return false;
  const lines = String(text || "")
    .split("\n")
    .filter((line) => line.trim());
  if (lines.length <= 1) return true;
  const allowance = Math.max(1, Number(figureCount) || 1);
  if (allowCaption && String(resource.image_url || "").trim() && lines.length - 1 <= allowance) return true;
  return false;
}

function lawUnits(law) {
  const units = [];
  const bodyText = String(law.body_text || "").replace(/\s+/g, " ").trim();
  const preamble = bodyText || (Array.isArray(law.preamble) ? law.preamble.join(" ").replace(/\s+/g, " ").trim() : "");
  if (preamble) units.push({ kind: "preamble", label: "前文", heading: "", unitIndex: null, text: preamble });
  for (const article of Array.isArray(law.articles) ? law.articles : []) {
    units.push({
      kind: "article",
      label: String(article.label || ""),
      heading: String(article.heading || ""),
      unitIndex: null,
      text: articleText(article),
    });
  }
  const supplements = Array.isArray(law.supplements) ? law.supplements : [];
  supplements.forEach((supplement, position) => {
    units.push({
      kind: "supplement",
      label: supplements.length > 1 ? `附則${position + 1}` : "附則",
      heading: "",
      unitIndex: position + 1,
      text: String(supplement || ""),
    });
  });
  const tables = Array.isArray(law.appendix_tables) ? law.appendix_tables : [];
  tables.forEach((table, position) => {
    const text = String(table || "");
    const firstLine = text.split("\n")[0].trim();
    const resource = appendixResource(law, position);
    units.push({
      kind: "appendix_table",
      label: (firstLine || `別表${position + 1}`).slice(0, 40),
      heading: "",
      unitIndex: position + 1,
      text,
      content_status: isExternalResourceOnly(text, resource, true, appendixFigureCount(law, position))
        ? "external_resource_only"
        : "complete",
      resource,
    });
  });
  const styles = Array.isArray(law.appendix_styles) ? law.appendix_styles : [];
  styles.forEach((style, position) => {
    const text = String(style || "");
    const firstLine = text.split("\n")[0].trim();
    const resource = styleResource(law, position, text);
    units.push({
      kind: "appendix_style",
      label: (firstLine || `様式${position + 1}`).slice(0, 40),
      heading: "",
      unitIndex: position + 1,
      text,
      content_status: isExternalResourceOnly(text, resource, false) ? "external_resource_only" : "complete",
      resource,
    });
  });
  return units;
}

function appendixResource(law, position) {
  const resources = Array.isArray(law.resources) ? law.resources : [];
  const mapping = Array.isArray(law.appendix_table_resource_index) ? law.appendix_table_resource_index : null;
  if (mapping) {
    const index = mapping[position];
    if (Number.isInteger(index) && index >= 0 && index < resources.length) {
      return resources[index] || null;
    }
    return null;
  }
  return resources[position] || null;
}

// Count figure panels of one appendix from the resources list. The parser
// emits one entry per figure_frame image, all sharing the appendix heading
// as label, with an empty href and a word/ image; laws published before
// multi-figure support have one such entry and count as 1 (legacy allowance).
// Mirrors _figure_count_at in scripts/search_index.py.
function appendixFigureCount(law, position) {
  const resource = appendixResource(law, position);
  if (!resource || typeof resource !== "object") return 1;
  const label = String(resource.label || "");
  if (!label) return 1;
  const resources = Array.isArray(law.resources) ? law.resources : [];
  let count = 0;
  for (const item of resources) {
    if (!item || typeof item !== "object" || String(item.label || "") !== label) continue;
    if (String(item.href || "").trim()) continue;
    if (!String(item.image_url || "").trim().startsWith("word/")) continue;
    count += 1;
  }
  return Math.max(count, 1);
}

function resolveResourceUrl(value, sourceUrl) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  const base = String(sourceUrl || "").trim();
  if (!base) return raw;
  try {
    return new URL(raw, base).toString();
  } catch {
    return raw;
  }
}

function formatResource(resource, sourceUrl) {
  if (!resource || typeof resource !== "object") return null;
  const href = String(resource.href || "");
  const imageUrl = String(resource.image_url || "");
  return {
    label: resource.label || "",
    href,
    href_url: resolveResourceUrl(href, sourceUrl),
    image_url: imageUrl,
    image_full_url: resolveResourceUrl(imageUrl, sourceUrl),
  };
}

const KANJI_DIGITS = { "〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9 };
const KANJI_UNITS = { "十": 10, "百": 100, "千": 1000 };

function parseArticleNumberPart(value) {
  const compact = String(value || "").normalize("NFKC").replace(/\s+/g, "");
  if (!compact) return null;
  if (/^\d+$/.test(compact)) {
    const number = Number(compact);
    return Number.isSafeInteger(number) && number > 0 ? number : null;
  }
  if (/^[0-9一二三四五六七八九十百千〇零]+$/.test(compact) && /[一二三四五六七八九十百千〇零]/.test(compact)) {
    if (/^[〇零一二三四五六七八九]+$/.test(compact)) {
      const digits = [...compact].map((char) => KANJI_DIGITS[char]);
      if (digits.some((digit) => digit === undefined)) return null;
      const number = digits.reduce((total, digit) => total * 10 + digit, 0);
      return number > 0 ? number : null;
    }
    let total = 0;
    let current = 0;
    for (const char of compact) {
      if (KANJI_DIGITS[char] !== undefined) {
        current = KANJI_DIGITS[char];
      } else if (KANJI_UNITS[char] !== undefined) {
        total += (current || 1) * KANJI_UNITS[char];
        current = 0;
      } else {
        return null;
      }
    }
    total += current;
    return total > 0 ? total : null;
  }
  return null;
}

const ARTICLE_NUMBER_PART = "[0-9一二三四五六七八九十百千〇零]+";
const ARTICLE_LABEL_INPUT_RE = new RegExp(
  `^第?\\s*(${ARTICLE_NUMBER_PART})\\s*条?((?:\\s*(?:の|ノ|-|_|\\.)\\s*${ARTICLE_NUMBER_PART})*)$`
);

function normalizeArticleLabel(value) {
  const compact = String(value || "").normalize("NFKC").replace(/[\s　]+/g, "").trim();
  if (!compact) return "";
  const match = ARTICLE_LABEL_INPUT_RE.exec(compact);
  if (!match) return compact;
  const main = parseArticleNumberPart(match[1]);
  if (main === null) return compact;
  const tail = match[2] || "";
  const parts = tail ? tail.split(/[のノ\-_.]/).filter(Boolean) : [];
  const numbers = [main];
  for (const part of parts) {
    const number = parseArticleNumberPart(part);
    if (number === null) return compact;
    numbers.push(number);
  }
  return `第${numbers[0]}条` + numbers.slice(1).map((number) => `の${number}`).join("");
}

function canonicalArticleLabel(value) {
  const normalized = normalizeArticleLabel(value);
  const match = /^第(\d+)条((?:の\d+)*)$/.exec(normalized);
  if (!match) return normalized;
  return normalized;
}

function summarizeAvailableLabels(labels, requestedLabel) {
  if (labels.length <= MAX_INLINE_AVAILABLE_LABELS) {
    return { available_labels: labels.join(", "), available_labels_truncated: false };
  }
  const head = labels.slice(0, 5);
  const tail = labels.slice(-3);
  const requestedIndex = requestedLabel ? labels.indexOf(requestedLabel) : -1;
  const nearest = [];
  if (requestedIndex >= 0) {
    for (const index of [requestedIndex - 1, requestedIndex, requestedIndex + 1]) {
      if (index >= 0 && index < labels.length && !nearest.includes(labels[index])) nearest.push(labels[index]);
    }
  }
  return {
    available_labels: `${head.join(", ")}, … (${labels.length} labels total) …, ${tail.join(", ")}`,
    available_labels_truncated: true,
    available_label_count: labels.length,
    available_labels_hint: "Call get_toc to browse all article labels and headings.",
    ...(nearest.length ? { nearest_labels: nearest } : {}),
  };
}

function styleKey(value) {
  const compact = String(value || "").normalize("NFKC").replace(/\s+/g, "");
  const match = /^様式(?:第)?([0-9一二三四五六七八九十百千〇零]+)号((?:(?:の|ノ|-)[0-9一二三四五六七八九十百千〇零]+)*)/.exec(compact);
  if (!match) return "";
  const main = parseArticleNumberPart(match[1]);
  if (main === null) return "";
  const parts = (match[2] || "").split(/[のノ-]/).filter(Boolean).map((part) => parseArticleNumberPart(part));
  if (parts.some((part) => part === null)) return "";
  return [main, ...parts].join("-");
}

function styleResource(law, position, text) {
  const resources = Array.isArray(law.resources) ? law.resources : [];
  const explicit = Array.isArray(law.appendix_style_resource_index) ? law.appendix_style_resource_index : null;
  if (explicit) {
    const index = explicit[position];
    if (Number.isInteger(index) && index >= 0 && index < resources.length) return resources[index] || null;
    return null;
  }
  const styles = Array.isArray(law.appendix_styles) ? law.appendix_styles : [];
  const firstLine = String(text || styles[position] || "").split("\n")[0].trim();
  const wantedKey = styleKey(firstLine);
  const formResources = resources.filter(
    (resource) => resource && typeof resource === "object" && (resource.kind === "form" || (!resource.kind && styleKey(resource.label)))
  );
  if (wantedKey) {
    const keyMatches = formResources.filter((resource) => styleKey(resource.label) === wantedKey);
    if (keyMatches.length === 1) return keyMatches[0];
    if (keyMatches.length > 1) {
      const sameKeyStyles = styles.filter((style) => styleKey(String(style || "").split("\n")[0].trim()) === wantedKey);
      const ordinal = Math.max(0, sameKeyStyles.indexOf(styles[position]));
      return keyMatches[ordinal] || keyMatches[0] || null;
    }
    const firstLineCompact = firstLine.normalize("NFKC").replace(/\s+/g, "");
    const prefixMatches = formResources.filter((resource) => {
      const label = String(resource.label || "").normalize("NFKC").replace(/\s+/g, "");
      return label && (firstLineCompact.startsWith(label) || label.startsWith(firstLineCompact));
    });
    if (prefixMatches.length === 1) return prefixMatches[0];
    if (prefixMatches.length > 1) return null;
  }
  if (formResources.length === styles.length && formResources[position]) return formResources[position];
  return null;
}

function unitId(lawId, unit) {
  if (unit.unitIndex) return `${lawId}#${unit.kind}-${unit.unitIndex}`;
  return `${lawId}#${unit.kind}-${unit.label}`;
}

// A supplement's first line usually states its own amendment date and number
// ("附則(令和7年12月4日規則第59号)"), which is what a reader needs to browse an
// amendment trail. The original supplement carries no parenthetical; for that
// one position the law's structured history is definitional (history[0] is
// the enactment, matching supplements[0]), so fall back to it there only.
// Amendment supplements normally carry their own parenthetical, and at any
// later position a positional pairing could shift if an amendment added no
// supplement — a neighbouring amendment's date would be worse than no date.
function supplementDateInfo(law, supplements, position) {
  const firstLine = String(supplements[position] || "").split("\n")[0].trim();
  const match = /^附則\s*[(（]([^）)]{1,60})[)）]/.exec(firstLine);
  if (match) return match[1].trim();
  if (position !== 0) return "";
  const history = Array.isArray(law.history) ? law.history : [];
  const entry = history[0];
  if (entry && typeof entry === "object" && entry.date) return `${entry.date}${entry.number || ""}`;
  return "";
}

function supplementLabel(law, supplements, position) {
  const base = supplements.length > 1 ? `附則${position + 1}` : "附則";
  const info = supplementDateInfo(law, supplements, position);
  return info ? `${base}（${info}）` : base;
}

// The published article text field is the paragraphs joined into one string,
// so returning both duplicates every article. Omit the joined text unless the
// caller asked for it or the article has no structured paragraphs to lose.
function articleForReturn(entry, includePlainText) {
  if (includePlainText) return entry;
  if (!entry || typeof entry !== "object" || !Array.isArray(entry.paragraphs) || entry.paragraphs.length === 0) return entry;
  const { text: _text, ...rest } = entry;
  return rest;
}

function assertSupportedSearchManifestVersion(manifest) {
  const found = manifest ? manifest.version : undefined;
  if (SUPPORTED_SEARCH_MANIFEST_VERSIONS.has(found)) return;
  const foundLabel = found === undefined ? "missing" : JSON.stringify(found);
  const supported = [...SUPPORTED_SEARCH_MANIFEST_VERSIONS].join(", ");
  throw new ToolExecutionError(
    `search index format version unsupported: /api/search/manifest.json reports version=${foundLabel}, supported versions=[${supported}]. Republish the search index with a supported builder (manifest version must be one of [${supported}]), then retry.`
  );
}

async function loadSearchManifest(env) {
  const manifest = await fetchPagesJson(env, "/api/search/manifest.json", { allowNotFound: true });
  // Fail fast before any shard is fetched: an unsupported format version
  // means this Worker cannot interpret the chunk/posting shapes, so serving
  // partial or degraded results would be a silent wrong answer (DESIGN D3).
  if (manifest) assertSupportedSearchManifestVersion(manifest);
  return manifest;
}

async function callTool(env, name, args) {
  const input = args && typeof args === "object" && !Array.isArray(args) ? args : {};
  if (name === "reiki_status") {
    const [meta, health] = await Promise.all([
      fetchPagesJson(env, "/api/meta.json"),
      fetchPagesJson(env, "/api/health.json"),
    ]);
    // Status is a reporting surface, not a serving one: it echoes manifest
    // scalars and fetches no shards, so it deliberately does not go through
    // loadSearchManifest's format-version check. Failing here would hide the
    // published version/data_version an operator needs to republish.
    const manifest = await fetchPagesJson(env, "/api/search/manifest.json", { allowNotFound: true }).catch(() => null);
    const search = manifest
      ? {
          published: true,
          version: manifest.version === undefined ? null : manifest.version,
          data_version: manifest.data_version,
          kind: manifest.kind,
          law_count: manifest.law_count,
          chunk_count: manifest.chunk_count,
          chunk_shards: Array.isArray(manifest.files?.chunks) ? manifest.files.chunks.length : null,
          posting_shards: Array.isArray(manifest.files?.postings) ? manifest.files.postings.length : null,
        }
      : { published: false };
    return textResult(JSON.stringify({ meta, health, search }, null, 2));
  }
  if (name === "search_laws_by_title") {
    const query = String(input.query || "").trim();
    if (!query) throw invalidParams("query is required");
    const limit = Math.min(Math.max(Number(input.limit) || 10, 1), 50);
    const index = await fetchPagesJson(env, "/api/search/title-index.json", { allowNotFound: true });
    if (!index) throw new ToolExecutionError("Pages fetch failed: 404 title index /api/search/title-index.json. The published API has no title index yet; run the Pages workflow with full_build=true.");
    const laws = Array.isArray(index.laws) ? index.laws : [];
    const matched = laws
      .map((law) => ({ law, score: scoreLaw(law, query) }))
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || String(a.law.id).localeCompare(String(b.law.id)))
      .slice(0, limit)
      .map((item) => ({
        id: item.law.id,
        title: item.law.title,
        ordinance_number: item.law.ordinance_number || "",
        classification: item.law.classification || "",
        enacted_date: item.law.enacted_date || "",
        article_count: item.law.article_count === undefined ? null : item.law.article_count,
        source_url: item.law.source_url || "",
      }));
    return textResult(
      JSON.stringify({ query, data_version: index.data_version || "", count: matched.length, laws: matched }, null, 2)
    );
  }
  if (name === "get_law") {
    rejectAsof(input);
    const lawId = requireCanonicalLawId(input.law_id);
    const law = await fetchPagesJson(env, `/api/laws/${lawId}.json`, { allowNotFound: true });
    if (!law) {
      return textResult(
        JSON.stringify({ law_id: lawId, found: false, reason: "not_found", message: "The published API has no law with this law_id." }, null, 2)
      );
    }
    return textResult(JSON.stringify(law, null, 2));
  }
  if (name === "get_article") {
    rejectAsof(input);
    const lawId = requireCanonicalLawId(input.law_id);
    const rawLabel = String(input.article_label || "").trim();
    if (!rawLabel) throw invalidParams("article_label is required");
    if (input.item !== undefined && input.item !== null && String(input.item).trim() !== "" && (input.paragraph === undefined || input.paragraph === null || String(input.paragraph).trim() === "")) {
      throw invalidParams("paragraph is required when item is given");
    }
    const includePlainText =
      input.include_plain_text === undefined ? false : input.include_plain_text !== false && String(input.include_plain_text) !== "false";
    const law = await fetchPagesJson(env, `/api/laws/${lawId}.json`, { allowNotFound: true });
    if (!law) {
      return textResult(
        JSON.stringify({ law_id: lawId, found: false, articles: [], reason: "not_found", message: "The published API has no law with this law_id." }, null, 2)
      );
    }
    const sourceUrl = law.source_url || "";
    const articles = Array.isArray(law.articles) ? law.articles : [];
    let found = articles.filter((article) => article.label === rawLabel);
    let matchedLabel = rawLabel;
    if (!found.length) {
      const normalized = canonicalArticleLabel(rawLabel);
      if (normalized && normalized !== rawLabel) {
        found = articles.filter((article) => article.label === normalized);
        if (found.length) matchedLabel = normalized;
      }
    }
    if (!found.length) {
      const labels = articles.map((article) => String(article.label || "")).filter(Boolean);
      const summary = summarizeAvailableLabels(labels, canonicalArticleLabel(rawLabel));
      return textResult(
        JSON.stringify(
          {
            law_id: lawId,
            title: law.title,
            data_version: law.data_version || "",
            content_current_date: law.content_current_date || "",
            article_label: canonicalArticleLabel(rawLabel),
            requested_article_label: rawLabel,
            found: false,
            articles: [],
            article_count: articles.length,
            source_url: sourceUrl,
            ...summary,
          },
          null,
          2
        )
      );
    }
    const article = found[0];
    const base = {
      law_id: lawId,
      title: law.title,
      data_version: law.data_version || "",
      content_current_date: law.content_current_date || "",
      article_label: matchedLabel,
      ...(matchedLabel !== rawLabel ? { requested_article_label: rawLabel } : {}),
      heading: article.heading || "",
      source_url: sourceUrl,
    };
    const paragraphWanted = toPositiveInt(input.paragraph);
    const itemWanted = toPositiveInt(input.item);
    // Every get_article response carries articles[]; a paragraph/item selection
    // returns the same shape with the article's paragraphs narrowed to the
    // selection and a top-level `selected` marker, instead of switching to a
    // one-off top-level `paragraph` object.
    if (paragraphWanted === null) {
      const returned = found.map((entry) => articleForReturn(entry, includePlainText));
      return textResult(JSON.stringify({ ...base, found: true, articles: returned }, null, 2));
    }
    const paragraphs = Array.isArray(article.paragraphs) ? article.paragraphs : [];
    const paragraph = paragraphs.find((entry) => Number(entry.number) === paragraphWanted);
    if (!paragraph) {
      return textResult(
        JSON.stringify(
          {
            ...base,
            found: false,
            articles: [],
            selected: { paragraph: paragraphWanted },
            available_paragraphs: paragraphs.map((entry) => Number(entry.number)),
          },
          null,
          2
        )
      );
    }
    const items = Array.isArray(paragraph.items) ? paragraph.items : [];
    if (itemWanted !== null) {
      const item = items.find((entry) => toPositiveInt(entry.label) === itemWanted);
      if (!item) {
        return textResult(
          JSON.stringify(
            {
              ...base,
              found: false,
              articles: [],
              selected: { paragraph: paragraphWanted, item: itemWanted },
              available_items: items.map((entry) => String(entry.label)),
            },
            null,
            2
          )
        );
      }
      const { text: _fullText, ...articleRest } = article;
      const selectedArticle = { ...articleRest, paragraphs: [{ ...paragraph, items: [item] }] };
      return textResult(
        JSON.stringify(
          {
            ...base,
            found: true,
            selected: { paragraph: paragraphWanted, item: itemWanted },
            articles: [selectedArticle],
          },
          null,
          2
        )
      );
    }
    // A selection returns exactly the selected paragraph/item: the article's
    // joined text field covers the whole article, so it is dropped here even
    // when include_plain_text is true (the paragraphs carry their own text).
    const { text: _fullText, ...articleRest } = article;
    const selectedArticle = { ...articleRest, paragraphs: [paragraph] };
    return textResult(
      JSON.stringify(
        {
          ...base,
          found: true,
          selected: { paragraph: paragraphWanted },
          articles: [selectedArticle],
        },
        null,
        2
      )
    );
  }
  if (name === "get_toc") {
    rejectAsof(input);
    const lawId = requireCanonicalLawId(input.law_id);
    const law = await fetchPagesJson(env, `/api/laws/${lawId}.json`, { allowNotFound: true });
    if (!law) {
      return textResult(
        JSON.stringify({ law_id: lawId, found: false, reason: "not_found", message: "The published API has no law with this law_id." }, null, 2)
      );
    }
    const articles = Array.isArray(law.articles) ? law.articles : [];
    const supplements = Array.isArray(law.supplements) ? law.supplements : [];
    const tables = Array.isArray(law.appendix_tables) ? law.appendix_tables : [];
    const styles = Array.isArray(law.appendix_styles) ? law.appendix_styles : [];
    const chapters = Array.isArray(law.chapters) ? law.chapters : [];
    const resources = Array.isArray(law.resources) ? law.resources : [];
    const offset = Math.max(Number(input.offset) || 0, 0);
    const limit = Math.min(Math.max(Number(input.limit) || 60, 1), 200);
    const page = articles.slice(offset, offset + limit);
    const nextOffset = offset + page.length < articles.length ? offset + page.length : null;
    return textResult(
      JSON.stringify(
        {
          law_id: lawId,
          title: law.title,
          data_version: law.data_version || "",
          content_current_date: law.content_current_date || "",
          article_count: articles.length,
          source_url: law.source_url || "",
          ...preambleSummary(law),
          supplement_count: supplements.length,
          history: (Array.isArray(law.history) ? law.history : []).map((entry) => ({
            date: (entry && entry.date) || "",
            number: (entry && entry.number) || "",
          })),
          appendix_table_count: tables.length,
          appendix_style_count: styles.length,
          offset,
          limit,
          next_offset: nextOffset,
          chapters: chapters.map((chapter) => ({
            kind: chapter.kind || "chapter",
            number: chapter.number || "",
            title: chapter.title || "",
            text: chapter.text || "",
          })),
          // Sections the city marks as deleted keep a heading but have no body.
          // They belong to navigation, so the table of contents lists them
          // instead of the parser reporting a lost structure (issue #50).
          deleted_headings: Array.isArray(law.deleted_headings) ? law.deleted_headings : [],
          resources: resources.map((resource) => formatResource(resource, law.source_url)),
          articles: page.map((article) => ({
            label: article.label,
            heading: article.heading || "",
            chapter: article.chapter || "",
            chapter_title: article.chapter_title || "",
            section: article.section || "",
            section_title: article.section_title || "",
          })),
          supplements: supplements.map((_, position) => supplementLabel(law, supplements, position)),
          appendix_tables: tables.map((table, position) => {
            const firstLine = String(table || "").split("\n")[0].trim();
            return (firstLine || `別表${position + 1}`).slice(0, 40);
          }),
          appendix_styles: styles.map((style, position) => {
            const firstLine = String(style || "").split("\n")[0].trim();
            return (firstLine || `様式${position + 1}`).slice(0, 40);
          }),
        },
        null,
        2
      )
    );
  }
  if (name === "get_unit") {
    rejectAsof(input);
    const lawId = requireCanonicalLawId(input.law_id);
    const rawKind = String(input.kind || "").trim();
    const kindAliases = {
      appendix_table: "appendix_table",
      beppyo: "appendix_table",
      table: "appendix_table",
      supplement: "supplement",
      suppl: "supplement",
      appendix_style: "appendix_style",
      style: "appendix_style",
      form: "appendix_style",
    };
    const kind = kindAliases[rawKind];
    if (!kind) throw invalidParams("kind must be appendix_table (or beppyo), supplement (or suppl), or appendix_style (or style)");
    const n = toPositiveInt(input.n);
    if (n === null) throw invalidParams("n must be a 1-based unit number");
    const law = await fetchPagesJson(env, `/api/laws/${lawId}.json`, { allowNotFound: true });
    if (!law) {
      return textResult(
        JSON.stringify({ law_id: lawId, found: false, reason: "not_found", message: "The published API has no law with this law_id." }, null, 2)
      );
    }
    const units =
      kind === "appendix_table"
        ? Array.isArray(law.appendix_tables)
          ? law.appendix_tables
          : []
        : kind === "appendix_style"
          ? Array.isArray(law.appendix_styles)
            ? law.appendix_styles
            : []
          : Array.isArray(law.supplements)
            ? law.supplements
            : [];
    if (n > units.length) {
      return textResult(
        JSON.stringify({ law_id: lawId, title: law.title, kind, n, found: false, available_n: units.map((_, position) => position + 1) }, null, 2)
      );
    }
    const text = String(units[n - 1] || "");
    const label =
      kind === "appendix_table"
        ? (text.split("\n")[0].trim() || `別表${n}`).slice(0, 40)
        : kind === "appendix_style"
          ? (text.split("\n")[0].trim() || `様式${n}`).slice(0, 40)
          : units.length > 1
            ? `附則${n}`
            : "附則";
    const unitResource =
      kind === "appendix_table" ? appendixResource(law, n - 1) : kind === "appendix_style" ? styleResource(law, n - 1, text) : null;
    const contentStatus =
      (kind === "appendix_table" || kind === "appendix_style") &&
      isExternalResourceOnly(
        text,
        unitResource,
        kind === "appendix_table",
        kind === "appendix_table" ? appendixFigureCount(law, n - 1) : 1
      )
        ? "external_resource_only"
        : "complete";
    // Appendix tables additionally carry the row/cell structure recovered
    // from the source HTML table (appendix_table_rows, parallel to
    // appendix_tables). text stays the flattened form for back-compat;
    // rows is present only when the published data carries structure.
    const tableRows =
      kind === "appendix_table" && Array.isArray(law.appendix_table_rows) ? law.appendix_table_rows[n - 1] : null;
    return textResult(
      JSON.stringify(
        {
          law_id: lawId,
          title: law.title,
          data_version: law.data_version || "",
          content_current_date: law.content_current_date || "",
          kind,
          n,
          unit_id: `${lawId}#${kind}-${n}`,
          label,
          found: true,
          text,
          ...(Array.isArray(tableRows) && tableRows.length ? { rows: tableRows } : {}),
          content_status: contentStatus,
          resource: formatResource(unitResource, law.source_url),
          source_url: law.source_url || "",
        },
        null,
        2
      )
    );
  }
  if (name === "search_laws_by_content") {
    const query = String(input.query || "").trim();
    if (!query) throw invalidParams("query is required");
    if (searchableText(query).length < MIN_QUERY_CHARS) {
      throw invalidParams(
        `query must contain at least ${MIN_QUERY_CHARS} searchable characters after normalization, because the body index stores bigrams only. Use a longer phrase such as 税金 instead of 税.`
      );
    }
    const terms = parseSearchTerms(query);
    if (!terms.length) throw invalidParams("query must contain searchable characters");
    const shortTerm = terms.find((term) => term.normalized.length < MIN_QUERY_CHARS);
    if (shortTerm) {
      throw invalidParams(
        `query term "${shortTerm.raw}" must contain at least ${MIN_QUERY_CHARS} searchable characters after normalization, because the body index stores bigrams only. Use a longer phrase such as 税金 instead of 税.`
      );
    }
    const limit = Math.min(Math.max(Number(input.limit) || 10, 1), 50);
    const operator = String(input.operator || "AND").toUpperCase() === "OR" ? "OR" : "AND";
    const rawScope = String(input.scope || "chunk").toLowerCase();
    const scope = rawScope === "law" ? "law" : "chunk";
    const groupBy = scope === "law" ? "law" : String(input.group_by || "chunk").toLowerCase() === "law" ? "law" : "chunk";
    const exact = input.exact === undefined ? true : input.exact !== false && String(input.exact) !== "false";
    const snippetWindow = Math.min(Math.max(Number(input.snippet_chars) || SNIPPET_WINDOW, MIN_SNIPPET_CHARS), MAX_SNIPPET_CHARS);
    const scopedLawId =
      input.law_id === undefined || input.law_id === null || String(input.law_id).trim() === ""
        ? ""
        : requireCanonicalLawId(input.law_id);

    if (scopedLawId) {
      const law = await fetchPagesJson(env, `/api/laws/${scopedLawId}.json`, { allowNotFound: true });
      if (!law) {
        return textResult(
          JSON.stringify(
            {
              query,
              law_id: scopedLawId,
              found: false,
              reason: "not_found",
              count: 0,
              pages_fetches: 1,
              completeness: "complete",
              truncated: false,
              truncation_reasons: [],
              results: [],
            },
            null,
            2
          )
        );
      }
      const units = lawUnits(law);
      const examined = units.map((unit) => {
        const haystack = normalizeWithMap(unitHaystackText(unit.label, unit.heading, unit.text));
        const matches = terms.map((term) => {
          const phrase = phraseMatchIn(haystack, term.normalized);
          if (phrase.found) return { term: term.raw, found: true, approximate: false, start: phrase.start, end: phrase.end };
          if (exact) {
            return {
              term: term.raw,
              found: false,
              approximate: false,
              start: -1,
              end: -1,
              boundaryRejected: Boolean(phrase.boundaryRejected),
            };
          }
          const loose = haystack.normalized.indexOf(term.normalized);
          if (loose >= 0) return { term: term.raw, found: true, approximate: true, start: loose, end: loose + term.normalized.length };
          const gramsOk = term.bigrams.length > 0 && term.bigrams.every((gram) => haystack.normalized.includes(gram));
          return { term: term.raw, found: gramsOk, approximate: true, start: -1, end: -1 };
        });
        return { unit, haystack, matches, matched: matches.filter((entry) => entry.found) };
      });
      const windowMatch = (entry, match) => ({
        term: match.term,
        startOrig: match.start >= 0 ? mapStartOrig(entry.haystack, match.start) : -1,
        endOrig: match.start >= 0 ? mapEndOrig(entry.haystack, match.end) : -1,
        approximate: Boolean(match.approximate),
      });
      let filteredOutExact = 0;
      let filteredOutNoTerm = 0;
      let truncated = false;
      let results = [];
      if (scope === "law") {
        const evidence = new Map();
        for (const entry of examined) {
          for (const match of entry.matched) {
            const matchType = match.approximate ? "approximate" : "exact";
            const existing = evidence.get(match.term);
            if (existing && (existing.match_type === "exact" || matchType === "approximate")) continue;
            const window = buildSearchWindow(entry.haystack, [windowMatch(entry, match)], snippetWindow);
            evidence.set(match.term, {
              term: match.term,
              label: entry.unit.label,
              heading: entry.unit.heading || "",
              kind: entry.unit.kind,
              unit_id: unitId(law.id, entry.unit),
              snippet: window.snippet,
              highlights: window.highlights,
              match_type: matchType,
              content_status: entry.unit.content_status || "complete",
              resource: formatResource(entry.unit.resource, law.source_url),
            });
          }
        }
        const evidenceList = [...evidence.values()];
        const first = evidenceList.find((item) => item.match_type === "exact") || evidenceList[0] || null;
        const satisfied = operator === "AND" ? terms.every((term) => evidence.has(term.raw)) : evidence.size > 0;
        if (satisfied && first) {
          // The headline snippet is the first evidence entry's snippet, so
          // shipping it again at the top level sends the same text twice.
          // Drop the top-level copy when a matches[] entry already carries
          // it byte-identically; unit_id above points at that entry.
          const firstDuplicated = evidenceList.some((item) => item.snippet === first.snippet);
          results = [
            {
              law_id: law.id,
              title: law.title,
              label: first.label,
              heading: first.heading,
              kind: first.kind,
              unit_id: first.unit_id,
              source_url: law.source_url || "",
              score: 1,
              ...(firstDuplicated ? {} : { snippet: first.snippet, highlights: first.highlights }),
              match_type: evidenceList.every((item) => item.match_type === "exact") ? "exact" : "approximate",
              content_status: first.content_status || "complete",
              resource: first.resource || null,
              matched_terms: evidenceList.map((item) => item.term),
              unmatched_terms: terms.map((term) => term.raw).filter((raw) => !evidence.has(raw)),
              matches: evidenceList,
            },
          ];
        }
        truncated = results.length > limit;
      } else {
        const qualifies = examined.filter((entry) => (operator === "AND" ? entry.matched.length === terms.length : entry.matched.length > 0));
        for (const entry of examined) {
          if (qualifies.includes(entry)) continue;
          if (entry.matched.length > 0 && exact) filteredOutExact += 1;
          // A term whose characters exist but sit inside a larger number was
          // rejected by the exact rule, not a term the law never mentions.
          else if (exact && entry.matches.some((match) => match.boundaryRejected)) filteredOutExact += 1;
          else filteredOutNoTerm += 1;
        }
        const scored = qualifies
          .map((entry) => ({
            entry,
            matchType: entry.matched.every((match) => !match.approximate) ? "exact" : "approximate",
            // An article whose heading names the term is normally the provision
            // that governs it, so heading matches form their own ranking tier
            // above raw term frequency (same idiom as exact-before-approximate).
            headingMatch: terms.some((term) => searchableText(entry.unit.heading || "").includes(term.normalized)),
            score: scoreUnit(entry.unit.text, terms.flatMap((term) => term.bigrams)),
          }))
          .sort(
            (a, b) =>
              (a.matchType === "exact" ? 0 : 1) - (b.matchType === "exact" ? 0 : 1) ||
              (b.headingMatch ? 1 : 0) - (a.headingMatch ? 1 : 0) ||
              b.score - a.score ||
              a.entry.unit.label.localeCompare(b.entry.unit.label)
          );
        truncated = scored.length > limit;
        results = scored.slice(0, limit).map(({ entry, score, headingMatch }) => {
          const window = buildSearchWindow(entry.haystack, entry.matched.map((match) => windowMatch(entry, match)), snippetWindow);
          return {
            law_id: law.id,
            title: law.title,
            label: entry.unit.label,
            heading: entry.unit.heading || "",
            kind: entry.unit.kind,
            unit_index: entry.unit.unitIndex,
            unit_id: unitId(law.id, entry.unit),
            snippet: window.snippet,
            highlights: window.highlights,
            source_url: law.source_url || "",
            score,
            heading_match: headingMatch,
            match_type: entry.matched.every((match) => !match.approximate) ? "exact" : "approximate",
            content_status: entry.unit.content_status || "complete",
            resource: formatResource(entry.unit.resource, law.source_url),
            matched_terms: entry.matched.map((match) => match.term),
            unmatched_terms: terms.map((term) => term.raw).filter((raw) => !entry.matched.some((match) => match.term === raw)),
          };
        });
      }
      return textResult(
        JSON.stringify(
          {
            query,
            law_id: scopedLawId,
            operator,
            scope,
            group_by: groupBy,
            exact,
            data_version: law.data_version || "",
            content_current_date: law.content_current_date || "",
            count: results.length,
            limit,
            pages_fetches: 1,
            candidates: examined.length,
            candidates_examined: examined.length,
            filtered_out_exact: filteredOutExact,
            filtered_out_no_term: filteredOutNoTerm,
            completeness: truncated ? "partial" : "complete",
            truncated,
            truncation_reasons: truncated ? ["result_limit"] : [],
            index_cap_reached: false,
            capped_terms: [],
            completeness_note: "Single-ordinance search reads the full published law JSON; the global bigram posting cap does not apply, but the display limit can still hide further matches in this ordinance.",
            results,
          },
          null,
          2
        )
      );
    }

    const budget = { used: 0 };
    const reasons = new Set();
    const manifest = await loadSearchManifest(env);
    budget.used += 1;
    if (!manifest) {
      throw new ToolExecutionError(
        "本文検索インデックス未公開: /api/search/manifest.json returned 404. Run the Pages workflow with full_build=true so the bigram TF-IDF index is published before the Worker serves search_laws_by_content."
      );
    }
    const dataVersion = String(manifest.data_version || "");
    const chunkShardSize = Number(manifest.chunk_shard_size) || CHUNK_SHARD_SIZE;
    const countedFetch = async (path, cacheBust) => {
      if (budget.used >= MAX_PAGES_FETCHES) {
        reasons.add("pages_fetch_budget");
        return null;
      }
      budget.used += 1;
      return fetchPagesJson(env, path, { cacheBust });
    };
    const loadVersioned = async (path) => {
      const data = await countedFetch(path);
      if (!data) return null;
      if (!dataVersion || data.data_version === undefined || data.data_version === dataVersion) return data;
      const retried = await countedFetch(path, dataVersion);
      if (retried && retried.data_version === dataVersion) return retried;
      throw new ToolExecutionError(
        `search index version mismatch: ${path} reports data_version=${data && data.data_version}, manifest expects ${dataVersion}. Re-run the Pages workflow with full_build=true so every posting and chunk shard is republished, then retry.`
      );
    };

    const gramShards = new Map();
    for (const term of terms) {
      for (const gram of term.bigrams) {
        if (!gramShards.has(gram)) gramShards.set(gram, fnv1a32(gram) % POSTING_SHARD_COUNT);
      }
    }
    const shardGramCount = new Map();
    for (const shard of gramShards.values()) shardGramCount.set(shard, (shardGramCount.get(shard) || 0) + 1);
    const allShardIds = [...shardGramCount.keys()].sort(
      (a, b) => shardGramCount.get(b) - shardGramCount.get(a) || a - b
    );
    const shardIds = allShardIds.slice(0, MAX_POSTING_SHARDS).sort((a, b) => a - b);
    if (allShardIds.length > MAX_POSTING_SHARDS) reasons.add("posting_shard_limit");
    const maxPostingsPerTerm = Number(manifest.max_postings_per_term) > 0 ? Number(manifest.max_postings_per_term) : null;
    const cappedGrams = new Set();
    const scores = new Map();
    const gramChunks = new Map();
    for (const shard of shardIds) {
      if (budget.used >= MAX_PAGES_FETCHES) {
        reasons.add("pages_fetch_budget");
        break;
      }
      const data = await loadVersioned(`/api/search/postings-${String(shard).padStart(2, "0")}.json`);
      if (!data) break;
      const postings = data && typeof data === "object" ? data.terms || {} : {};
      for (const [gram, shardId] of gramShards) {
        if (shardId !== shard) continue;
        const entries = Array.isArray(postings[gram]) ? postings[gram] : [];
        if (maxPostingsPerTerm !== null && entries.length >= maxPostingsPerTerm) cappedGrams.add(gram);
        const chunks = new Set();
        for (const entry of entries) {
          if (!Array.isArray(entry) || entry.length < 2) continue;
          const [index, score] = entry;
          scores.set(index, (scores.get(index) || 0) + Number(score || 0));
          chunks.add(index);
        }
        gramChunks.set(gram, chunks);
      }
    }
    // Resolve each term's gram sets once: the previous version allocated a Set
    // per gram and per candidate, twice, on every call (issue #78).
    const termGramLookups = terms.map((term) => term.bigrams.map((gram) => gramChunks.get(gram)));
    const gramComplete = (index) =>
      termGramLookups.every(
        (lookups) => lookups.length > 0 && lookups.every((chunks) => Boolean(chunks) && chunks.has(index))
      );
    const ranked = [...scores.entries()]
      .sort((a, b) => b[1] - a[1] || a[0] - b[0])
      .map(([index]) => index);
    // Candidates holding every bigram of every term are cheap to verify and far
    // more likely to satisfy AND, so they are walked before coincidental hits.
    // One pass keeps the same order without filtering twice.
    const completeIndexes = [];
    const partialIndexes = [];
    for (const index of ranked) {
      if (gramComplete(index)) completeIndexes.push(index);
      else partialIndexes.push(index);
    }
    const rankedIndexes = [...completeIndexes, ...partialIndexes];
    const byShard = new Map();
    for (const index of rankedIndexes) {
      const shard = Math.floor(index / chunkShardSize);
      if (!byShard.has(shard)) byShard.set(shard, []);
      byShard.get(shard).push(index);
    }
    // A fetch costs one subrequest whatever it returns, so shards holding the
    // most candidates are read first and the budget buys more examined chunks.
    const shardOrder = [...byShard.entries()].sort((a, b) => b[1].length - a[1].length || a[0] - b[0]).map(([shard]) => shard);
    const chunkCache = new Map();
    const results = [];
    const lawGroups = new Map();
    const satisfiedLawGroups = new Map();
    const chunkBestByLaw = new Map();
    const perLaw = new Map();
    const done = new Set();
    let walked = 0;
    let filteredOutExact = 0;
    let filteredOutNoTerm = 0;
    let skippedPerLaw = 0;

    const loadChunkShard = async (shard) => {
      if (chunkCache.has(shard)) return chunkCache.get(shard);
      const data = await loadVersioned(`/api/search/chunks-${String(shard).padStart(3, "0")}.json`);
      if (!data) return null;
      const byIndex = new Map();
      for (const row of Array.isArray(data.chunks) ? data.chunks : []) byIndex.set(row.i, row);
      chunkCache.set(shard, byIndex);
      return byIndex;
    };

    const dropCandidate = (rejectedByExact) => {
      if (rejectedByExact) filteredOutExact += 1;
      else filteredOutNoTerm += 1;
    };

    const evaluateChunk = (index, row) => {
      const body = String(row.text || row.snippet || "");
      const raw = unitHaystackText(row.label, row.heading, body);
      const hasText = Boolean(row.text);
      const rejectedByExact = exact && hasText;
      // Cheap first pass: native string work only, so candidates that cannot
      // hold a term are dropped before the per-character mapping loop runs.
      // That is what keeps wide AND queries inside the Worker CPU budget
      // (issue #67) instead of returning HTTP 503.
      const flat = searchableText(raw);
      const candidates = [];
      for (const term of terms) {
        if (hasText && flat.indexOf(term.normalized) >= 0) {
          candidates.push(term);
          continue;
        }
        const gramsOk = term.bigrams.length > 0 && term.bigrams.every((gram) => flat.includes(gram));
        if ((!exact || !hasText) && gramsOk) {
          candidates.push(term);
          continue;
        }
        if (operator === "AND" && scope === "chunk") {
          dropCandidate(rejectedByExact);
          return;
        }
      }
      if (!candidates.length) {
        dropCandidate(rejectedByExact);
        return;
      }

      const haystack = normalizeWithMap(raw);
      const verified = candidates.map((term) => {
        // Phrase verification runs first even when exact=false, so a chunk that
        // really contains the phrase keeps match_type=exact instead of being
        // reported approximate or dropped (issue #63).
        const phrase = phraseMatchIn(haystack, term.normalized);
        if (phrase.found) return { raw: term.raw, found: true, approximate: false, start: phrase.start, end: phrase.end };
        if (rejectedByExact) return { raw: term.raw, found: false, approximate: false, start: -1, end: -1 };
        // The candidate reached this point because every bigram of the term is
        // present, so exact=false must keep it as an approximate hit even when
        // the phrase never occurs contiguously (the 600点/500万円 shape from
        // issue #52). There is simply no highlight position for it.
        const loose = haystack.normalized.indexOf(term.normalized);
        if (loose < 0) return { raw: term.raw, found: true, approximate: true, start: -1, end: -1 };
        return { raw: term.raw, found: true, approximate: true, start: loose, end: loose + term.normalized.length };
      });
      const matched = verified.filter((entry) => entry.found);
      // A candidate can hold every bigram without the phrase, which is exactly
      // the 600点/500万円 trap in issue #52.
      if (!matched.length) {
        dropCandidate(rejectedByExact);
        return;
      }
      if (scope === "chunk" && operator === "AND" && matched.length !== terms.length) {
        dropCandidate(rejectedByExact);
        return;
      }
      const score = Math.round((scores.get(index) || 0) * 10000) / 10000;
      // A chunk whose article heading names the term is normally the provision
      // that governs it; TF-IDF alone ranks incidental frequent mentions
      // higher, so heading matches get their own tier in the final sort.
      const headingMatch = terms.some((term) => searchableText(row.heading || "").includes(term.normalized));
      const termMatches = matched.map((entry) => ({
        term: entry.raw,
        startOrig: entry.start >= 0 ? mapStartOrig(haystack, entry.start) : -1,
        endOrig: entry.start >= 0 ? mapEndOrig(haystack, entry.end) : -1,
        approximate: Boolean(entry.approximate),
      }));
      const resultMatchType = matched.every((entry) => !entry.approximate) ? "exact" : "approximate";

      if (scope === "law") {
        const lawId = row.law_id;
        if (!lawGroups.has(lawId)) {
          lawGroups.set(lawId, { law_id: lawId, title: row.title, source_url: row.source_url || "", score, matches: new Map() });
        }
        const group = lawGroups.get(lawId);
        group.score = Math.max(group.score, score);
        for (const entry of matched) {
          const nextMatchType = entry.approximate ? "approximate" : "exact";
          const existing = group.matches.get(entry.raw);
          // Per-term heading match: this evidence entry is about entry.raw, so
          // it is flagged only when the heading names that term, not any term.
          const termObject = terms.find((term) => term.raw === entry.raw);
          const entryHeadingMatch = termObject ? searchableText(row.heading || "").includes(termObject.normalized) : headingMatch;
          const better =
            !existing ||
            (existing.match_type === "approximate" && nextMatchType === "exact") ||
            (existing.match_type === nextMatchType && !existing.heading_match && entryHeadingMatch) ||
            (existing.match_type === nextMatchType && Boolean(existing.heading_match) === entryHeadingMatch && score > existing._score);
          if (!better) continue;
          const window = buildSearchWindow(
            haystack,
            termMatches.filter((match) => match.term === entry.raw),
            snippetWindow
          );
          group.matches.set(entry.raw, {
            term: entry.raw,
            label: row.label,
            heading: row.heading || "",
            heading_match: entryHeadingMatch,
            kind: row.kind || "",
            unit_id: unitId(lawId, { label: row.label, kind: row.kind, unitIndex: row.unit_index }),
            snippet: window.snippet,
            highlights: window.highlights,
            match_type: nextMatchType,
            content_status: row.content_status || "complete",
            resource: formatResource(row.resource, row.source_url),
            _score: score,
          });
        }
        const satisfied =
          operator === "AND" ? terms.every((term) => group.matches.has(term.raw)) : group.matches.size > 0;
        if (satisfied) satisfiedLawGroups.set(lawId, group);
        return;
      }

      if (groupBy === "law") {
        const prev = chunkBestByLaw.get(row.law_id);
        const better =
          !prev ||
          (prev.match_type === "approximate" && resultMatchType === "exact") ||
          (prev.match_type === resultMatchType && !prev.heading_match && headingMatch) ||
          (prev.match_type === resultMatchType && Boolean(prev.heading_match) === headingMatch && score > prev.score);
        if (!better) return;
        const window = buildSearchWindow(haystack, termMatches, snippetWindow);
        chunkBestByLaw.set(row.law_id, {
          law_id: row.law_id,
          title: row.title,
          label: row.label,
          heading: row.heading || "",
          heading_match: headingMatch,
          kind: row.kind || "",
          unit_id: unitId(row.law_id, { label: row.label, kind: row.kind, unitIndex: row.unit_index }),
          source_url: row.source_url || "",
          score,
          snippet: window.snippet,
          highlights: window.highlights,
          match_type: resultMatchType,
          content_status: row.content_status || "complete",
          resource: formatResource(row.resource, row.source_url),
          matched_terms: matched.map((entry) => entry.raw),
          unmatched_terms: terms.map((term) => term.raw).filter((raw) => !matched.some((entry) => entry.raw === raw)),
        });
        return;
      }

      const count = perLaw.get(row.law_id) || 0;
      if (count >= MAX_RESULTS_PER_LAW) {
        skippedPerLaw += 1;
        return;
      }
      perLaw.set(row.law_id, count + 1);
      const window = buildSearchWindow(haystack, termMatches, snippetWindow);
      results.push({
        law_id: row.law_id,
        title: row.title,
        label: row.label,
        heading: row.heading || "",
        heading_match: headingMatch,
        kind: row.kind || "",
        source_url: row.source_url || "",
        score,
        snippet: window.snippet,
        highlights: window.highlights,
        match_type: resultMatchType,
        content_status: row.content_status || "complete",
        resource: formatResource(row.resource, row.source_url),
        matched_terms: matched.map((entry) => entry.raw),
        unmatched_terms: terms.map((term) => term.raw).filter((raw) => !matched.some((entry) => entry.raw === raw)),
      });
    };

    const collectTarget = Math.min(limit * 3, 60);
    // With exact:false, approximate hits must not crowd out the exact hits that
    // later shards still hold. Keep walking until enough *exact* results are
    // collected, but cap the approximate filler so a query with no exact hit at
    // all does not spend the whole fetch budget (issues #79, #78).
    const approximateFillerCap = collectTarget * 4;
    const collectedEnough = () => {
      if (scope === "law") {
        if (satisfiedLawGroups.size < collectTarget) return false;
        if (exact) return true;
        let exactCount = 0;
        for (const group of satisfiedLawGroups.values()) {
          if ([...group.matches.values()].every((item) => item.match_type === "exact")) exactCount += 1;
        }
        return exactCount >= collectTarget || satisfiedLawGroups.size >= approximateFillerCap;
      }
      if (groupBy === "law") {
        if (chunkBestByLaw.size < collectTarget) return false;
        if (exact) return true;
        let exactCount = 0;
        for (const entry of chunkBestByLaw.values()) {
          if (entry.match_type === "exact") exactCount += 1;
        }
        return exactCount >= collectTarget || chunkBestByLaw.size >= approximateFillerCap;
      }
      if (results.length < collectTarget) return false;
      if (exact) return true;
      const exactCount = results.filter((row) => row.match_type === "exact").length;
      return exactCount >= collectTarget || results.length >= approximateFillerCap;
    };
    for (const shard of shardOrder) {
      if (collectedEnough()) break;
      if (walked >= MAX_CANDIDATES_WALKED) {
        reasons.add("candidate_scan_limit");
        break;
      }
      const shardRows = await loadChunkShard(shard);
      if (!shardRows) {
        reasons.add("pages_fetch_budget");
        break;
      }
      // One shard holds up to 500 chunks, so evaluating every candidate in it
      // keeps the fetch budget for coverage instead of repeat downloads.
      for (const mate of byShard.get(shard) || []) {
        if (done.has(mate)) continue;
        if (collectedEnough()) break;
        if (walked >= MAX_CANDIDATES_WALKED) {
          reasons.add("candidate_scan_limit");
          break;
        }
        const row = shardRows.get(mate);
        done.add(mate);
        if (!row) continue;
        walked += 1;
        evaluateChunk(mate, row);
      }
      // Each shard is visited once, so holding it after the walk only keeps up
      // to 500 full chunk texts alive for nothing (issue #67).
      chunkCache.delete(shard);
    }
    if (scope === "law") {
      for (const group of satisfiedLawGroups.values()) {
        const rawMatches = [...group.matches.values()];
        // The headline entry stays the best-scoring evidence overall: the
        // heading tier already decided which chunk represents each term in
        // matches[], and demoting a resource-bearing appendix entry here
        // would drop its resource from the response entirely.
        const primary =
          [...rawMatches].sort(
            (a, b) =>
              (a.match_type === "exact" ? 0 : 1) - (b.match_type === "exact" ? 0 : 1) ||
              b._score - a._score
          )[0] || rawMatches[0];
        const groupMatches = rawMatches.map(({ _score, ...clean }) => clean);
        // The headline snippet is the primary match's snippet, so shipping
        // it again at the top level sends the same text twice in every
        // scope=law result. Drop the top-level copy when a matches[] entry
        // already carries it byte-identically; unit_id above points at
        // that entry, and matches[] stays the evidence array.
        const primaryDuplicated = groupMatches.some((item) => item.snippet === primary.snippet);
        results.push({
          law_id: group.law_id,
          title: group.title,
          label: primary.label,
          heading: primary.heading || "",
          heading_match: Boolean(primary.heading_match),
          kind: primary.kind || "",
          unit_id: primary.unit_id,
          source_url: group.source_url,
          score: group.score,
          ...(primaryDuplicated ? {} : { snippet: primary.snippet, highlights: primary.highlights }),
          match_type: groupMatches.every((item) => item.match_type === "exact") ? "exact" : "approximate",
          content_status: primary.content_status || "complete",
          resource: primary.resource || null,
          matched_terms: [...group.matches.keys()],
          unmatched_terms: terms.map((term) => term.raw).filter((raw) => !group.matches.has(raw)),
          matches: groupMatches,
        });
      }
    } else if (groupBy === "law") {
      for (const entry of chunkBestByLaw.values()) {
        results.push(entry);
      }
    }
    if (skippedPerLaw > 0 && results.length < limit) reasons.add("max_results_per_law");
    // Exact evidence outranks approximate evidence regardless of score: an
    // appendix boosted approximate hit must not sit above the article that
    // actually contains the phrase (issue #79). Within a match_type tier, an
    // article whose heading names the term outranks body-only mentions: the
    // heading is the provision that governs the term, while TF-IDF alone
    // rewards incidental frequency.
    results.sort(
      (a, b) =>
        (a.match_type === "exact" ? 0 : 1) - (b.match_type === "exact" ? 0 : 1) ||
        (b.heading_match ? 1 : 0) - (a.heading_match ? 1 : 0) ||
        b.score - a.score ||
        String(a.law_id).localeCompare(String(b.law_id))
    );
    if (results.length > limit) {
      results.length = limit;
      reasons.add("result_limit");
    }
    const truncationReasons = [...reasons];
    // Only fetch/scan caps mean "some evidence was never examined"; the display
    // limit and the per-law cap mean "more matches exist than shown".
    const coverageReasons = truncationReasons.filter(
      (reason) => reason === "pages_fetch_budget" || reason === "candidate_scan_limit" || reason === "posting_shard_limit"
    );
    const cappedTerms = terms.filter((term) => term.bigrams.some((gram) => cappedGrams.has(gram))).map((term) => term.raw);
    const indexCapReached = cappedTerms.length > 0;
    // A zero-hit AND over several terms gets loosening advice even when no
    // cap fired: each term may exist on its own while never co-occurring,
    // and without guidance the caller cannot tell that from a true absence.
    const zeroHitAnd = results.length === 0 && operator === "AND" && terms.length > 1;
    const suggestedNextParts = [];
    if (indexCapReached) {
      suggestedNextParts.push(
        "At least one query term reached the prebuilt index posting cap (see capped_terms), so this global ranking can bury the ordinance that actually governs the term. Retry with law_id to scope the search to one ordinance (find candidate IDs with search_laws_by_title), raise limit, or set group_by=law to see the best hit per ordinance."
      );
    }
    if (zeroHitAnd) {
      suggestedNextParts.push(
        "No chunk or ordinance matched all terms together, though each term may appear on its own. Loosen the query: drop a term and retry, scope the search with law_id to one ordinance (find candidate IDs with search_laws_by_title), or try scope=law so the terms only need to co-occur within one ordinance rather than one chunk."
      );
    }
    const completenessNote =
      coverageReasons.length > 0 && indexCapReached
        ? "Coverage is partial in two independent ways: this call stopped at a fetch/scan/shard budget, and at least one query term reached the prebuilt index posting cap (max_postings_per_term). Absence in the results is not proof that no ordinance contains the term."
        : coverageReasons.length > 0
          ? "Coverage is partial because this call stopped at a fetch/scan/shard budget. Absence in the results is not proof that no ordinance contains the term."
          : indexCapReached
            ? `This call examined every candidate its budgets allowed, but the prebuilt index itself is capped: at least one query term reached max_postings_per_term=${maxPostingsPerTerm} (and at most 3 postings per law per term), so matches outside the indexed top postings cannot appear. See capped_terms; do not treat absence as corpus-wide proof.`
            : "This call examined every candidate allowed by its budgets, and no queried term reached the prebuilt index posting cap.";
    const indexCaps = {
      posting_terms: manifest.posting_terms ?? null,
      posting_entries: manifest.posting_entries ?? null,
      max_postings_per_term: manifest.max_postings_per_term ?? null,
      max_postings_per_law_per_term: manifest.max_postings_per_law_per_term ?? null,
      pages_fetch_limit: MAX_PAGES_FETCHES,
      candidate_scan_limit: MAX_CANDIDATES_WALKED,
      posting_shard_limit: MAX_POSTING_SHARDS,
      snippet_window_chars: snippetWindow,
    };
    return textResult(
      JSON.stringify(
        {
          query,
          terms: terms.map((term) => term.raw),
          operator,
          scope,
          group_by: groupBy,
          exact,
          data_version: dataVersion,
          count: results.length,
          limit,
          pages_fetches: budget.used,
          candidates: rankedIndexes.length,
          candidates_examined: walked,
          filtered_out_no_term: filteredOutNoTerm,
          filtered_out_exact: filteredOutExact,
          skipped_per_law: skippedPerLaw,
          completeness: coverageReasons.length > 0 || indexCapReached ? "partial" : "complete",
          truncated: truncationReasons.length > 0,
          truncation_reasons: truncationReasons,
          index_cap_reached: indexCapReached,
          capped_terms: cappedTerms,
          completeness_note: completenessNote,
          ...(suggestedNextParts.length > 0 ? { suggested_next: suggestedNextParts.join(" ") } : {}),
          index_caps: indexCaps,
          results,
        },
        null,
        2
      )
    );
  }
  throw invalidParams(`Unknown tool: ${name}`);
}

const TOOLS = [
  {
    name: "reiki_status",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Start here when freshness matters. Return the published static API meta and health (generation time, content_current_date, data version, law count, failure count) and whether the body-search index is published. All tools in this server are read-only and serve only the currently published version; asof is rejected wherever it appears.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
  },
  {
    name: "search_laws_by_title",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Search Higashimatsushima ordinances by title keyword, ordinance number, law ID, or classification fragment. This is an entry-point search only: it reads the lightweight title index and returns summaries only (id, title, ordinance number, classification, article count, source_url), never bodies. Confirm any body text with get_toc followed by get_article or get_unit, or get_law only for a short ordinance or one with article_count 0 and body text.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Title keyword, ordinance number, or law ID fragment" },
        limit: { type: "number", description: "Maximum results, 1 to 50. Default 10." },
      },
      required: ["query"],
      additionalProperties: false,
    },
  },
  {
    name: "search_laws_by_content",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Two-stage body search over Higashimatsushima ordinances: bigram TF-IDF postings generate candidates, then each candidate chunk is verified against its full text. exact=true (default) keeps only chunks where every query term appears as a contiguous phrase, and a phrase that starts or ends with a digit must sit on a number boundary, so 600万円 does not match inside 3,600万円. exact=false still reports contiguous matches as match_type=exact and labels bigram-only hits approximate. Returns snippet with highlights, match_type, matched/unmatched terms, and completeness counters. Within a match_type tier, results whose article heading contains a query term (heading_match=true) rank above body-only mentions. Scores are normalized per call and are not comparable across calls. When index_cap_reached is true, a suggested_next field recommends how to scope the search so the governing ordinance is not buried. Results are bounded: at most 50 postings per term in the index, 3 chunks per law per term, 46 Pages fetches and 300 examined candidates per call. scope=chunk requires all terms in one chunk; scope=law aggregates per ordinance and returns matches[] with the evidence chunk for each term; in scope=law results the top-level snippet is omitted when it would duplicate a matches[] entry byte-for-byte (the result's unit_id identifies that entry), so read the representative snippet from matches[]. law_id restricts the search to one ordinance and reports the scope it actually applied. Snippets are excerpts only: confirm quoted text with get_article, get_unit, or get_law for a short or body-only ordinance. completeness is partial whenever this call stopped at a fetch/scan budget OR a term reached the prebuilt 50-posting index cap (index_cap_reached); capped_terms and completeness_note give the detail. A multi-term AND query with zero hits returns suggested_next with ways to loosen or scope the query, whether or not a cap was reached.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Japanese keyword query with at least 2 characters; space-separated terms, e.g. 随意契約 600万円" },
        limit: { type: "number", description: "Maximum results, 1 to 50. Default 10." },
        law_id: { type: "string", description: "Restrict the search to one ordinance, e.g. r122RG00000070" },
        operator: { type: "string", enum: ["AND", "OR"], description: "How multiple terms combine. Default AND." },
        scope: { type: "string", enum: ["chunk", "law"], description: "chunk: all terms in the same chunk. law: all terms somewhere in the same ordinance. Default chunk." },
        group_by: { type: "string", enum: ["chunk", "law"], description: "Collapse results per ordinance. Default chunk (law when scope=law)." },
        exact: { type: "boolean", description: "Verify each term as a contiguous phrase in the chunk text. Default true; false keeps bigram-only matches labelled approximate." },
        snippet_chars: { type: "number", description: "Snippet window size in characters, 80 to 800. Default 280. The window is centred on the match, not on the start of the chunk." },
      },
      required: ["query"],
      additionalProperties: false,
    },
  },
  {
    name: "get_law",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Fetch one ordinance in full only when it is short, or when article_count is 0 and the whole text lives in body_text/preamble (guidelines and similar). For an ordinance with many articles this response can be hundreds of kilobytes; use get_toc first, then get_article or get_unit for the needed part. Returns articles, paragraphs, items, supplements, appendix tables, appendix styles and history by law ID such as r122RG00000002. Only the currently published version is available; asof is rejected.",
    inputSchema: {
      type: "object",
      properties: {
        law_id: { type: "string", description: "Law ID matching ^r\\d+RG\\d+$ (case insensitive)" },
        asof: { type: "string", description: "Unsupported: the service publishes only the current version" },
      },
      required: ["law_id"],
      additionalProperties: false,
    },
  },
  {
    name: "get_article",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Fetch one article of an ordinance as confirmed body text for citation. article_label is normalized: 第１条, 1, 36の3の2, 第36条-3-2 and kanji forms such as 第二十三条 are accepted in addition to the exact label. Optionally select one paragraph (paragraph=2) and one item (item=2, requires paragraph) instead of the whole article; the response keeps the same articles[] shape, narrowed to the selection and marked with a top-level selected field. Every response carries source_url, data_version and content_current_date. By default each article's duplicate joined plain text field is omitted when structured paragraphs are present; set include_plain_text=true to include it as well.",
    inputSchema: {
      type: "object",
      properties: {
        law_id: { type: "string", description: "Law ID matching ^r\\d+RG\\d+$" },
        article_label: { type: "string", description: "Article label such as 第1条; normalized forms such as 第１条, 1, 36の3の2, 第36条-3-2 and 第二十三条 are also accepted" },
        paragraph: { type: "number", description: "Optional paragraph number such as 2" },
        item: { type: "number", description: "Optional item number such as 2. Requires paragraph." },
        include_plain_text: { type: "boolean", description: "Default false. Set true to also include each article's duplicate joined text field; when structured paragraphs are present the text field only repeats them, so it is omitted by default to save tokens." },
        asof: { type: "string", description: "Unsupported: the service publishes only the current version" },
      },
      required: ["law_id", "article_label"],
      additionalProperties: false,
    },
  },
  {
    name: "get_toc",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Use this before get_article or get_unit on any ordinance whose size you do not know. Return the table of contents of one ordinance: source_url, article labels and headings with offset/limit pagination, plus supplement, appendix table and appendix_style (form) counts and labels. Supplement labels carry their amendment date and ordinance number where the supplement states them, and a history array lists every amendment (date + number) so the amendment trail is browsable without fetching each supplement. Also reports has_body_text, body_text_chars, preamble_count and body_text_preview, so an ordinance whose whole text lives in body_text/preamble (article_count 0) is distinguishable from an empty one: read those with get_law. resources carry both relative href/image_url and resolved href_url/image_full_url.",
    inputSchema: {
      type: "object",
      properties: {
        law_id: { type: "string", description: "Law ID matching ^r\\d+RG\\d+$" },
        offset: { type: "number", description: "Article offset, default 0" },
        limit: { type: "number", description: "Articles per page, 1 to 200. Default 60." },
        asof: { type: "string", description: "Unsupported: the service publishes only the current version" },
      },
      required: ["law_id"],
      additionalProperties: false,
    },
  },
  {
    name: "get_unit",
    annotations: READ_ONLY_ANNOTATIONS,
    description:
      "Fetch one appendix table, supplement, or appendix style (form) of an ordinance as confirmed body text without loading the whole ordinance: kind=appendix_table (aliases beppyo, table), supplement (alias suppl), or appendix_style (aliases style, form), with a 1-based n matching get_toc counts. For kind=appendix_table, the response also carries rows (an array of rows, each an array of cell strings, recovered from the source HTML table; a cell with several paragraphs joins them with newlines, and span cells appear once in their source row) when the published data carries the table structure; text remains the flattened newline-joined form. The response carries source_url and, for a downloadable form/table, resource with both the published relative href/image_url and resolved href_url/image_full_url; content_status=external_resource_only means the body lives in that file.",
    inputSchema: {
      type: "object",
      properties: {
        law_id: { type: "string", description: "Law ID matching ^r\\d+RG\\d+$" },
        kind: { type: "string", description: "appendix_table (beppyo, table), supplement (suppl), or appendix_style (style, form)" },
        n: { type: "number", description: "1-based unit number" },
        asof: { type: "string", description: "Unsupported: the service publishes only the current version" },
      },
      required: ["law_id", "kind", "n"],
      additionalProperties: false,
    },
  },
];

async function handleMcpImpl(request, env, enforceAuth) {
  if (request.method === "GET") {
    if ((request.headers.get("accept") || "").indexOf("text/event-stream") !== -1) {
      return new Response(null, { status: 405, headers: { Allow: "POST, OPTIONS" } });
    }
    return jsonResponse({
      name: "higashimatsushima-reiki-mcp",
      transport: "streamable-http (stateless JSON-RPC over POST)",
      protocolVersion: PROTOCOL_VERSION,
      tools: TOOLS.map((tool) => tool.name),
      pages_base: pagesBase(env),
    });
  }
  if (request.method !== "POST") {
    return jsonResponse({ error: "Method not allowed. Use POST for JSON-RPC." }, 405);
  }
  if (enforceAuth) {
    // Fail closed (SPEC §3.3): this handler is the legacy fallback reached
    // when the OAuth layer or its KV binding is unavailable, so an unset
    // AUTH_TOKEN must refuse instead of serving POST /mcp. The
    // OAuth-validated path (handleMcpCore) passes enforceAuth=false.
    if (!env || !env.AUTH_TOKEN) {
      logEvent("auth_configuration_error", { config: "AUTH_TOKEN", reason: "unset" });
      return jsonResponse({ jsonrpc: "2.0", id: null, error: { code: -32001, message: "Unauthorized: server authentication is not configured" } }, 503);
    }
    const authorization = request.headers.get("authorization") || "";
    if (!(await bearerOk(authorization, env.AUTH_TOKEN))) {
      return jsonResponse({ jsonrpc: "2.0", id: null, error: { code: -32001, message: "Unauthorized: missing or invalid Bearer token" } }, 401);
    }
  }
  let payload;
  try {
    payload = await request.json();
  } catch {
    return jsonResponse({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error: body must be JSON" } }, 400);
  }
  if (Array.isArray(payload) && payload.length === 0) {
    return jsonResponse({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request: empty batch" } });
  }
  const messages = Array.isArray(payload) ? payload : [payload];
  const responses = [];
  for (const message of messages) {
    if (!message || typeof message !== "object" || Array.isArray(message)) {
      responses.push({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request: expected a JSON-RPC object" } });
      continue;
    }
    const hasValidId = !("id" in message) || message.id === null || typeof message.id === "string" || typeof message.id === "number";
    const responseId = hasValidId && "id" in message ? message.id : null;
    if (!hasValidId) {
      responses.push({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request: id must be a string, number, or null" } });
      continue;
    }
    if (message.jsonrpc !== "2.0" || typeof message.method !== "string" || !message.method) {
      responses.push({ jsonrpc: "2.0", id: responseId, error: { code: -32600, message: "Invalid Request: jsonrpc must be \"2.0\" and method must be a string" } });
      continue;
    }
    if (!("id" in message)) {
      continue;
    }
    const id = message.id;
    const method = message.method;
    try {
      if (method === "initialize") {
        responses.push({
          jsonrpc: "2.0",
          id,
          result: {
            protocolVersion: PROTOCOL_VERSION,
            capabilities: { tools: {} },
            serverInfo: { name: SERVER_NAME, version: SERVER_VERSION },
          },
        });
      } else if (method === "ping") {
        responses.push({ jsonrpc: "2.0", id, result: {} });
      } else if (method === "tools/list") {
        responses.push({ jsonrpc: "2.0", id, result: { tools: TOOLS } });
      } else if (method === "tools/call") {
        const params = message.params;
        if (!params || typeof params !== "object" || Array.isArray(params) || typeof params.name !== "string" || !params.name) {
          throw invalidParams("tools/call params.name is required");
        }
        if (params.arguments !== undefined && (typeof params.arguments !== "object" || params.arguments === null || Array.isArray(params.arguments))) {
          throw invalidParams("tools/call params.arguments must be an object");
        }
        try {
          const result = await callTool(env, params.name, params.arguments || {});
          responses.push({ jsonrpc: "2.0", id, result });
        } catch (error) {
          if (error instanceof ToolExecutionError) {
            responses.push({ jsonrpc: "2.0", id, result: errorTextResult(error.message) });
          } else {
            throw error;
          }
        }
      } else {
        responses.push({ jsonrpc: "2.0", id, error: { code: -32601, message: `Method not found: ${method}` } });
      }
    } catch (error) {
      if (error instanceof ProtocolError) {
        responses.push({ jsonrpc: "2.0", id, error: { code: error.code, message: error.message } });
      } else if (error instanceof ToolExecutionError) {
        responses.push({ jsonrpc: "2.0", id, result: errorTextResult(error.message) });
      } else {
        responses.push({ jsonrpc: "2.0", id, error: { code: -32603, message: error instanceof Error ? error.message : String(error) } });
      }
    }
  }
  if (!responses.length) {
    return new Response(null, { status: 202, headers: { "Access-Control-Allow-Origin": "*" } });
  }
  return jsonResponse(Array.isArray(payload) ? responses : responses[0]);
}

// Legacy entry point: the pre-OAuth MCP handler, static Bearer gate included.
function handleMcp(request, env) {
  return handleMcpImpl(request, env, true);
}

// OAuth entry point: the provider has already validated the access token (or
// the wrapper below validated the static Bearer), so no AUTH_TOKEN gate here.
function handleMcpCore(request, env) {
  return handleMcpImpl(request, env, false);
}

// Pre-OAuth request handler: the public endpoints (/, /live, /health) plus the
// Bearer-gated /mcp. Kept intact as the fallthrough for every non-OAuth path.
const legacyWorker = {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
          "Access-Control-Allow-Headers": "Content-Type, Authorization",
        },
      });
    }
    const url = new URL(request.url);
    try {
      if (url.pathname === "/live") {
        return jsonResponse({ ok: true, service: "higashimatsushima-reiki-mcp", pages_base: pagesBase(env || {}) });
      }
      if (url.pathname === "/health") {
        let published;
        try {
          published = await fetchPagesJson(env || {}, "/api/health.json");
        } catch (error) {
          published = { error: error instanceof Error ? error.message : String(error) };
          return jsonResponse({ ok: false, service: "higashimatsushima-reiki-mcp", pages_base: pagesBase(env || {}), published }, 503);
        }
        const expected = published && published.expected_count;
        const healthy = Boolean(published) && published.ok === true && published.failure_count === 0 && Number.isInteger(published.law_count) && published.law_count > 0 && Number.isInteger(expected) && expected > 0 && expected === published.law_count;
        return jsonResponse({ ok: healthy, service: "higashimatsushima-reiki-mcp", pages_base: pagesBase(env || {}), published }, healthy ? 200 : 503);
      }
      if (url.pathname === "/mcp") {
        return handleMcp(request, env || {});
      }
      if (url.pathname === "/") {
        if (request.method === "GET" && (request.headers.get("accept") || "").indexOf("text/event-stream") !== -1) {
          return new Response(null, { status: 405, headers: { Allow: "POST, OPTIONS" } });
        }
        return jsonResponse({
          server: SERVER_NAME,
          version: SERVER_VERSION,
          status: "ok",
          transport: "streamable-http (stateless)",
          endpoint: "POST /mcp",
        });
      }
      return jsonResponse({ error: "Not found", endpoints: { mcp: "/mcp", health: "/health", live: "/live" } }, 404);
    } catch (error) {
      return jsonResponse({ error: error instanceof Error ? error.message : String(error) }, 500);
    }
  },
};

function handleLegacyFetch(request, env) {
  return legacyWorker.fetch(request, env);
}

// ---- OAuth 2.1 layer (ChatGPT and other OAuth MCP clients) ----
// The static Bearer (AUTH_TOKEN) stays as the Muse fast path in handleFetch
// below. Everything else on the OAuth surface is delegated to
// @cloudflare/workers-oauth-provider: discovery metadata, DCR (/register),
// token issuance (/token) and the /mcp access-token check. The only app-owned
// OAuth surface is the password-gated consent page at /authorize. Public
// endpoints (/, /live, /health, GET /mcp) keep their pre-OAuth behaviour and
// never reach this layer.
const OAUTH_SUBJECT = "toyfer";
const OAUTH_SCOPES_SUPPORTED = ["mcp", "offline_access"];
const SERVER_LABEL = "higashimatsushima-reiki-mcp";

// SPEC §3.1 (consent half): consent always grants `mcp`; `offline_access` is
// granted only when requested. Requested scopes outside the supported set
// are dropped.
export function consentGrantedScopes(requested) {
  const req = Array.isArray(requested) ? requested : [];
  const granted = req.filter(function (s) {
    return typeof s === "string" && OAUTH_SCOPES_SUPPORTED.indexOf(s) !== -1;
  });
  const out = ["mcp"];
  if (granted.indexOf("offline_access") !== -1) out.push("offline_access");
  return out;
}

// SPEC §3.1 (handler half): scopes the provider validated for this token.
// The library exposes them as `ctx.auth.scope` (from its token record), so
// that carrier is authoritative when present (even when empty): a token
// downscoped at refresh must not regain `mcp` from stale grant props. The
// props issued at consent also carry `scope`; use them only as a fallback
// when there is no `ctx.auth` (older carriers / props-stubbed tests).
export function grantedScopes(ctx) {
  const out = [];
  function add(v) {
    const list = Array.isArray(v) ? v : typeof v === "string" ? v.split(/\s+/) : [];
    for (const s of list) {
      if (typeof s === "string" && s && out.indexOf(s) === -1) out.push(s);
    }
  }
  if (!ctx || typeof ctx !== "object") return out;
  if (ctx.auth && typeof ctx.auth === "object") {
    add(ctx.auth.scope);
    return out;
  }
  if (ctx.props) {
    add(ctx.props.scope);
    add(ctx.props.scopes);
  }
  return out;
}

export function hasMcpScope(ctx) {
  return grantedScopes(ctx).indexOf("mcp") !== -1;
}

async function secretOk(given, expected) {
  const hashes = await Promise.all([sha256Bytes(given), sha256Bytes(expected)]);
  return bytesEqual(hashes[0], hashes[1]);
}

function escapeHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
    return "&#" + c.charCodeAt(0) + ";";
  });
}

function htmlRes(html, status, extraHeaders) {
  const h = new Headers(extraHeaders || {});
  h.set("Content-Type", "text/html; charset=utf-8");
  h.set("Cache-Control", "no-store");
  return new Response(html, { status: status || 200, headers: h });
}

function textRes(text, status) {
  return new Response(text, { status: status || 200, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" } });
}

// Consent page styling: Water.css v2.1.1 (out/water.min.css, classless, MIT),
// vendored inline -- no external assets, no build step. Auto dark mode via
// prefers-color-scheme. sha256 of the minified file:
// 4124fdd16cf3e0f12be4a95c95068e0ac8dcd34153c9ff3a5ab8f8d68a99078c
const CONSENT_CSS = ":root{--background-body:#fff;--background:#efefef;--background-alt:#f7f7f7;--selection:#9e9e9e;--text-main:#363636;--text-bright:#000;--text-muted:#70777f;--links:#0076d1;--focus:rgba(0,150,191,0.67);--border:#dbdbdb;--code:#000;--animation-duration:0.1s;--button-base:#d0cfcf;--button-hover:#9b9b9b;--scrollbar-thumb:#aaa;--scrollbar-thumb-hover:var(--button-hover);--form-placeholder:#949494;--form-text:#1d1d1d;--variable:#39a33c;--highlight:#ff0;--select-arrow:url(\"data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' height='63' width='117' fill='%23161f27'%3E%3Cpath d='M115 2c-1-2-4-2-5 0L59 53 7 2a4 4 0 00-5 5l54 54 2 2 3-2 54-54c2-1 2-4 0-5z'/%3E%3C/svg%3E\")}@media (prefers-color-scheme:dark){:root{--background-body:#202b38;--background:#161f27;--background-alt:#1a242f;--selection:#1c76c5;--text-main:#dbdbdb;--text-bright:#fff;--text-muted:#a9b1ba;--links:#41adff;--focus:rgba(0,150,191,0.67);--border:#526980;--code:#ffbe85;--animation-duration:0.1s;--button-base:#0c151c;--button-hover:#040a0f;--scrollbar-thumb:var(--button-hover);--scrollbar-thumb-hover:#000;--form-placeholder:#a9a9a9;--form-text:#fff;--variable:#d941e2;--highlight:#efdb43;--select-arrow:url(\"data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' height='63' width='117' fill='%23efefef'%3E%3Cpath d='M115 2c-1-2-4-2-5 0L59 53 7 2a4 4 0 00-5 5l54 54 2 2 3-2 54-54c2-1 2-4 0-5z'/%3E%3C/svg%3E\")}}html{scrollbar-color:#aaa #fff;scrollbar-color:var(--scrollbar-thumb) var(--background-body);scrollbar-width:thin}@media (prefers-color-scheme:dark){html{scrollbar-color:#040a0f #202b38;scrollbar-color:var(--scrollbar-thumb) var(--background-body)}}body{font-family:system-ui,-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Oxygen,Ubuntu,Cantarell,Fira Sans,Droid Sans,Helvetica Neue,Segoe UI Emoji,Apple Color Emoji,Noto Color Emoji,sans-serif;line-height:1.4;max-width:800px;margin:20px auto;padding:0 10px;word-wrap:break-word;color:#363636;color:var(--text-main);background:#fff;background:var(--background-body);text-rendering:optimizeLegibility}@media (prefers-color-scheme:dark){body{background:#202b38;background:var(--background-body);color:#dbdbdb;color:var(--text-main)}}button{transition:background-color .1s linear,border-color .1s linear,color .1s linear,box-shadow .1s linear,transform .1s ease;transition:background-color var(--animation-duration) linear,border-color var(--animation-duration) linear,color var(--animation-duration) linear,box-shadow var(--animation-duration) linear,transform var(--animation-duration) ease}@media (prefers-color-scheme:dark){button{transition:background-color .1s linear,border-color .1s linear,color .1s linear,box-shadow .1s linear,transform .1s ease;transition:background-color var(--animation-duration) linear,border-color var(--animation-duration) linear,color var(--animation-duration) linear,box-shadow var(--animation-duration) linear,transform var(--animation-duration) ease}}input{transition:background-color .1s linear,border-color .1s linear,color .1s linear,box-shadow .1s linear,transform .1s ease;transition:background-color var(--animation-duration) linear,border-color var(--animation-duration) linear,color var(--animation-duration) linear,box-shadow var(--animation-duration) linear,transform var(--animation-duration) ease}@media (prefers-color-scheme:dark){input{transition:background-color .1s linear,border-color .1s linear,color .1s linear,box-shadow .1s linear,transform .1s ease;transition:background-color var(--animation-duration) linear,border-color var(--animation-duration) linear,color var(--animation-duration) linear,box-shadow var(--animation-duration) linear,transform var(--animation-duration) ease}}textarea{transition:background-color .1s linear,border-color .1s linear,color .1s linear,box-shadow .1s linear,transform .1s ease;transition:background-color var(--animation-duration) linear,border-color var(--animation-duration) linear,color var(--animation-duration) linear,box-shadow var(--animation-duration) linear,transform var(--animation-duration) ease}@media (prefers-color-scheme:dark){textarea{transition:background-color .1s linear,border-color .1s linear,color .1s linear,box-shadow .1s linear,transform .1s ease;transition:background-color var(--animation-duration) linear,border-color var(--animation-duration) linear,color var(--animation-duration) linear,box-shadow var(--animation-duration) linear,transform var(--animation-duration) ease}}h1{font-size:2.2em;margin-top:0}h1,h2,h3,h4,h5,h6{margin-bottom:12px;margin-top:24px}h1{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){h1{color:#fff;color:var(--text-bright)}}h2{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){h2{color:#fff;color:var(--text-bright)}}h3{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){h3{color:#fff;color:var(--text-bright)}}h4{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){h4{color:#fff;color:var(--text-bright)}}h5{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){h5{color:#fff;color:var(--text-bright)}}h6{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){h6{color:#fff;color:var(--text-bright)}}strong{color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){strong{color:#fff;color:var(--text-bright)}}b,h1,h2,h3,h4,h5,h6,strong,th{font-weight:600}q:after,q:before{content:none}blockquote{border-left:4px solid rgba(0,150,191,.67);border-left:4px solid var(--focus);margin:1.5em 0;padding:.5em 1em;font-style:italic}@media (prefers-color-scheme:dark){blockquote{border-left:4px solid rgba(0,150,191,.67);border-left:4px solid var(--focus)}}q{border-left:4px solid rgba(0,150,191,.67);border-left:4px solid var(--focus);margin:1.5em 0;padding:.5em 1em;font-style:italic}@media (prefers-color-scheme:dark){q{border-left:4px solid rgba(0,150,191,.67);border-left:4px solid var(--focus)}}blockquote>footer{font-style:normal;border:0}address,blockquote cite{font-style:normal}a[href^=mailto\\:]:before{content:\"\ud83d\udce7 \"}a[href^=tel\\:]:before{content:\"\ud83d\udcde \"}a[href^=sms\\:]:before{content:\"\ud83d\udcac \"}mark{background-color:#ff0;background-color:var(--highlight);border-radius:2px;padding:0 2px;color:#000}@media (prefers-color-scheme:dark){mark{background-color:#efdb43;background-color:var(--highlight)}}a>code,a>strong{color:inherit}button,input[type=button],input[type=checkbox],input[type=radio],input[type=range],input[type=reset],input[type=submit],select{cursor:pointer}input,select{display:block}[type=checkbox],[type=radio]{display:initial}input{color:#1d1d1d;color:var(--form-text);background-color:#efefef;background-color:var(--background);font-family:inherit;font-size:inherit;margin-right:6px;margin-bottom:6px;padding:10px;border:none;border-radius:6px;outline:none}@media (prefers-color-scheme:dark){input{background-color:#161f27;background-color:var(--background);color:#fff;color:var(--form-text)}}button{color:#1d1d1d;color:var(--form-text);background-color:#efefef;background-color:var(--background);font-family:inherit;font-size:inherit;margin-right:6px;margin-bottom:6px;padding:10px;border:none;border-radius:6px;outline:none}@media (prefers-color-scheme:dark){button{background-color:#161f27;background-color:var(--background);color:#fff;color:var(--form-text)}}textarea{color:#1d1d1d;color:var(--form-text);background-color:#efefef;background-color:var(--background);font-family:inherit;font-size:inherit;margin-right:6px;margin-bottom:6px;padding:10px;border:none;border-radius:6px;outline:none}@media (prefers-color-scheme:dark){textarea{background-color:#161f27;background-color:var(--background);color:#fff;color:var(--form-text)}}select{color:#1d1d1d;color:var(--form-text);background-color:#efefef;background-color:var(--background);font-family:inherit;font-size:inherit;margin-right:6px;margin-bottom:6px;padding:10px;border:none;border-radius:6px;outline:none}@media (prefers-color-scheme:dark){select{background-color:#161f27;background-color:var(--background);color:#fff;color:var(--form-text)}}button{background-color:#d0cfcf;background-color:var(--button-base);padding-right:30px;padding-left:30px}@media (prefers-color-scheme:dark){button{background-color:#0c151c;background-color:var(--button-base)}}input[type=submit]{background-color:#d0cfcf;background-color:var(--button-base);padding-right:30px;padding-left:30px}@media (prefers-color-scheme:dark){input[type=submit]{background-color:#0c151c;background-color:var(--button-base)}}input[type=reset]{background-color:#d0cfcf;background-color:var(--button-base);padding-right:30px;padding-left:30px}@media (prefers-color-scheme:dark){input[type=reset]{background-color:#0c151c;background-color:var(--button-base)}}input[type=button]{background-color:#d0cfcf;background-color:var(--button-base);padding-right:30px;padding-left:30px}@media (prefers-color-scheme:dark){input[type=button]{background-color:#0c151c;background-color:var(--button-base)}}button:hover{background:#9b9b9b;background:var(--button-hover)}@media (prefers-color-scheme:dark){button:hover{background:#040a0f;background:var(--button-hover)}}input[type=submit]:hover{background:#9b9b9b;background:var(--button-hover)}@media (prefers-color-scheme:dark){input[type=submit]:hover{background:#040a0f;background:var(--button-hover)}}input[type=reset]:hover{background:#9b9b9b;background:var(--button-hover)}@media (prefers-color-scheme:dark){input[type=reset]:hover{background:#040a0f;background:var(--button-hover)}}input[type=button]:hover{background:#9b9b9b;background:var(--button-hover)}@media (prefers-color-scheme:dark){input[type=button]:hover{background:#040a0f;background:var(--button-hover)}}input[type=color]{min-height:2rem;padding:8px;cursor:pointer}input[type=checkbox],input[type=radio]{height:1em;width:1em}input[type=radio]{border-radius:100%}input{vertical-align:top}label{vertical-align:middle;margin-bottom:4px;display:inline-block}button,input:not([type=checkbox]):not([type=radio]),input[type=range],select,textarea{-webkit-appearance:none}textarea{display:block;margin-right:0;box-sizing:border-box;resize:vertical}textarea:not([cols]){width:100%}textarea:not([rows]){min-height:40px;height:140px}select{background:#efefef url(\"data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' height='63' width='117' fill='%23161f27'%3E%3Cpath d='M115 2c-1-2-4-2-5 0L59 53 7 2a4 4 0 00-5 5l54 54 2 2 3-2 54-54c2-1 2-4 0-5z'/%3E%3C/svg%3E\") calc(100% - 12px) 50%/12px no-repeat;background:var(--background) var(--select-arrow) calc(100% - 12px) 50%/12px no-repeat;padding-right:35px}@media (prefers-color-scheme:dark){select{background:#161f27 url(\"data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' height='63' width='117' fill='%23efefef'%3E%3Cpath d='M115 2c-1-2-4-2-5 0L59 53 7 2a4 4 0 00-5 5l54 54 2 2 3-2 54-54c2-1 2-4 0-5z'/%3E%3C/svg%3E\") calc(100% - 12px) 50%/12px no-repeat;background:var(--background) var(--select-arrow) calc(100% - 12px) 50%/12px no-repeat}}select::-ms-expand{display:none}select[multiple]{padding-right:10px;background-image:none;overflow-y:auto}input:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}@media (prefers-color-scheme:dark){input:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}}select:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}@media (prefers-color-scheme:dark){select:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}}button:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}@media (prefers-color-scheme:dark){button:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}}textarea:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}@media (prefers-color-scheme:dark){textarea:focus{box-shadow:0 0 0 2px rgba(0,150,191,.67);box-shadow:0 0 0 2px var(--focus)}}button:active,input[type=button]:active,input[type=checkbox]:active,input[type=radio]:active,input[type=range]:active,input[type=reset]:active,input[type=submit]:active{transform:translateY(2px)}button:disabled,input:disabled,select:disabled,textarea:disabled{cursor:not-allowed;opacity:.5}::-moz-placeholder{color:#949494;color:var(--form-placeholder)}:-ms-input-placeholder{color:#949494;color:var(--form-placeholder)}::-ms-input-placeholder{color:#949494;color:var(--form-placeholder)}::placeholder{color:#949494;color:var(--form-placeholder)}@media (prefers-color-scheme:dark){::-moz-placeholder{color:#a9a9a9;color:var(--form-placeholder)}:-ms-input-placeholder{color:#a9a9a9;color:var(--form-placeholder)}::-ms-input-placeholder{color:#a9a9a9;color:var(--form-placeholder)}::placeholder{color:#a9a9a9;color:var(--form-placeholder)}}fieldset{border:1px solid rgba(0,150,191,.67);border:1px solid var(--focus);border-radius:6px;margin:0 0 12px;padding:10px}@media (prefers-color-scheme:dark){fieldset{border:1px solid rgba(0,150,191,.67);border:1px solid var(--focus)}}legend{font-size:.9em;font-weight:600}input[type=range]{margin:10px 0;padding:10px 0;background:transparent}input[type=range]:focus{outline:none}input[type=range]::-webkit-slider-runnable-track{width:100%;height:9.5px;-webkit-transition:.2s;transition:.2s;background:#efefef;background:var(--background);border-radius:3px}@media (prefers-color-scheme:dark){input[type=range]::-webkit-slider-runnable-track{background:#161f27;background:var(--background)}}input[type=range]::-webkit-slider-thumb{box-shadow:0 1px 1px #000,0 0 1px #0d0d0d;height:20px;width:20px;border-radius:50%;background:#dbdbdb;background:var(--border);-webkit-appearance:none;margin-top:-7px}@media (prefers-color-scheme:dark){input[type=range]::-webkit-slider-thumb{background:#526980;background:var(--border)}}input[type=range]:focus::-webkit-slider-runnable-track{background:#efefef;background:var(--background)}@media (prefers-color-scheme:dark){input[type=range]:focus::-webkit-slider-runnable-track{background:#161f27;background:var(--background)}}input[type=range]::-moz-range-track{width:100%;height:9.5px;-moz-transition:.2s;transition:.2s;background:#efefef;background:var(--background);border-radius:3px}@media (prefers-color-scheme:dark){input[type=range]::-moz-range-track{background:#161f27;background:var(--background)}}input[type=range]::-moz-range-thumb{box-shadow:1px 1px 1px #000,0 0 1px #0d0d0d;height:20px;width:20px;border-radius:50%;background:#dbdbdb;background:var(--border)}@media (prefers-color-scheme:dark){input[type=range]::-moz-range-thumb{background:#526980;background:var(--border)}}input[type=range]::-ms-track{width:100%;height:9.5px;background:transparent;border-color:transparent;border-width:16px 0;color:transparent}input[type=range]::-ms-fill-lower{background:#efefef;background:var(--background);border:.2px solid #010101;border-radius:3px;box-shadow:1px 1px 1px #000,0 0 1px #0d0d0d}@media (prefers-color-scheme:dark){input[type=range]::-ms-fill-lower{background:#161f27;background:var(--background)}}input[type=range]::-ms-fill-upper{background:#efefef;background:var(--background);border:.2px solid #010101;border-radius:3px;box-shadow:1px 1px 1px #000,0 0 1px #0d0d0d}@media (prefers-color-scheme:dark){input[type=range]::-ms-fill-upper{background:#161f27;background:var(--background)}}input[type=range]::-ms-thumb{box-shadow:1px 1px 1px #000,0 0 1px #0d0d0d;border:1px solid #000;height:20px;width:20px;border-radius:50%;background:#dbdbdb;background:var(--border)}@media (prefers-color-scheme:dark){input[type=range]::-ms-thumb{background:#526980;background:var(--border)}}input[type=range]:focus::-ms-fill-lower{background:#efefef;background:var(--background)}@media (prefers-color-scheme:dark){input[type=range]:focus::-ms-fill-lower{background:#161f27;background:var(--background)}}input[type=range]:focus::-ms-fill-upper{background:#efefef;background:var(--background)}@media (prefers-color-scheme:dark){input[type=range]:focus::-ms-fill-upper{background:#161f27;background:var(--background)}}a{text-decoration:none;color:#0076d1;color:var(--links)}@media (prefers-color-scheme:dark){a{color:#41adff;color:var(--links)}}a:hover{text-decoration:underline}code{background:#efefef;background:var(--background);color:#000;color:var(--code);padding:2.5px 5px;border-radius:6px;font-size:1em}@media (prefers-color-scheme:dark){code{color:#ffbe85;color:var(--code);background:#161f27;background:var(--background)}}samp{background:#efefef;background:var(--background);color:#000;color:var(--code);padding:2.5px 5px;border-radius:6px;font-size:1em}@media (prefers-color-scheme:dark){samp{color:#ffbe85;color:var(--code);background:#161f27;background:var(--background)}}time{background:#efefef;background:var(--background);color:#000;color:var(--code);padding:2.5px 5px;border-radius:6px;font-size:1em}@media (prefers-color-scheme:dark){time{color:#ffbe85;color:var(--code);background:#161f27;background:var(--background)}}pre>code{padding:10px;display:block;overflow-x:auto}var{color:#39a33c;color:var(--variable);font-style:normal;font-family:monospace}@media (prefers-color-scheme:dark){var{color:#d941e2;color:var(--variable)}}kbd{background:#efefef;background:var(--background);border:1px solid #dbdbdb;border:1px solid var(--border);border-radius:2px;color:#363636;color:var(--text-main);padding:2px 4px}@media (prefers-color-scheme:dark){kbd{color:#dbdbdb;color:var(--text-main);border:1px solid #526980;border:1px solid var(--border);background:#161f27;background:var(--background)}}img,video{max-width:100%;height:auto}hr{border:none;border-top:1px solid #dbdbdb;border-top:1px solid var(--border)}@media (prefers-color-scheme:dark){hr{border-top:1px solid #526980;border-top:1px solid var(--border)}}table{border-collapse:collapse;margin-bottom:10px;width:100%;table-layout:fixed}table caption,td,th{text-align:left}td,th{padding:6px;vertical-align:top;word-wrap:break-word}thead{border-bottom:1px solid #dbdbdb;border-bottom:1px solid var(--border)}@media (prefers-color-scheme:dark){thead{border-bottom:1px solid #526980;border-bottom:1px solid var(--border)}}tfoot{border-top:1px solid #dbdbdb;border-top:1px solid var(--border)}@media (prefers-color-scheme:dark){tfoot{border-top:1px solid #526980;border-top:1px solid var(--border)}}tbody tr:nth-child(2n){background-color:#efefef;background-color:var(--background)}@media (prefers-color-scheme:dark){tbody tr:nth-child(2n){background-color:#161f27;background-color:var(--background)}}tbody tr:nth-child(2n) button{background-color:#f7f7f7;background-color:var(--background-alt)}@media (prefers-color-scheme:dark){tbody tr:nth-child(2n) button{background-color:#1a242f;background-color:var(--background-alt)}}tbody tr:nth-child(2n) button:hover{background-color:#fff;background-color:var(--background-body)}@media (prefers-color-scheme:dark){tbody tr:nth-child(2n) button:hover{background-color:#202b38;background-color:var(--background-body)}}::-webkit-scrollbar{height:10px;width:10px}::-webkit-scrollbar-track{background:#efefef;background:var(--background);border-radius:6px}@media (prefers-color-scheme:dark){::-webkit-scrollbar-track{background:#161f27;background:var(--background)}}::-webkit-scrollbar-thumb{background:#aaa;background:var(--scrollbar-thumb);border-radius:6px}@media (prefers-color-scheme:dark){::-webkit-scrollbar-thumb{background:#040a0f;background:var(--scrollbar-thumb)}}::-webkit-scrollbar-thumb:hover{background:#9b9b9b;background:var(--scrollbar-thumb-hover)}@media (prefers-color-scheme:dark){::-webkit-scrollbar-thumb:hover{background:#000;background:var(--scrollbar-thumb-hover)}}::-moz-selection{background-color:#9e9e9e;background-color:var(--selection);color:#000;color:var(--text-bright)}::selection{background-color:#9e9e9e;background-color:var(--selection);color:#000;color:var(--text-bright)}@media (prefers-color-scheme:dark){::-moz-selection{color:#fff;color:var(--text-bright)}::selection{color:#fff;color:var(--text-bright)}}@media (prefers-color-scheme:dark){::-moz-selection{background-color:#1c76c5;background-color:var(--selection)}::selection{background-color:#1c76c5;background-color:var(--selection)}}details{display:flex;flex-direction:column;align-items:flex-start;background-color:#f7f7f7;background-color:var(--background-alt);padding:10px 10px 0;margin:1em 0;border-radius:6px;overflow:hidden}@media (prefers-color-scheme:dark){details{background-color:#1a242f;background-color:var(--background-alt)}}details[open]{padding:10px}details>:last-child{margin-bottom:0}details[open] summary{margin-bottom:10px}summary{display:list-item;background-color:#efefef;background-color:var(--background);padding:10px;margin:-10px -10px 0;cursor:pointer;outline:none}@media (prefers-color-scheme:dark){summary{background-color:#161f27;background-color:var(--background)}}summary:focus,summary:hover{text-decoration:underline}details>:not(summary){margin-top:0}summary::-webkit-details-marker{color:#363636;color:var(--text-main)}@media (prefers-color-scheme:dark){summary::-webkit-details-marker{color:#dbdbdb;color:var(--text-main)}}dialog{background-color:#f7f7f7;background-color:var(--background-alt);color:#363636;color:var(--text-main);border-radius:6px;border:#dbdbdb;border-color:var(--border);padding:10px 30px}@media (prefers-color-scheme:dark){dialog{border-color:#526980;border-color:var(--border);color:#dbdbdb;color:var(--text-main);background-color:#1a242f;background-color:var(--background-alt)}}dialog>header:first-child{background-color:#efefef;background-color:var(--background);border-radius:6px 6px 0 0;margin:-10px -30px 10px;padding:10px;text-align:center}@media (prefers-color-scheme:dark){dialog>header:first-child{background-color:#161f27;background-color:var(--background)}}dialog::-webkit-backdrop{background:rgba(0,0,0,.61);-webkit-backdrop-filter:blur(4px);backdrop-filter:blur(4px)}dialog::backdrop{background:rgba(0,0,0,.61);-webkit-backdrop-filter:blur(4px);backdrop-filter:blur(4px)}footer{border-top:1px solid #dbdbdb;border-top:1px solid var(--border);padding-top:10px;color:#70777f;color:var(--text-muted)}@media (prefers-color-scheme:dark){footer{color:#a9b1ba;color:var(--text-muted);border-top:1px solid #526980;border-top:1px solid var(--border)}}body>footer{margin-top:40px}@media print{body,button,code,details,input,pre,summary,textarea{background-color:#fff}button,input,textarea{border:1px solid #000}body,button,code,footer,h1,h2,h3,h4,h5,h6,input,pre,strong,summary,textarea{color:#000}summary::marker{color:#000}summary::-webkit-details-marker{color:#000}tbody tr:nth-child(2n){background-color:#f2f2f2}a{color:#00f;text-decoration:underline}}";
function authorizeFormHtml(handle, errorMsg, details) {
  let info = "";
  if (details) {
    const origin = details.clientDomain
      ? "<p>Published by <strong>" + escapeHtml(details.clientDomain) + "</strong>.</p>"
      : "<p>This app registered itself; its name is not verified.</p>";
    const loop = details.redirectIsLoopback ? "<p><strong>Warning:</strong> access will be sent to an app on your own computer. Continue only if you just started signing in from it.</p>" : "";
    const scopes = details.scope && details.scope.length ? escapeHtml(details.scope.join(", ")) : "(none)";
    info = "<h1>Allow " + escapeHtml(details.clientName) + " to access " + SERVER_LABEL + "?</h1>" + origin +
      "<p>Access will be sent to <strong>" + escapeHtml(details.redirectHost) + "</strong>.</p>" + loop +
      "<p>Scopes: " + scopes + "</p>";
  } else {
    info = "<h1>Authorize access to " + SERVER_LABEL + "</h1>";
  }
  const err = errorMsg ? "<p><strong>" + escapeHtml(errorMsg) + "</strong></p>" : "";
  return "<!doctype html>\n<meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>Authorize — " + SERVER_LABEL + "</title>\n" +
    "<style>" + CONSENT_CSS + "</style>\n" +
    info + err +
    "<form method=\"post\" action=\"/authorize\">\n" +
    "<input type=\"hidden\" name=\"handle\" value=\"" + escapeHtml(handle) + "\">\n" +
    "<p><label>Password <input type=\"password\" name=\"password\" required autocomplete=\"current-password\"></label></p>\n" +
    "<p><button type=\"submit\" name=\"decision\" value=\"approve\">Allow</button> <button type=\"submit\" name=\"decision\" value=\"deny\" formnovalidate>Deny</button></p>\n" +
    "</form>";
}

async function handleAuthorize(request, env) {
  const oauth = env.OAUTH_PROVIDER;
  if (!env.OAUTH_PASSWORD) {
    logEvent("auth_configuration_error", { config: "OAUTH_PASSWORD", reason: "unset" });
    return textRes("OAuth is not configured on this server (OAUTH_PASSWORD is unset).", 503);
  }
  try {
    if (request.method === "GET") {
      const authRequest = await oauth.parseAuthRequest(request);
      const details = await oauth.describeConsent(authRequest);
      const consent = await oauth.beginConsent(authRequest);
      return htmlRes(authorizeFormHtml(consent.handle, "", details), 200, consent.headers);
    }
    if (request.method === "POST") {
      const form = await request.formData();
      const handle = String(form.get("handle") || "");
      if (form.get("decision") !== "approve") {
        const denied = await oauth.denyConsent(request, handle);
        return new Response(null, { status: 302, headers: denied.headers });
      }
      if (!(await secretOk(String(form.get("password") || ""), env.OAUTH_PASSWORD))) {
        // A failed password does not consume the consent handle; re-render so the owner can retry.
        return htmlRes(authorizeFormHtml(handle, "Invalid password. Try again.", null), 401);
      }
      const approved = await oauth.approveConsent(request, handle);
      const granted = consentGrantedScopes(approved.request.scope);
      const result = await oauth.completeAuthorization({
        request: approved.request,
        userId: OAUTH_SUBJECT,
        metadata: {},
        scope: granted,
        props: { userId: OAUTH_SUBJECT, scope: granted }
      });
      approved.headers.set("Location", result.redirectTo);
      return new Response(null, { status: 302, headers: approved.headers });
    }
    return new Response(null, { status: 405, headers: { Allow: "GET, POST" } });
  } catch (e) {
    if (oauthLib && e instanceof oauthLib.AuthorizationError && e.redirectTo) return Response.redirect(e.redirectTo, 302);
    if (oauthLib && e instanceof oauthLib.AuthorizationError) return textRes("Authorization error: " + e.description, 400);
    throw e;
  }
}

// Non-API fallthrough for the OAuth provider: /authorize is the only path the
// wrapper cannot resolve itself; anything else the provider forwards here
// keeps its pre-OAuth behaviour via the legacy handler.
const oauthDefaultHandler = {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/authorize") return handleAuthorize(request, env);
    return handleLegacyFetch(request, env);
  }
};

// apiHandler: invoked by the provider only after the OAuth access token has
// been validated; the caller's identity is in ctx.props. No AUTH_TOKEN check
// here (the static-Bearer fast path in handleFetch is the separate route).
// SPEC §3.1: the library advertises `requiredScopes` but does not enforce
// it, so the handler itself requires the granted scopes to include `mcp`
// and fails closed (403 insufficient_scope) when they do not.
export const mcpApiHandler = {
  async fetch(request, env, ctx) {
    if (!hasMcpScope(ctx)) {
      logEvent("insufficient_scope", { required: "mcp" });
      return new Response(JSON.stringify({ error: "insufficient_scope" }), {
        status: 403,
        headers: {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "no-store",
          "WWW-Authenticate": 'Bearer error="insufficient_scope", scope="mcp"',
        },
      });
    }
    return handleMcpCore(request, env);
  }
};

// The library is imported lazily: it pulls in the cloudflare:workers module,
// which plain Node (the test suite) cannot load. The static-bearer path and
// the legacy fallthrough never trigger this import; workerd resolves it natively.
let oauthLib = null;
let oauthLibPromise = null;
function loadOAuthLib() {
  if (!oauthLibPromise) oauthLibPromise = import("@cloudflare/workers-oauth-provider").then(function (m) { oauthLib = m; return m; });
  return oauthLibPromise;
}

// One provider per origin (production custom domain, or localhost under wrangler dev).
const providerByOrigin = new Map();
function oauthProviderFor(lib, origin) {
  let p = providerByOrigin.get(origin);
  if (!p) {
    p = new lib.OAuthProvider({
      apiRoute: "/mcp",
      apiHandler: mcpApiHandler,
      defaultHandler: oauthDefaultHandler,
      authorizeEndpoint: "/authorize",
      tokenEndpoint: "/token",
      clientRegistrationEndpoint: "/register",
      scopesSupported: OAUTH_SCOPES_SUPPORTED,
      requiredScopes: ["mcp"],
      resourceMetadata: {
        resource: origin + "/mcp",
        authorization_servers: [origin]
      }
    });
    providerByOrigin.set(origin, p);
  }
  return p;
}

async function oauthFetch(request, env, ctx) {
  // Without the KV binding the provider cannot store clients or tokens; fall
  // back to the legacy handler instead of erroring. The legacy handler fails
  // closed when AUTH_TOKEN is unset (SPEC §3.3), so this fallback never
  // serves POST /mcp unauthenticated; the plain-Node test suite (no KV, no
  // workerd modules) authenticates with a fixture AUTH_TOKEN instead.
  if (!env || !env.OAUTH_KV) {
    logEvent("config_missing", { config: "OAUTH_KV" });
    return handleLegacyFetch(request, env);
  }
  let lib;
  try {
    lib = await loadOAuthLib();
  } catch {
    logEvent("auth_configuration_error", { config: "oauth_lib", reason: "load_failed" });
    return handleLegacyFetch(request, env);
  }
  return oauthProviderFor(lib, new URL(request.url).origin).fetch(request, env, ctx);
}

export async function handleFetch(request, env, ctx) {
  const url = new URL(request.url);
  const isOAuthPath =
    url.pathname === "/authorize" ||
    url.pathname === "/token" ||
    url.pathname === "/register" ||
    url.pathname.startsWith("/.well-known/");
  if (isOAuthPath) return oauthFetch(request, env, ctx);
  if (request.method === "POST" && url.pathname === "/mcp" && env && env.AUTH_TOKEN) {
    // Muse backward compatibility: the static AUTH_TOKEN bearer is served directly.
    if (await bearerOk(request.headers.get("authorization") || "", env.AUTH_TOKEN)) {
      return handleMcpCore(request, env);
    }
    // Any other credential on POST /mcp is judged by the OAuth provider
    // (valid access token -> apiHandler; anything else -> 401 challenge).
    return oauthFetch(request, env, ctx);
  }
  return handleLegacyFetch(request, env);
}

export default { fetch: handleFetch };
