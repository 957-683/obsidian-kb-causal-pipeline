---
name: obsidian-kb-causal-pipeline
description: Verify and build zero-hallucination causal cards in an Obsidian Markdown knowledge vault. Use when auditing verbatim quotes and block anchors, creating cross-subject bidirectional links, handling Layer 2 highlights and generated annotations, or configuring the sidebar annotation CSS. Runs only on the Python standard library and requires dry-run review before any write.
---

# Obsidian KB Causal Pipeline

A local, dependency-free workflow for evidence-anchored causal cards, cross-subject candidate links, and Layer 2 annotations in Obsidian Markdown vaults. Verification establishes text integrity only; it does not certify medical meaning, dosage, or diagnosis. Cross-subject link blocks are keyword candidates, not causal evidence.

## When to Use

- Verify or repair causal cards whose bullets quote an Obsidian note through `^kb-` block anchors.
- Add or validate verbatim quotes, anchors, and card notes without model-invented evidence.
- Generate or review cross-subject candidate wikilinks in a multi-subject vault.
- Check that Layer 2 highlights (`kb-hl`) and generated callouts (`gen-`) are reversible and do not alter the source text.
- Install `obsidian/kb-annotations.css` as a vault snippet, including the wide-screen right-side annotation rail.

## Preconditions and Hard Redlines

- **Runtime:** Use Python 3.12 (`py -3.12` on Windows; `python3.12` elsewhere). The scripts require Python 3.9+ and use only the standard library. Never add third-party packages, never install or import PyMuPDF/fitz/PyMuPDF4LLM, and never introduce an AGPL dependency.
- **No invented evidence:** A card bullet is valid only with a verbatim `quote`, a uniquely resolvable `source_note`, a block anchor that exists in that source note, and an approved `card_note`. If any of these is missing, emit no card and write an `abstain_reason` instead.
- **Verbatim discipline:** Preserve characters, punctuation, units, case, and negation. The only allowed change is `…` (or `……`) for an omitted middle span, with the remaining fragments appearing in the original order. Any WARNING about an omitted negation or qualifier must be reviewed manually; it is not a pass.
- **No sensitive material:** Never commit or send API keys, credentials, real patient data, personal paths, unpublished textbook source text, or other copyrighted source text. Examples in this repository are synthetic teaching material.
- **Out-of-vault artifacts:** Reports, review exports, drafts, config files, staging copies, and backups must stay outside the production `<vault>`. Always pass an explicit external path to `--report` or `--output`; do not rely on a script's default output location.
- **Backups and writes:** `apply_cards.py --apply` creates `<note>.md.bak` beside the target note. To keep backups out of the production vault, run every `--apply` operation against an external staging copy, then copy only the final verified Markdown back. Never run `--apply` directly on the production vault.
- **Dry-run first:** Every write must be preceded by a dry run (the default, or an explicit `--dry-run`). Inspect diffs, previews, counts, and warnings before adding `--apply`. If both `--apply` and `--dry-run` are supplied, the script performs a dry run.
- **Layer 2 is presentation only:** Generated `kb-hl` highlights and `gen-` callouts never count as evidence. They must remain byte-reversibly removable from the original Markdown.
- **Production vault is read-only:** Do not modify `.obsidian/` except to install the optional CSS snippet. Do not run scans that write reports inside the vault.

## Setup

Run the commands from the repository root. Use these placeholders:

- `<vault>`: the production Obsidian vault; treat it as read-only.
- `<work>`: a work directory outside `<vault>`.
- `<staging>`: `<work>/vault`, a copy of the vault used for all writes.

Create `<work>`, copy the vault into `<staging>`, and keep drafts, config, reports, and backups under `<work>`. Read the normative specs in `prompts/01_anti_fluff_card_spec.md`, `prompts/02_draft_generation_prompt.md`, and `prompts/03_heterogeneous_audit.md` before generating or approving cards. The schema is strict: reject or abstain rather than adding fields or guessing.

## Workflow

### 1. Inventory and baseline the vault

Identify the intended `card_note`, each source note, existing `^kb-` anchors, and any same-named notes. Use vault-relative paths (without `.md`) whenever a filename is ambiguous.

