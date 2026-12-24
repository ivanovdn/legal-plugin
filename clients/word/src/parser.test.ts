// Parser sanity check for the team's required output format.
// Run with: npx tsx src/parser.test.ts
import { parseContractReview } from "./parser";
import { pass } from "./testAssert";

// ──────────────────────────────────────────────────────────────────────────
// Sample 1 — full happy-path NDA review in the team's required format
// (Review Summary, Key Findings, Red/Missing, Suggested Redlines, Business
//  Questions, No Signature Checklist Result with DO NOT SEND).
// ──────────────────────────────────────────────────────────────────────────

const sample1 = `# Review Summary
Overall status: Not ready
Contract type: Mutual NDA
Counterparty: ACME Inc
Trinetix role: Receiving + Disclosing
Version reviewed: v1.0 (2026-01-15)
Main business context: Pre-engagement diligence for SaaS rollout.

# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| NDA-002 | Section 1 — Definition of CI | Yellow | Only marked information protected — definition says "any Confidential Information must be marked or identified in writing." | Broaden to include oral and unmarked. | Legal owner |
| NDA-006 | Section 5 — Term | Red | Term is 6 months — "this Agreement shall terminate six (6) months after the Effective Date." Trade secrets get no continuing protection. | Extend to 2 years; trade secrets indefinite. | CLCO |
| NDA-010 | Section 8 — Governing law | Green | Tennessee/AAA — matches template. | None. | Legal owner |
| NDA-MISSING-1 | Whole agreement | Missing Context | Counterparty's expected disclosures unknown. | Confirm whether ACME will share source code or pricing. | Sales |

# Red and Missing Context Items
| Issue ID | Type | Clause / section | Why it blocks signature | Required action | Approver / owner |
| --- | --- | --- | --- | --- | --- |
| NDA-006 | Red | Section 5 — Term | Six-month term is below acceptable floor; trade secrets unprotected. | Extend to 2 years + indefinite trade-secret survival. | CLCO |
| NDA-MISSING-1 | Missing Context | Whole agreement | Counterparty's expected disclosures unknown — can't size the risk. | Confirm whether ACME will share source code or pricing. | Sales |

# Approved Deviations
| Issue ID | Deviation | Approver | Evidence | Final wording checked |
| --- | --- | --- | --- | --- |

# Suggested Redlines / Fallbacks
| Clause / section | Action | Proposed wording or instruction | External comment |
| --- | --- | --- | --- |
| Section 1 — Definition of CI | Replace | "Confidential Information means any non-public business, technical, financial, or commercial information disclosed in any form, whether or not marked." | We suggest aligning this clause with the agreed SOW structure. |
| Section 5 — Term | Replace | "This Agreement shall remain in effect for two (2) years; trade secrets shall remain protected for as long as they remain trade secrets." | This obligation should apply only to matters within Vendor's reasonable control. |

# Business Questions
| Question | Why it matters | Owner |
| --- | --- | --- |
| Will ACME share source code? | Determines whether source-code provisions are required. | Sales |
| Is portfolio-use needed? | Affects deliverable-examples clause. | Sales |

# No Signature Checklist Result
Overall status: Do not send for signature
Blocking items: NDA-006 (Term too short)
Missing context: Counterparty disclosure scope
Final recommendation: DO NOT SEND FOR SIGNATURE.
`;

const r1 = parseContractReview(sample1);

console.log("=== Sample 1: team's required format (NDA) ===");
console.log("Header:", r1.header);
console.log("Findings:", r1.findings.length, r1.findings.map((f) => `${f.risk} ${f.clause}`));
console.log("Blockers:", r1.blockers.length);
console.log("Questions:", r1.businessQuestions.length);
console.log("Gate:", r1.gate);
console.log("Counts:", r1.counts);

