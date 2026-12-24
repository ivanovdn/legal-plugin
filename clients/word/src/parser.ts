// Parses the Trinetix contract-review output (team's required table format) into
// structured data the Findings tab renders. The format is defined in
// shared_operating_rules.md "Required final output format" and assembled into
// skills/contract_review/playbook/global/output_format.md.
//
// Expected H1 sections (the LLM may use # or ## — we match either):
//   Review Summary                 — key/value block (Overall status, Contract type, ...)
//   Key Findings                   — GFM table  | Issue ID | Clause | Rating | Issue | Required action | Owner |
//   Red and Missing Context Items  — GFM table  | Issue ID | Type | Clause | Why | Required action | Approver |
//   Approved Deviations            — GFM table  (rendered as info, no actions)
//   Suggested Redlines / Fallbacks — GFM table  | Clause | Action | Proposed wording | External comment |
//   Business Questions             — GFM table  | Question | Why it matters | Owner |
//   No Signature Checklist Result  — key/value block (Overall status, Blocking items, ...)
//
// "Current text" for Show-in-document / Accept-redline buttons is extracted
// from quotes inside the "Issue" cell (the AI Review Procedure §10.2 schema
// has "Current wording / issue:" so the model emits the quote naturally).
// Falls back to the Issue cell verbatim, then to the Clause name.

export type Risk = "RED" | "YELLOW" | "GREEN" | "MISSING_CONTEXT";

export interface Finding {
  issueId: string;
  clause: string;
  risk: Risk;
  issue: string;
  currentText: string;
  /**
   * Anchor candidates the Word add-in tries in order for Show-in-document /
   * Accept-redline. The team's table format has no dedicated current-text
   * column, and Issue cells frequently describe the problem meta-textually
   * (e.g. "Effective date is a placeholder.") rather than quoting current
   * wording — so a single anchor isn't enough. We populate the list with the
   * strongest signals first (quoted text → clause-name tail → ...).
   */
  anchors: string[];
  /**
   * True when the Issue cell quotes literal current wording (extractQuoted
   * returned non-empty). Gates the Accept-redline button: replacing a clause-
   * name like "Effective Date" with the AI's instruction text "Insert [Legal
   * Name], [Address], …" is a nonsense outcome — when we don't have a real
   * current-text anchor, we only offer Show-in-document (which navigates + adds
   * a comment, both of which work fine with a clause-name anchor).
   */
  hasQuotedText: boolean;
  redline: string;
  rationale: string;        // legacy field; mapped from "Issue" if no separate field exists
  requiredAction: string;
  owner: string;
  externalComment: string;
}

export interface Blocker {
  issueId: string;
  type: string;             // "Red" | "Missing Context"
  clause: string;
  whyItBlocks: string;
  requiredAction: string;
  approverOwner: string;
}

export interface BusinessQuestion {
  question: string;
  whyItMatters: string;
  owner: string;
}

/** The signature verdict. Playbook v1.1's gates use three: "DO NOT SEND FOR
 * SIGNATURE" (blocked), "Ready for Legal’s final review" (legal_review) and
 * "Signature may proceed, …" (ready). Each type's gate offers its own subset. */
export type GateStatus = "blocked" | "legal_review" | "ready";

export interface NoSignatureGate {
  status: GateStatus;
  /** status === "ready" — kept for existing callers. */
  ready: boolean;
  overallStatus: string;
  blockingItems: string;
  missingContext: string;
  finalRecommendation: string;
}

export interface ReviewHeader {
  overallStatus: string;
  contractType: string;
  counterparty: string;
  trinetixRole: string;
  versionReviewed: string;
  mainBusinessContext: string;
}

export interface ReviewSummary {
  header: ReviewHeader;
  findings: Finding[];
  blockers: Blocker[];
  businessQuestions: BusinessQuestion[];
  gate: NoSignatureGate;
  counts: { red: number; yellow: number; green: number; missingContext: number };
  // Convenience legacy fields used by existing summary chips
  contractType?: string;
  reviewingAs?: string;
  overall?: string;
}