Run a read-only baseline check:

```bash
py -3.12 scripts/verify_causal_cards.py --vault <staging> --folder <staging>/<card-folder>
```

Omit `--folder` to scan the whole vault. Resolve existing `ERROR` findings before adding cards. `--card-prefix`, `--anchor-prefix`, and `--link-label` exist for custom conventions; leave them at their defaults unless the vault already uses a different convention.

### 2. Add a unique block anchor (optional, dry-run first)

The target line must be an ordinary paragraph/list line, not YAML, a fenced code block, a callout line, or a line that already has a block ID.

```bash
py -3.12 scripts/apply_cards.py --vault <staging> --add-anchor --note "Domain/Topic" --line 12 --dry-run
py -3.12 scripts/apply_cards.py --vault <staging> --add-anchor --note "Domain/Topic" --line 12 --apply
```

Pass `--anchor-id kb-<unique>` to choose the anchor explicitly; otherwise the script generates a deterministic vault-unique `kb-` ID. Review the dry run before using `--apply`.

### 3. Prepare the JSON draft and render it safely

Use only these fields:

- Top level: `card_note`, `cards`, `abstain_reason`.
- `cards[]`: `title`, `relation`, `mechanism`, `bullets`, `warnings`.
- `bullets[]`: `source_note`, `label`, `quote`, `anchor`.
- `relation`: `explicit_causal`, `explicit_association`, `mechanism_hypothesis`, or `insufficient_evidence`. The last value is a termination category and must not be rendered as a card.

Keep the draft at `<work>/draft.json`. Store the exact source text in `quote`, never a paraphrase, and reference the source by the same note path and anchor you verified.

```bash
py -3.12 scripts/apply_cards.py --vault <staging> --draft <work>/draft.json --dry-run
py -3.12 scripts/apply_cards.py --vault <staging> --draft <work>/draft.json --apply
```

Review the insertion location and unified diff from the dry run. `--apply` creates an external-staging backup, writes atomically, and runs post-write verification. If verification fails, use the reported backup to roll back in staging; do not copy the failed result into the production vault.

### 4. Verify anchors, quotes, and links

```bash
py -3.12 scripts/verify_causal_cards.py --vault <staging> --folder <staging>/<card-folder>
```

Acceptance requires exit code 0 and `错误数: 0` (`ERROR = 0`). Review every `WARNING` and every card title/mechanism manually. Link targets must resolve to the intended source note, and each quote must match its anchored block verbatim.

For release or repository validation, run the bundled examples:

```bash
py -3.12 scripts/verify_causal_cards.py --vault examples --folder examples
```

### 5. Build cross-subject candidate links

Preview first:

```bash
py -3.12 scripts/build_cross_links.py --vault <staging> --preview "<note name or keyword>" --dry-run
```

Useful real options:

- `--subjects "DomainA=A,DomainB=B"`: subject directories, relative to the vault; omit to auto-discover top-level directories.
- `--max-per-subject N`, `--df-limit N`, `--fuse-core-titles`: tune link volume and high-frequency term filtering.
- `--noise-terms "term1,term2"` and `--config <work>/config.yaml`: extend the stop list or load configuration. The config supports `vault`, `subjects`, `max_per_subject`, `df_limit`, `fuse_core_titles`, `noise_terms`, `keep_terms`, `ambiguous_acronyms`, and `blocked_pairs`.

When the preview is acceptable, run it again against `<staging>` with `--apply`; only the `CROSS_LINK_START`/`CROSS_LINK_END` marker block is updated.

The generated heading is **“可能相关（仅按关键词匹配）”**. Treat it as a candidate list, never as proof of causation. Review or block misleading links with `blocked_pairs` (directional `source>target`).

### 6. Scan for markup, OCR, and LaTeX anomalies

Write every report outside the vault:

```bash
py -3.12 scripts/scan_latex_bugs.py --vault <staging> --report <work>/reports/latex_report.md --fail-on-findings
py -3.12 scripts/scan_ocr_bugs.py --root <staging> --output <work>/reports/ocr_report.md
py -3.12 scripts/export_causal_cards_review.py --folder <staging>/<card-folder> --output <work>/reports/cards_review.md
```