pass(r1.header.contractType === "Mutual NDA", "header contractType");
pass(r1.header.overallStatus === "Not ready", "header overallStatus");
pass(r1.findings.length === 4, "4 findings parsed");
pass(r1.findings[0].risk === "RED", "RED first (sort order)");
pass(r1.findings[3].risk === "GREEN", "GREEN last (sort order)");
pass(
  r1.counts.red === 1 && r1.counts.yellow === 1 && r1.counts.green === 1 && r1.counts.missingContext === 1,
  "counts",
);
pass(r1.findings[0].issueId === "NDA-006", "issueId carried");
pass(r1.findings[0].owner === "CLCO", "owner column");
pass(r1.findings[0].requiredAction.includes("Extend to 2 years"), "requiredAction populated");
pass(r1.blockers.length === 2, "2 blockers (Red + Missing Context)");
pass(r1.blockers[1].type === "Missing Context", "Missing Context type preserved");
pass(r1.businessQuestions.length === 2, "2 business questions");
pass(r1.gate.ready === false, "gate NOT ready (DO NOT SEND)");
pass(r1.gate.finalRecommendation.includes("DO NOT SEND"), "gate finalRecommendation");

// Quote extraction: NDA-006 issue text has quoted current text
const term = r1.findings.find((f) => f.issueId === "NDA-006");
pass(!!term && term.currentText.includes("six (6) months"), "currentText extracted from quoted Issue");

// Redline merge: the Suggested Redlines row "Section 5 — Term" should land on the Term finding
pass(!!term && term.redline.includes("two (2) years"), "redline merged from Suggested Redlines table");
pass(!!term && !!term.externalComment, "externalComment merged");

// ──────────────────────────────────────────────────────────────────────────
// Sample 2 — happy path with Signature may proceed
// ──────────────────────────────────────────────────────────────────────────

const sample2 = `# Review Summary
Overall status: Ready for legal approval
Contract type: NDA

# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| NDA-001 | Section 1 — Type | Green | Mutual NDA — appropriate. | None. | Legal owner |

# No Signature Checklist Result
Overall status: Ready for signature
Blocking items: None
Missing context: None
Final recommendation: Signature may proceed, subject to normal internal signing authority and final business confirmation.
`;

const r2 = parseContractReview(sample2);
console.log("\n=== Sample 2: clean signature-may-proceed path ===");
console.log("Gate:", r2.gate);
pass(r2.gate.ready === true, "gate ready");
pass(r2.findings.length === 1 && r2.findings[0].risk === "GREEN", "single green finding");
pass(r2.counts.red === 0 && r2.counts.green === 1, "counts");

// ──────────────────────────────────────────────────────────────────────────
// Sample 3 — Missing Context rating + anchor candidates
// ──────────────────────────────────────────────────────────────────────────

const sample3 = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| MSA-X | Section 12 — Indemnity | Missing Context | Cap size not specified in the deal sheet. | Confirm deal size with Sales. | Finance |
| NDA-Y | Preamble / Effective Date | Missing Context | Effective date is a placeholder. | Fill date. | Sales |
`;

const r3 = parseContractReview(sample3);
console.log("\n=== Sample 3: Missing Context rating + anchors ===");
const indem = r3.findings.find((f) => f.issueId === "MSA-X")!;
const effDate = r3.findings.find((f) => f.issueId === "NDA-Y")!;
console.log("MSA-X anchors:", indem.anchors);
console.log("NDA-Y anchors:", effDate.anchors);

pass(indem.risk === "MISSING_CONTEXT", "Missing Context risk parsed");
pass(r3.counts.missingContext === 2, "missingContext count");

// Anchor strategy: for meta-textual Issue cells, the clause-name segments
// must lead so the Word add-in can locate the section in the doc.
pass(effDate.anchors.includes("Effective Date"), "anchors include last clause segment");
pass(effDate.anchors.includes("Preamble"), "anchors include first clause segment");
pass(
  effDate.anchors.indexOf("Effective Date") < effDate.anchors.indexOf("Effective date is a placeholder."),
  "clause-segment anchor ranks BEFORE meta-textual issue verbatim",
);
pass(effDate.hasQuotedText === false, "hasQuotedText=false for meta-textual Issue (no quotes)");
pass(indem.hasQuotedText === false, "hasQuotedText=false when no quotes in Issue");

// Sample 1's NDA-006 Issue DOES include quoted text — hasQuotedText should be true
pass(term!.hasQuotedText === true, "hasQuotedText=true when Issue cell quotes current wording");

// ──────────────────────────────────────────────────────────────────────────
// Sample 4b — backtick-delimited current wording (signature-block placeholders).
// The local LLM wraps the real doc text in `backticks`; extractQuoted (straight/
// curly only) misses it, so before the backtick-anchor fix these findings fell
// through to a clause-name label ("Signatory Name") that isn't in the document
// and couldn't be located. The backtick literal must become the primary anchor.
// ──────────────────────────────────────────────────────────────────────────

const sampleSig = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| SIG-1 | Execution Block / Signatory Name | Missing Context | \`Signed by: [__]\` | Insert authorized signatory's printed name. | Counterparty |
| SIG-2 | Execution Block / Title | Missing Context | \`Title: [__]\` | Insert authorized signatory's title. | Counterparty |
| SIG-3 | Execution Block / Entity | Missing Context | \`for and on behalf of [__]\` | Insert counterparty legal entity name. | Counterparty |
`;