export const RISK_ORDER: Record<Risk, number> = { RED: 0, MISSING_CONTEXT: 1, YELLOW: 2, GREEN: 3 };

/** Normalize a section heading for matching (case-insensitive, ignore decorations). */
function canonicalHeading(s: string): string {
  return s.replace(/[*_`#]/g, "").trim().toLowerCase();
}

/** Split markdown by H1/H2 headings; returns Map<canonicalHeading, sectionBody>. */
function splitSections(markdown: string): Map<string, string> {
  const sections = new Map<string, string>();
  const headingRe = /^(#{1,2})\s+(.+?)\s*$/gm;
  // Capture each heading's full-match index AND the index where its body starts
  // (right after the line). We end one section where the next heading match begins.
  const matches: Array<{ heading: string; bodyStart: number; lineStart: number }> = [];
  let m: RegExpExecArray | null;
  while ((m = headingRe.exec(markdown)) !== null) {
    matches.push({
      heading: m[2],
      lineStart: m.index,
      bodyStart: m.index + m[0].length,
    });
  }
  for (let i = 0; i < matches.length; i++) {
    const start = matches[i].bodyStart;
    const end = i + 1 < matches.length ? matches[i + 1].lineStart : markdown.length;
    sections.set(canonicalHeading(matches[i].heading), markdown.slice(start, end).trim());
  }
  return sections;
}

/** Parse a key:value block — one entry per line where the key ends with ':'. */
function parseKVBlock(body: string): Map<string, string> {
  const kv = new Map<string, string>();
  for (const line of body.split("\n")) {
    const idx = line.indexOf(":");
    if (idx <= 0) continue;
    const key = line.slice(0, idx).replace(/^[*_\-#\s]+/, "").trim().toLowerCase();
    const value = line.slice(idx + 1).trim();
    if (key) kv.set(key, value);
  }
  return kv;
}

/** Stands in for `\|` while a table row is split; never occurs in model output. */
const ESCAPED_PIPE = "\u0000";

/** Parse a GFM-style markdown table; returns array of {header: cell} dicts. */
function parseTable(body: string): Record<string, string>[] {
  const lines = body.split("\n").map((l) => l.trim()).filter((l) => l.startsWith("|"));
  if (lines.length < 2) return [];
  // An escaped pipe (`\|`) is cell text, so hide it BEFORE splitting: splitting on it
  // shifts every column after it, the rating is not recognised and the finding is lost.
  // (No lookbehind split — older Mac webviews reject the regex and the pane won't load.)
  const cells = (line: string) =>
    line
      .replace(/\\\|/g, ESCAPED_PIPE)
      .replace(/^\||\|$/g, "")
      .split("|")
      .map((c) => c.trim().replace(/<br\s*\/?>/gi, "\n").split(ESCAPED_PIPE).join("|"));
  const headers = cells(lines[0]).map((h) => h.toLowerCase());
  // Skip the separator row (---|---|---).
  const dataLines = lines.slice(1).filter((l) => !/^\|[-:\s|]+\|$/.test(l));
  const rows: Record<string, string>[] = [];
  for (const dl of dataLines) {
    const vals = cells(dl);
    const row: Record<string, string> = {};
    for (let i = 0; i < headers.length; i++) {
      row[headers[i]] = vals[i] ?? "";
    }
    // Skip empty rows
    if (Object.values(row).some((v) => v)) rows.push(row);
  }
  return rows;
}

/** Map team risk vocabulary to our enum. Accepts "Red"/"red"/"RED" etc. */
function normalizeRisk(raw: string): Risk | null {
  const s = raw.replace(/[*_`]/g, "").trim().toLowerCase();
  if (s === "red") return "RED";
  if (s === "yellow") return "YELLOW";
  if (s === "green") return "GREEN";
  // A bare "Missing" is the same rating: a v1.1 measurement run wrote it for every blank (2026-11-27).
  if (s === "missing context" || s === "missing-context" || s === "missing_context" || s === "missing") {
    return "MISSING_CONTEXT";
  }
  return null;
}