Useful options: `--preview N` for the LaTeX scan; `--subjects "DomainA,DomainB"` for the OCR scan; repeatable `--folder` values and `--title "<prefix>"` for the review export, with a single `--output` path.

These scans are rule-based and read-only. A clean scan does not prove that doses, units, or medical values are correct; the OCR report's manual numeric checklist still requires line-by-line review.

### 7. Handle Layer 2 markup

Inspect generated markup only with the compatibility helpers:

```bash
py -3.12 scripts/kb_markup.py strip <rendered.md> --output <work>/stripped.md
py -3.12 scripts/kb_markup.py check <original.md> <rendered.md>
```

`strip` supports `--highlights-only` and `--callouts-only`. `check` must print `ROUNDTRIP_OK`; a mismatch means the rendered note is not byte-reversibly reconstructible and must not replace the original. The compatibility layer recognizes only `<mark class="kb-hl ...">` spans and callouts whose header carries a `gen-` id; ordinary user highlights, user callouts, tables, math, and wikilinks are left untouched.

Do not treat generated text as evidence. `verify_causal_cards.py` ignores only `kb-hl` tags while checking quotes, and `build_cross_links.py` ignores generated content only during analysis; neither may alter the human-authored text.

### 8. Install the Obsidian annotation CSS

1. Copy `obsidian/kb-annotations.css` to `<vault>/.obsidian/snippets/kb-annotations.css`. Preserve any existing snippet by backing it up outside the vault first.
2. In Obsidian, open Settings → Appearance → CSS snippets, reload the list, and enable `kb-annotations`.
3. In Reading View, verify the three low-saturation highlight colors. On wide screens (at least 1100 px), `aside-r` callouts should float into a right-hand rail; narrow screens, mobile, and print must fall back to compact in-flow callouts.
4. Confirm that disabling the snippet still leaves all text readable. The CSS is optional; no generated markup hides body text.

### 9. Promote only verified results

After all checks pass, copy only the specific verified Markdown files from `<staging>` into `<vault>`. Diff before and after, exclude every `.bak`, and do not sync the staging tree wholesale. Keep the staging copy or an external archive as the rollback point. Re-run `verify_causal_cards.py` read-only on the production vault and confirm that only expected files changed.

## Script Reference

| Script | Real flags used here | Write behavior |
| --- | --- | --- |
| `verify_causal_cards.py` | `--vault`, `--folder`, `--card-prefix`, `--anchor-prefix`, `--link-label` | Read-only |
| `apply_cards.py` | `--vault`, `--draft`, `--dry-run`, `--apply`, `--add-anchor`, `--note`, `--line`, `--anchor-id` | Dry-run by default; `--apply` backs up, writes atomically, and verifies |
| `build_cross_links.py` | `--vault`, `--subjects`, `--dry-run`, `--apply`, `--preview`, `--config`, `--noise-terms`, `--max-per-subject`, `--df-limit`, `--fuse-core-titles` | Dry-run by default; `--apply` updates only the marker block |
| `scan_latex_bugs.py` | `--vault`, `--report`, `--preview`, `--fail-on-findings` | Report only |
| `scan_ocr_bugs.py` | `--root`, `--subjects`, `--output` | Report only |
| `export_causal_cards_review.py` | `--folder`, `--title`, `--output` | Review export only |
| `kb_markup.py` | `strip <input> --output`, `--highlights-only`, `--callouts-only`; `check <original> <rendered>`; `self-test` | Rewrites only the explicitly named output |

## Acceptance Criteria

- `py -3.12 -m unittest discover -s tests -v` passes all **29/29** tests.
- `py -3.12 scripts/kb_markup.py self-test` prints a passing self-test result.
- The card verifier exits 0 and reports `错误数: 0` (`ERROR = 0`); all WARNINGs are manually reviewed rather than silently accepted.
- `kb_markup.py check` prints `ROUNDTRIP_OK` for the relevant original/rendered pair.
- Reports and backups are outside the production vault; no `.bak` appears in the final vault diff.
- A passing run is still not a medical or semantic sign-off. Require human or heterogeneous-model review before publishing conclusions.