const rSig = parseContractReview(sampleSig);
console.log("\n=== Sample 4b: backtick-delimited current wording ===");
const sig1 = rSig.findings.find((f) => f.issueId === "SIG-1")!;
const sig2 = rSig.findings.find((f) => f.issueId === "SIG-2")!;
const sig3 = rSig.findings.find((f) => f.issueId === "SIG-3")!;
console.log("SIG-1 anchors:", sig1.anchors);

pass(sig1.anchors[0] === "Signed by: [__]", "backtick literal is the PRIMARY anchor (SIG-1)");
pass(sig1.currentText === "Signed by: [__]", "currentText is the backtick literal (SIG-1)");
pass(sig2.anchors[0] === "Title: [__]", "backtick literal is the primary anchor (SIG-2)");
pass(sig3.anchors[0] === "for and on behalf of [__]", "backtick literal is the primary anchor (SIG-3)");
// The backtick literal must rank BEFORE the non-existent clause-name label.
pass(
  sig1.anchors.indexOf("Signed by: [__]") < sig1.anchors.indexOf("Signatory Name"),
  "backtick anchor ranks before the clause-name label",
);
// hasQuotedText is intentionally NOT flipped by backticks — it drives the card's
// replace-vs-fill-manually message and reads straight/curly quotes only.
pass(sig1.hasQuotedText === false, "hasQuotedText stays false for backtick-only Issue (card message unchanged)");

// ──────────────────────────────────────────────────────────────────────────
// Sample 4c — MSA/SOW: a whole signature block bundled on ONE line, joined by
// " / ". The joined string isn't in the doc verbatim (fields sit on separate
// paragraphs), so each " / "-separated field segment must also become an anchor
// so the locator can land on the first real field.
// ──────────────────────────────────────────────────────────────────────────

const sampleMsaSig = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| SIG-M | Signature Block (Main) | Missing Context | Current wording: \`Signed by: [__] / Title: [__] / for and on behalf of [__]\` | Complete signatory names, titles, and entity names. | Sales/Deal Lead |
`;

const rMsaSig = parseContractReview(sampleMsaSig);
console.log("\n=== Sample 4c: MSA bundled signature block ===");
const sigM = rMsaSig.findings.find((f) => f.issueId === "SIG-M")!;
console.log("SIG-M anchors:", sigM.anchors);

// The whole joined block is still the primary anchor (card display), but each
// field segment is present so the locator has something matchable.
pass(sigM.anchors[0] === "Signed by: [__] / Title: [__] / for and on behalf of [__]", "bundled block is primary anchor (SIG-M)");
pass(sigM.anchors.includes("Signed by: [__]"), "split field segment: Signed by (SIG-M)");
pass(sigM.anchors.includes("Title: [__]"), "split field segment: Title (SIG-M)");
pass(sigM.anchors.includes("for and on behalf of [__]"), "split field segment: entity line (SIG-M)");
// The matchable segment must rank BEFORE the un-locatable clause-name label.
pass(
  sigM.anchors.indexOf("Signed by: [__]") < sigM.anchors.indexOf("Signature Block (Main)"),
  "split segment ranks before the clause-name label (SIG-M)",
);