/** Pull the first quoted substring (either curly or straight quotes) out of `text`. */
function extractQuoted(text: string): string {
  const m = text.match(/[“"]([^”"]{4,})[”"]/) ?? text.match(/[‘']([^’']{4,})[’']/);
  return m ? m[1].trim() : "";
}

/**
 * Pull the first backtick-delimited substring out of `text`. The local LLM wraps
 * current wording / placeholders in `backticks` (e.g. `Signed by: [__]`), which
 * `extractQuoted` (straight/curly only) misses — so that real, locatable doc text
 * would otherwise stay trapped in the Issue cell and the finding falls through to
 * a non-existent clause-label anchor ("Signatory Name") and can't be located.
 *
 * Kept SEPARATE from `extractQuoted` on purpose: `extractQuoted` also parses the
 * Suggested-Redlines "`old` → new" cells, where grabbing the backticked OLD text
 * as the redline would be wrong. This helper feeds ONLY the anchor list.
 */
function extractBacktickQuoted(text: string): string {
  const m = text.match(/`([^`]{4,})`/);
  return m ? m[1].trim() : "";
}

/**
 * Split a " / "-joined multi-field string into its field segments. The LLM
 * sometimes bundles a whole signature block into one line —
 * `Signed by: [__] / Title: [__] / for and on behalf of [__]` (seen on MSA/SOW,
 * which have full-sentence execution blocks) — but the document keeps those
 * fields on SEPARATE paragraphs, so `body.search` (which can't cross paragraph
 * breaks) never matches the joined string. Splitting lets the locator land on
 * the first real field instead of failing outright.
 *
 * Only splits on a slash PADDED by whitespace (so "and/or" is untouched) and
 * only when ≥2 resulting segments look like a field (a colon label or a
 * bracketed / underscore blank). Otherwise returns [] and the caller keeps the
 * original anchor unchanged.
 */
function splitFieldSegments(s: string): string[] {
  if (!/\s\/\s/.test(s)) return [];
  const fields = s
    .split(/\s+\/\s+/)
    .map((p) => p.trim())
    // Field-like = a colon label ("Signed by:") OR a BLANK placeholder — brackets
    // containing only blank chars ("[__]", "[ ]") or a run of underscores. Not any
    // bracket, so "[Confidential]" isn't mistaken for a fillable field.
    .filter((p) => p && (p.includes(":") || /\[[\s_.\-]*\]|_{2,}/.test(p)));
  return fields.length >= 2 ? fields : [];
}

/**
 * Build the ordered list of anchor candidates for a finding. The first item is
 * what `currentText` becomes (used as the card's quote display); all of them
 * are passed to the Word add-in's search helpers, which try each until one
 * matches the actual document.
 */
function buildAnchors(issue: string, clause: string): string[] {
  const out: string[] = [];
  const push = (s: string) => {
    const t = s.trim();
    if (t && t.length >= 3 && !out.includes(t)) out.push(t);
  };

  // 1. Quoted substring of the Issue cell — exact contract wording when the
  //    model emits "Current wording / issue: '...'" style content.
  const quoted = extractQuoted(issue);
  if (quoted) push(quoted);

  // 1b. Backtick-delimited current wording — the local LLM wraps placeholders
  //     like `Signed by: [__]` in backticks. Without this, the real doc text is
  //     trapped in the Issue cell and the finding can only fall back to a
  //     clause-name label that isn't in the document. Pushed right after the
  //     straight/curly quote so it becomes the primary anchor when no such quote
  //     exists; searchFirst's wildcard-escape retry then locates the [__] blank.
  const backtickQuoted = extractBacktickQuoted(issue);
  if (backtickQuoted) {
    push(backtickQuoted);
    // MSA/SOW execution blocks arrive bundled on one line
    // (`Signed by: [__] / Title: [__] / for and on behalf of [__]`). That joined
    // string isn't in the doc verbatim (separate paragraphs), so also push each
    // field segment — the locator then lands on the first real field.
    for (const seg of splitFieldSegments(backtickQuoted)) push(seg);
  }

  // 2. The "Clause / section" path commonly looks like "Preamble / Effective Date".
  //    Each `/`-separated segment is a likely literal in the document. The
  //    LAST segment (the specific name) is usually the strongest heading-style
  //    anchor; the FIRST segment is a fallback.
  const segments = clause.split(/\s*[\/|]\s*/).filter(Boolean);
  for (let i = segments.length - 1; i >= 0; i--) {
    push(segments[i]);
  }

  // 3. The full clause path — handy if the document literally repeats it.
  push(clause);

  // 4. Issue verbatim — last resort, often meta-textual but sometimes carries
  //    a literal substring that happens to appear in the doc.
  push(issue);

  return out;
}

/** Find a cell value across a list of acceptable header aliases. */
function pick(row: Record<string, string>, ...aliases: string[]): string {
  for (const a of aliases) {
    const lc = a.toLowerCase();
    if (row[lc]) return row[lc];
    // Substring fallback so "issue id" matches "issue id (if available)" etc.
    for (const key of Object.keys(row)) {
      if (key.includes(lc) && row[key]) return row[key];
    }
  }
  return "";
}

function parseHeader(body: string): ReviewHeader {
  const kv = parseKVBlock(body);
  return {
    overallStatus: kv.get("overall status") ?? "",
    contractType: kv.get("contract type") ?? "",
    counterparty: kv.get("counterparty") ?? "",
    trinetixRole: kv.get("trinetix role") ?? "",
    versionReviewed: kv.get("version reviewed") ?? "",
    mainBusinessContext: kv.get("main business context") ?? "",
  };
}

/** Every verdict named in `text`, matched case-insensitively, straight or curly
 * apostrophe. A negated readiness ("Not ready for signature", "isn't yet ready
 * for …") names no verdict: it is removed before matching, so it never counts as
 * the readiness it negates — and does not by itself block either, since "Ready
 * for Legal's final review — not ready for signature until Legal approves" is a
 * legal-review verdict. (No regex lookbehind: older Word for Mac webviews cannot
 * parse it, and a parse error would break the whole pane.) */
function verdictsIn(text: string): Set<GateStatus> {
  const found = new Set<GateStatus>();
  const affirmed = text.replace(
    /(?:\bnot|n['’]t)\s+(?:yet\s+|currently\s+)?ready for (?:signature|legal['’]s final review)/gi,
    " ",
  );
  if (/do not send for signature/i.test(affirmed)) found.add("blocked");
  if (/ready for legal['’]s final review/i.test(affirmed)) found.add("legal_review");
  if (/signature may proceed|ready for signature/i.test(affirmed)) found.add("ready");
  return found;
}

/** The gate's "Overall status" value: from its key–value line, or from a table
 * row whose first cell is "Overall status" (the model sometimes writes the gate
 * as a table: `| Overall status: | Do not send for signature |`). */
function gateStatusValue(body: string): string {
  const kv = parseKVBlock(body).get("overall status");
  if (kv) return kv;
  for (const line of body.split("\n")) {
    const cells = line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
    if (cells.length >= 2 && cells[0].replace(/[*_:]/g, "").trim().toLowerCase() === "overall status") {
      return cells.slice(1).join(" ");
    }
  }
  return "";
}

function parseGate(body: string): NoSignatureGate {
  const kv = parseKVBlock(body);
  const overallStatus = kv.get("overall status") ?? "";
  // The status line decides when it names exactly one verdict. Otherwise (no
  // verdict, or a copied options line naming several) the whole section is
  // searched, "do not send" winning: a model that writes "Ready for Legal’s
  // final review" often adds "do not send … until Legal approves" under Final
  // recommendation, so searching the section first would show it as blocked.
  // One exception keeps the old parser's veto: a status line saying "ready"
  // never beats a DO NOT SEND anywhere in the gate — the pane must not show
  // green on a gate that says do not send.
  const fromLine = verdictsIn(gateStatusValue(body));
  const inSection = verdictsIn(body);
  const lineVerdict = fromLine.size === 1 ? [...fromLine][0] : undefined;
  const status: GateStatus =
    lineVerdict && !(lineVerdict === "ready" && inSection.has("blocked"))
      ? lineVerdict
      : inSection.has("blocked")
        ? "blocked"
        : inSection.has("legal_review")
          ? "legal_review"
          : inSection.has("ready")
            ? "ready"
            : "blocked";
  return {
    status,
    ready: status === "ready",
    overallStatus,
    blockingItems: kv.get("blocking items") ?? "",
    missingContext: kv.get("missing context") ?? "",
    finalRecommendation: kv.get("final recommendation") ?? "",
  };
}

function makeFinding(
  risk: Risk,
  fields: Pick<Finding, "issueId" | "clause" | "issue" | "requiredAction" | "owner">,
): Finding {
  const anchors = buildAnchors(fields.issue, fields.clause);
  return {
    ...fields,
    risk,
    currentText: anchors[0] ?? "",
    anchors,
    hasQuotedText: !!extractQuoted(fields.issue),
    redline: "", // filled in by mergeRedlines
    rationale: fields.issue, // legacy field; team format folds rationale into Issue
    externalComment: "",
  };
}

function parseFindings(body: string): Finding[] {
  return parseTable(body)
    .map((row): Finding | null => {
      const risk = normalizeRisk(pick(row, "rating", "risk"));
      if (!risk) return null;
      return makeFinding(risk, {
        issueId: pick(row, "issue id"),
        clause: pick(row, "clause / section", "clause", "section"),
        issue: pick(row, "issue"),
        requiredAction: pick(row, "required action"),
        owner: pick(row, "owner"),
      });
    })
    .filter((f): f is Finding => f !== null);
}

function clauseSegments(clause: string): string[] {
  return clause
    .toLowerCase()
    .split(/\s*[\/|]\s*/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/**
 * Score how well a Suggested-Redlines row matches a given finding. Higher = more
 * specific. Pinning is greedy by score so we never let a generic redline (e.g.
 * one matching just "Preamble") attach to the first finding that happens to
 * contain that substring while a more-specific row (e.g. "Preamble / Parties")
 * exists in the same table.
 */
function scoreMatch(
  rowIssueId: string,
  rowClause: string,
  finding: Finding,
): number {
  if (rowIssueId && finding.issueId && rowIssueId === finding.issueId) return 100;
  if (!rowClause) return 0;
  const r = rowClause.toLowerCase().trim();
  const f = finding.clause.toLowerCase().trim();
  if (!f) return 0;
  if (r === f) return 80;

  const rSegs = clauseSegments(rowClause);
  const fSegs = clauseSegments(finding.clause);
  if (rSegs.length === 0 || fSegs.length === 0) return 0;

  // Redline-clause segments are ALL present in the finding's clause path.
  // E.g. row "Preamble / Parties" matches finding "Preamble / Parties" (same
  // length) > finding with extra segments. Score scales with redline specificity.
  if (rSegs.every((s) => fSegs.includes(s))) return 40 + rSegs.length * 2;

  // The finding's clause segments are ALL present in the redline's clause.
  // Inverse direction — slightly weaker because the finding is the broader of
  // the two, but still a real signal.
  if (fSegs.every((s) => rSegs.includes(s))) return 20 + fSegs.length * 2;

  // Last-resort substring overlap — kept so legacy "Section 5 — Term" style
  // free-form clause names still match across small wording drift.
  if (f.includes(r) || r.includes(f)) return 10;

  return 0;
}

function mergeRedlines(findings: Finding[], body: string): void {
  const rows = parseTable(body);
  if (rows.length === 0) return;

  // Each finding independently picks its best-scoring redline row. Same row
  // can be claimed by multiple findings (e.g. the LLM emits one parent-level
  // row "Preamble" covering both "Preamble / Effective Date" and "Preamble /
  // Parties" — both findings then show that redline rather than one card
  // having it and the other being empty). Exact-match rows (score 80+) still
  // outscore segment-subset rows (40+), so when the LLM IS specific each
  // finding gets its own dedicated wording.
  for (const finding of findings) {
    let bestScore = 0;
    let bestRow: Record<string, string> | null = null;

    for (const row of rows) {
      const proposed = pick(row, "proposed wording or instruction", "proposed wording", "instruction");
      if (!proposed) continue;
      const rowIssueId = pick(row, "issue id");
      const rowClause = pick(row, "clause / section", "clause");
      const score = scoreMatch(rowIssueId, rowClause, finding);
      if (score > bestScore) {
        bestScore = score;
        bestRow = row;
      }
    }

    if (!bestRow) continue;
    const proposed = pick(bestRow, "proposed wording or instruction", "proposed wording", "instruction");
    // Prefer the quoted portion when the LLM phrases the cell as
    // 'Replace "X" with "Y"' or "Insert: 'Y'".
    const quoted = extractQuoted(proposed);
    finding.redline = quoted || proposed;
    const action = pick(bestRow, "action");
    const externalComment = pick(bestRow, "external comment");
    if (action && !finding.requiredAction) finding.requiredAction = action;
    if (externalComment) finding.externalComment = externalComment;
  }
}

function parseBlockerRows(body: string): Blocker[] {
  return parseTable(body).map((row) => ({
    issueId: pick(row, "issue id"),
    type: pick(row, "type"),
    clause: pick(row, "clause / section", "clause"),
    whyItBlocks: pick(row, "why it blocks signature", "why it blocks"),
    requiredAction: pick(row, "required action"),
    approverOwner: pick(row, "approver / owner", "approver"),
  }));
}

/** The words that name a clause, without the generic "Section" / "Clause" and numbers. */
function clauseWords(clause: string): string[] {
  return (clause.toLowerCase().match(/\p{L}{4,}/gu) ?? []).filter((w) => w !== "section" && w !== "clause");
}

/** "Section 3(i) (Non-compete)" → "3(i)"; "" when the clause doesn't start with a number. */
function sectionNumber(clause: string): string {
  const m = /^\s*(?:(?:section|clause|paragraph)\s+|§\s*|s\.\s*)?(\d+(?:\.\d+)*(?:\([a-z0-9]{1,4}\))*)/i.exec(clause);
  return m ? m[1].toLowerCase() : "";
}

/**
 * Does this Red/Missing row describe this finding? Yes on the same clause, or on the
 * same Issue ID when the clauses share a word or the section number (the second table
 * often shortens "Section 3 (Recipients)" to "Section 3"). The ID alone is not enough:
 * the model sometimes restarts the numbering in the second table, and its row 3 is
 * then a different item from finding 3.
 */
function isSameItem(finding: Finding, row: Blocker): boolean {
  const clause = finding.clause.toLowerCase().trim();
  if (clause !== "" && row.clause.toLowerCase().trim() === clause) return true;
  if (row.issueId === "" || row.issueId !== finding.issueId) return false;
  const number = sectionNumber(finding.clause);
  if (number !== "" && sectionNumber(row.clause) === number) return true;
  const words = clauseWords(finding.clause);
  return clauseWords(row.clause).some((w) => words.includes(w));
}

/**
 * Red / Missing Context rows that Key Findings does not have, as findings.
 *
 * The format wants every item in Key Findings, but the model sometimes lists a
 * serious one only in the "Red and Missing Context Items" table (27 of 295 saved
 * reviews, 2026-12-24). Dropping it hides a blocker from the attorney. For an item
 * in both tables Key Findings still decides the rating.
 */
function findingsOnlyInBlockerTable(findings: Finding[], rawBlockerRows: Blocker[]): Finding[] {
  return rawBlockerRows.flatMap((b) => {
    const risk = normalizeRisk(b.type);
    if (risk !== "RED" && risk !== "MISSING_CONTEXT") return [];
    if (findings.some((f) => isSameItem(f, b))) return [];
    return [
      makeFinding(risk, {
        issueId: b.issueId,
        clause: b.clause,
        issue: b.whyItBlocks,
        requiredAction: b.requiredAction,
        owner: b.approverOwner,
      }),
    ];
  });
}

/**
 * Derive the spec-conformant Blockers list: every Red / Missing Context finding,
 * with "why it blocks" + "approver" from its Red/Missing row when there is one.
 *
 * The raw table is not shown as it is, because the model is often non-conformant:
 * it puts Yellow rows in there, or omits a Red/Missing Context finding. `findings`
 * must already hold the rows only the raw table had (findingsOnlyInBlockerTable).
 */
function deriveBlockers(findings: Finding[], rawBlockerRows: Blocker[]): Blocker[] {
  return findings
    .filter((f) => f.risk === "RED" || f.risk === "MISSING_CONTEXT")
    .map((f) => {
      // Two problems in one clause share its name, so the row with the same ID goes first.
      const rows = rawBlockerRows.filter((b) => isSameItem(f, b));
      const row = rows.find((b) => b.issueId === f.issueId) ?? rows[0];
      return {
        issueId: f.issueId,
        type: f.risk === "RED" ? "Red" : "Missing Context",
        clause: f.clause,
        whyItBlocks: row?.whyItBlocks || f.issue,
        requiredAction: row?.requiredAction || f.requiredAction,
        approverOwner: row?.approverOwner || f.owner,
      };
    });
}

function parseQuestions(body: string): BusinessQuestion[] {
  return parseTable(body).map((row) => ({
    question: pick(row, "question"),
    whyItMatters: pick(row, "why it matters"),
    owner: pick(row, "owner"),
  }));
}

export function parseContractReview(markdown: string): ReviewSummary {
  const sections = splitSections(markdown);

  const header = parseHeader(sections.get("review summary") ?? "");
  const findings = parseFindings(sections.get("key findings") ?? "");
  const rawBlockerRows = parseBlockerRows(sections.get("red and missing context items") ?? "");
  const businessQuestions = parseQuestions(sections.get("business questions") ?? "");
  const gate = parseGate(sections.get("no signature checklist result") ?? "");

  findings.push(...findingsOnlyInBlockerTable(findings, rawBlockerRows));

  mergeRedlines(findings, sections.get("suggested redlines / fallbacks") ?? "");

  findings.sort((a, b) => RISK_ORDER[a.risk] - RISK_ORDER[b.risk]);

  // Derive the spec-conformant blockers list AFTER findings are populated +
  // sorted, so the blockers, the cards and the counts always reconcile.
  const blockers = deriveBlockers(findings, rawBlockerRows);

  const counts = {
    red: findings.filter((f) => f.risk === "RED").length,
    yellow: findings.filter((f) => f.risk === "YELLOW").length,
    green: findings.filter((f) => f.risk === "GREEN").length,
    missingContext: findings.filter((f) => f.risk === "MISSING_CONTEXT").length,
  };

  return {
    header,
    findings,
    blockers,
    businessQuestions,
    gate,
    counts,
    contractType: header.contractType || undefined,
    reviewingAs: header.trinetixRole || undefined,
    overall: header.overallStatus || undefined,
  };
}