// Guard: a " / " that is NOT a multi-field bundle (single-field backtick) is left
// intact — no spurious splitting.
pass(sig1.anchors.filter((a) => a === "Signed by: [__]").length === 1, "single-field backtick not spuriously split (SIG-1)");

// Guard: a padded " / " whose segments are NOT field-like (no colon label, no
// blank placeholder) must NOT split — e.g. a bundled heading in backticks.
const sampleNonField = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| NF-1 | Section 1 | Yellow | Current wording: \`Confidentiality / Non-Disclosure\` | Align headings. | Legal owner |
`;
const nf = parseContractReview(sampleNonField).findings.find((f) => f.issueId === "NF-1")!;
pass(nf.anchors[0] === "Confidentiality / Non-Disclosure", "non-field ' / ' heading stays whole (primary anchor)");
pass(!nf.anchors.includes("Confidentiality") && !nf.anchors.includes("Non-Disclosure"), "non-field ' / ' heading NOT split into segments");

// ──────────────────────────────────────────────────────────────────────────
// Sample 4 — graceful on empty / unrelated input
// ──────────────────────────────────────────────────────────────────────────

const r4 = parseContractReview("Some unrelated prose with no tables.");
console.log("\n=== Sample 4: empty input ===");
pass(r4.findings.length === 0, "no findings on unrelated prose");
pass(r4.gate.ready === false, "gate defaults to not-ready");
pass(r4.blockers.length === 0, "no blockers");

// ──────────────────────────────────────────────────────────────────────────
// Sample 5 — cross-card redline contamination (regression test)
// Two findings under the same "Preamble" parent. The Suggested Redlines table
// names each child specifically. The old substring-only matcher would attach
// the FIRST row to the FIRST finding regardless of specificity; the scored
// matcher must pair them correctly.
// ──────────────────────────────────────────────────────────────────────────

const sample5 = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| F1 | Preamble / Effective Date | Missing Context | Effective date is a placeholder. | Fill date. | Sales |
| F2 | Preamble / Parties | Missing Context | Counterparty name and address are placeholders. | Fill counterparty details. | Sales |

# Suggested Redlines / Fallbacks
| Clause / section | Action | Proposed wording or instruction | External comment |
| --- | --- | --- | --- |
| Preamble / Parties | Insert | Insert [Legal Name], [Address] | — |
| Preamble / Effective Date | Insert | Insert [Month] [Date], [Year] | — |
`;

const r5 = parseContractReview(sample5);
const effDateF = r5.findings.find((f) => f.issueId === "F1")!;
const partiesF = r5.findings.find((f) => f.issueId === "F2")!;
console.log("\n=== Sample 5: cross-card contamination regression ===");
console.log("Effective Date redline:", effDateF.redline);
console.log("Parties redline:        ", partiesF.redline);

pass(
  effDateF.redline.includes("Month") && !effDateF.redline.includes("Legal Name"),
  "Effective Date gets its OWN redline, not the Parties one",
);
pass(
  partiesF.redline.includes("Legal Name") && !partiesF.redline.includes("Month"),
  "Parties gets its OWN redline, not the Effective Date one",
);

// ──────────────────────────────────────────────────────────────────────────
// Sample 5b — Blockers card is spec-conformant (drops Yellow, fills omissions).
//
// Real failure mode from user testing: the LLM put a Yellow row in the
// "Red and Missing Context Items" table (spec says only Red + Missing
// Context belong there), and ALSO omitted one Missing Context entry that
// existed in Key Findings. The derived Blockers list must:
//   - exclude the rogue Yellow row
//   - include the omitted Missing Context row (enriched from Key Findings)
//   - take "why it blocks" / "approver" from the raw table when present
// ──────────────────────────────────────────────────────────────────────────

const sample5b = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| 1 | Preamble / Effective Date | Missing Context | Date is a placeholder. | Fill date. | Sales |
| 2 | Structure of the Agreement | Yellow | SOW precedence undermines MSA. | Revise. | Legal |
| 3 | Indemnity Exceptions | Red | Uncapped indemnity. | Apply cap. | CLCO |
| 4 | Information Security & Privacy | Missing Context | No DPA attached. | Request data flow. | Privacy |

# Red and Missing Context Items
| Issue ID | Type | Clause / section | Why it blocks signature | Required action | Approver / owner |
| --- | --- | --- | --- | --- | --- |
| 1 | Missing Context | Preamble / Effective Date | Unfilled legal names, dates. | Complete all placeholders. | Sales / Legal |
| 2 | Yellow | Structure of the Agreement | SOW precedence undermines IP. | Revise to MSA-prevailing. | Legal |
| 3 | Red | Indemnity Exceptions | Uncapped liability. | Apply cap or escalate. | CLCO |
`;

const r5b = parseContractReview(sample5b);
console.log("\n=== Sample 5b: Blockers card spec-conformance ===");
console.log("Blockers:", r5b.blockers.map((b) => `${b.type} :: ${b.clause}`));

pass(r5b.blockers.length === 3, "blockers: 3 entries (1 Red + 2 Missing Context — Yellow dropped)");
pass(
  r5b.blockers.every((b) => b.type === "Red" || b.type === "Missing Context"),
  "blockers: no Yellow leakage",
);
pass(
  !r5b.blockers.some((b) => b.clause === "Structure of the Agreement"),
  "blockers: Yellow row excluded",
);
pass(
  r5b.blockers.some((b) => b.clause === "Information Security & Privacy"),
  "blockers: omitted Missing Context entry filled in from Key Findings",
);
// The Effective Date entry should pick up the richer "why it blocks" from the
// raw blockers table (vs falling back to the shorter Key Findings issue text).
const effDateBlocker = r5b.blockers.find((b) => b.clause === "Preamble / Effective Date");
pass(
  !!effDateBlocker && effDateBlocker.whyItBlocks.includes("Unfilled legal names"),
  "blockers: 'why it blocks' enriched from raw table when present",
);
// The InfoSec entry has no raw row → fall back to Key Findings' issue text.
const infoSecBlocker = r5b.blockers.find((b) => b.clause === "Information Security & Privacy");
pass(
  !!infoSecBlocker && infoSecBlocker.whyItBlocks === "No DPA attached.",
  "blockers: 'why it blocks' falls back to Key Findings issue when no raw row",
);

// ──────────────────────────────────────────────────────────────────────────
// Sample 6 — LLM emits a parent-level redline covering multiple children.
// Real failure mode observed on the local LLM: instead of two rows
// ("Preamble / Effective Date" and "Preamble / Parties"), it emits ONE row
// with clause "Preamble" whose wording covers both blanks. Both child
// findings should still get the redline rendered on their card.
// ──────────────────────────────────────────────────────────────────────────

const sample6 = `# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
| --- | --- | --- | --- | --- | --- |
| 1 | Preamble / Effective Date | Missing Context | Effective date is a placeholder. | Fill date. | Sales |
| 2 | Preamble / Parties | Missing Context | Counterparty name and address are placeholders. | Fill counterparty details. | Sales |
| 3 | Execution | Missing Context | Signatory name/title placeholders. | Fill signatory details. | Sales |

# Suggested Redlines / Fallbacks
| Clause / section | Action | Proposed wording or instruction | External comment |
| --- | --- | --- | --- |
| Preamble | Fill placeholders | Insert [Legal Name], [Address], [Month] [Date], [Year]. | N/A |
| Execution | Fill placeholders | Insert signatory name and title. | N/A |
`;

const r6 = parseContractReview(sample6);
const f1 = r6.findings.find((f) => f.issueId === "1")!;
const f2 = r6.findings.find((f) => f.issueId === "2")!;
const f3 = r6.findings.find((f) => f.issueId === "3")!;
console.log("\n=== Sample 6: parent-level redline propagation ===");
console.log("F1 redline:", f1.redline);
console.log("F2 redline:", f2.redline);
console.log("F3 redline:", f3.redline);
pass(!!f1.redline, "F1 (Effective Date) inherits the Preamble redline");
pass(!!f2.redline, "F2 (Parties) inherits the Preamble redline");
pass(f3.redline.includes("signatory"), "F3 (Execution) keeps its own redline");
pass(f1.redline === f2.redline, "F1 and F2 share the same parent-level wording");

// ──────────────────────────────────────────────────────────────────────────
// Sample 7 — playbook v1.1's three verdicts (spec 2026-11-27 §4). The gate's
// "Overall status" decides when it names exactly one verdict; otherwise the
// whole section is searched, with "do not send for signature" winning.
// ──────────────────────────────────────────────────────────────────────────

const gateOf = (gateBody: string) =>
  parseContractReview(`# Review Summary\nOverall status: x\n\n# No Signature Checklist Result\n${gateBody}\n`).gate;

console.log("\n=== Sample 7: v1.1 verdicts ===");
const legalDespiteDoNotSend = gateOf(
  "Overall status: Ready for Legal’s final review\nBlocking items: none\n" +
    "Final recommendation: Do not send for signature until Legal approves the wording.",
);
pass(legalDespiteDoNotSend.status === "legal_review", "legal review despite a do-not-send recommendation");
pass(legalDespiteDoNotSend.ready === false, "legal review is not ready");
pass(gateOf("Overall status: Ready for Legal's final review").status === "legal_review", "straight apostrophe reads as legal review");
pass(gateOf("**Overall status:** Ready for Legal’s final review").status === "legal_review", "bold key reads as legal review");
pass(gateOf("| Overall status: | Do not send for signature |").status === "blocked", "table-form gate reads as blocked");
pass(
  gateOf(
    "Overall status: Do not send for signature / Ready for Legal's final review / Signature may proceed\nBlocking items: none",
  ).status === "blocked",
  "echoed options line falls back to the section: blocked",
);
const copied = gateOf(
  "Overall status: the verdict from the signature check at the end of this playbook, in its exact words\n" +
    "Final recommendation: Signature may proceed, subject to normal internal signing authority and final business confirmation.",
);
pass(copied.status === "ready", "copied placeholder falls back to the section: ready");
const proceeds = gateOf(
  "Overall status: Signature may proceed, subject to normal internal signing authority and final business confirmation.",
);
pass(proceeds.status === "ready" && proceeds.ready === true, "signature may proceed reads as ready");
pass(gateOf("Overall status: Ready for signature").status === "ready", "old vocabulary: ready for signature");
pass(gateOf("Overall status: Do not send for signature").status === "blocked", "old vocabulary: do not send");
pass(r1.gate.status === "blocked" && r2.gate.status === "ready" && r4.gate.status === "blocked",
  "earlier samples keep their verdicts (1 blocked, 2 ready, 4 blocked)");
// A negated verdict is not that verdict ("Overall status: Not ready for signature"
// read as ready once the status line decided — found re-scoring the case set, 2026-11-27).
pass(gateOf("Overall status: Not ready for signature\nFinal recommendation: DO NOT SEND FOR SIGNATURE.").status === "blocked",
  "negated: not ready for signature reads as blocked");
pass(gateOf("Overall status: Not ready for Legal's final review").status === "blocked",
  "negated: not ready for Legal's final review reads as blocked");

// Final review, 2026-11-27: a status line naming "ready" must never beat a DO NOT SEND
// in the same gate (the old parser's veto), and negations other than "not" count too.
pass(gateOf("Overall status: Signature may proceed, subject to normal internal signing authority and final business confirmation.\n" +
  "Final recommendation: DO NOT SEND FOR SIGNATURE until the blanks are filled.").status === "blocked",
  "veto: signature may proceed + do not send reads as blocked");
pass(gateOf("Overall status: Ready for signature\nFinal recommendation: Do not send for signature until X.").status === "blocked",
  "veto: old ready for signature + do not send reads as blocked");
pass(gateOf("Overall status: Not yet ready for signature\nFinal recommendation: Do not send for signature until X.").status === "blocked",
  "negated: not yet ready for signature reads as blocked");
pass(gateOf("Overall status: The NDA isn't ready for signature").status === "blocked",
  "negated: isn't ready for signature reads as blocked");
pass(gateOf("Overall status: Ready for Legal’s final review — not ready for signature until Legal approves").status === "legal_review",
  "legal review with a negated signature readiness stays legal review");

// A bare "Missing" rating is Missing Context (a v1.1 measurement run wrote it for every
// blank, 2026-11-27); normalizeRisk returned null, so those findings dropped out of the pane.
const bareMissing = parseContractReview(`# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
|---|---|---|---|---|---|
| K-1 | Notice | Missing | Notice shall be sent by email to: ___ | Fill blank before signature. | Legal |
`);
pass(bareMissing.findings.length === 1 && bareMissing.findings[0].risk === "MISSING_CONTEXT",
  "bare Missing rating reads as Missing Context");
pass(bareMissing.blockers.length === 1, "bare Missing finding is a blocker");

// ──────────────────────────────────────────────────────────────────────────
// Sample 12 — a serious item listed ONLY in "Red and Missing Context Items".
// Seen in 27 of 295 saved reviews (2026-12-24): the model leaves the Red rows
// out of Key Findings, and the pane showed the attorney nothing about them.
// Such a row becomes a finding, so its card, the counts and the blockers agree.
// ──────────────────────────────────────────────────────────────────────────

const onlyInSecondTable = parseContractReview(`# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
|---|---|---|---|---|---|
| 1 | Preamble / Parties | Missing Context | Name is blank. | Fill name. | Sales |
| 2 | Section 7 / Term | Yellow | Three-year term. | Confirm. | Legal |
| 3 | Section 5 / Return | Red | No legal copy. | Add exception. | Legal |

# Red and Missing Context Items
| Issue ID | Type | Clause / section | Why it blocks signature | Required action | Approver / owner |
|---|---|---|---|---|---|
| 1 | Missing Context | Preamble / Parties | Party unknown. | Fill name. | Sales |
| 2 | Red | Section 7 / Term | Trade secrets end. | Protect them. | Legal |
| 3 | Missing Context | Signature Block | "Signed by: [__]" is blank. | Complete it. | Business |
| 9 | Red | Section 2b / Recipients | "solely to employees" shuts out advisers. | Allow advisers. | CLCO |
| 10 | Yellow | Section 9 / Remedies | Injunctions. | None. | Legal |

# Suggested Redlines / Fallbacks
| Issue ID | Clause / section | Action | Proposed wording or instruction | External comment |
|---|---|---|---|---|
| 9 | Section 2b / Recipients | Replace | to employees and professional advisers | Needed for advice. |
`);
const onlyRed = onlyInSecondTable.findings.find((f) => f.clause === "Section 2b / Recipients");
pass(onlyRed?.risk === "RED", "second-table-only Red becomes a finding");
pass(onlyRed?.issue === '"solely to employees" shuts out advisers.', "its issue text is 'why it blocks'");
pass(onlyRed?.anchors[0] === "solely to employees", "its quote can be located in the document");
pass(onlyRed?.redline === "to employees and professional advisers", "it gets its suggested redline");
pass(onlyRed?.owner === "CLCO" && onlyRed?.requiredAction === "Allow advisers.", "it keeps action and approver");
pass(
  onlyInSecondTable.blockers.map((b) => b.clause).sort().join("; ") ===
    "Preamble / Parties; Section 2b / Recipients; Section 5 / Return; Signature Block",
  "blockers: both tables, each item once, no Yellow",
);
pass(
  onlyInSecondTable.counts.red === 2 && onlyInSecondTable.counts.missingContext === 2,
  "counts include the second-table-only items",
);
pass(
  onlyInSecondTable.findings.filter((f) => f.clause === "Section 7 / Term").map((f) => f.risk).join() === "YELLOW",
  "Key Findings still decides the rating of an item in both tables",
);
// The second table restarted its numbering: its row 3 is not Key Finding 3.
pass(
  onlyInSecondTable.blockers.find((b) => b.clause === "Section 5 / Return")?.whyItBlocks === "No legal copy.",
  "a renumbered row does not lend its text to another item",
);
pass(
  parseContractReview(`# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
|---|---|---|---|---|---|
| I4 | Liability (no clause) | Red | Nothing on misuse. | Add clause. | Legal |

# Red and Missing Context Items
| Issue ID | Type | Clause / section | Why it blocks signature | Required action | Approver / owner |
|---|---|---|---|---|---|
| I4 | Red | Liability (absence) | No recourse. | Add clause. | CLCO |
`).blockers.map((b) => b.whyItBlocks).join() === "No recourse.",
  "same ID, clause worded differently: one item, enriched",
);

// ──────────────────────────────────────────────────────────────────────────
// Sample 13 — a cell holding an escaped pipe (`\|`). Splitting the row on it
// shifted every column, no rating was recognised and all 11 findings vanished
// (a saved review of a public NDA, 2026-12-24).
// ──────────────────────────────────────────────────────────────────────────

const escapedPipe = parseContractReview(`# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
|---|---|---|---|---|---|
| F-01 | Preamble \\| "by and between" | Red | Party not named. | Name it. | Sales |
| F-02 | Section 7 | Yellow | Illinois law. | Confirm. | Legal \\|
`);
pass(escapedPipe.findings.length === 2, "escaped pipe: no finding is lost");
pass(escapedPipe.findings[0]?.risk === "RED", "escaped pipe: the rating stays in its column");
pass(escapedPipe.findings[0]?.clause === 'Preamble | "by and between"', "escaped pipe: shown as a plain pipe");

// Two problems in one clause, listed in both tables: two items, not four, and each
// keeps its own "why it blocks" (65 duplicate cards on the saved reviews without this).
const sameClauseTwice = parseContractReview(`# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
|---|---|---|---|---|---|
| F3 | Section 2 | Red | Only employees may receive it. | Widen. | Legal |
| F4 | Section 2 | Red | Nobody answers for misuse. | Add clause. | Legal |

# Red and Missing Context Items
| Issue ID | Type | Clause / section | Why it blocks signature | Required action | Approver / owner |
|---|---|---|---|---|---|
| F3 | Red | Section 2 | Shuts out advisers. | Widen. | Legal |
| F4 | Red | Section 2 | Open liability. | Add clause. | CLCO |
`);
pass(sameClauseTwice.findings.length === 2, "two items on one clause: no duplicate cards");
pass(
  sameClauseTwice.blockers.map((b) => b.whyItBlocks).join(" ") === "Shuts out advisers. Open liability.",
  "two items on one clause: each keeps its own reason",
);

// The second table shortens "Section 3 (Permitted Recipients)" to "Section 3": same ID and
// same section number, so one item (5 duplicate cards in reviews of one public NDA, 2026-12-24). A restarted
// numbering gives the same ID to another section, and that row must still get its card.
const shortenedClause = parseContractReview(`# Key Findings
| Issue ID | Clause / section | Rating | Issue | Required action | Owner |
|---|---|---|---|---|---|
| F1 | Section 3 (Permitted Recipients) | Red | No advisers. | Add them. | Legal |
| F2 | Section 3(i) (Non-compete) | Red | Restricts competing. | Delete. | Legal |
| F3 | Section 11 (Governing Law) | Red | Swiss law. | Change. | CLCO |

# Red and Missing Context Items
| Issue ID | Type | Clause / section | Why it blocks signature | Required action | Approver / owner |
|---|---|---|---|---|---|
| F1 | Red | Section 3 | Advisers are shut out. | Add them. | Legal |
| F2 | Red | Section 3(i) | Hidden covenant. | Delete. | Legal |
| F3 | Red | Section 1 | Unmarked information is lost. | Widen. | Legal |
`);
pass(shortenedClause.findings.length === 4, "shortened clause: one card per item, and the restarted ID keeps its own");
pass(shortenedClause.blockers[0]?.whyItBlocks === "Advisers are shut out.", "shortened clause: the reason reaches its card");
