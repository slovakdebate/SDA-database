---
target: accreditation/reviews
total_score: 23
max_score: 40
na_heuristics: 
p0_count: 0
p1_count: 3
timestamp: 2026-08-28T15-11-38Z
slug: templates-registry-accreditation-review-list-html
---
Method: dual-agent (A: rendered design review, isolated · B: measured evidence, isolated). A completed before any detector output entered synthesis. Rendered inspection performed at 1440px and 390px against static captures of real Django output.

## Design Health Score

| # | Heuristic | Score | Key Issue |
|---|-----------|-------|-----------|
| 1 | Visibility of System Status | 3 | Chips and submit states solid; no case age anywhere, only raw timestamps |
| 2 | Match System / Real World | 2 | Cieľ kontroly shows current level on suspensions; Zrušiť návrh names a návrh that does not exist |
| 3 | User Control and Freedom | 2 | Approve and suspend confirm; reject and cancel do not, and both close terminally |
| 4 | Consistency and Standards | 2 | List says 0/2 čaká, detail says Chýba + 0/2; complaint Stav is bare text where all else is a chip |
| 5 | Error Prevention | 2 | Filled green Potvrdiť zvýšenie is loudest on page while evidence reads 0/2 |
| 6 | Recognition Rather Than Recall | 2 | Evidence above decision, but on phone buttons are 3.4 screens below it, restating nothing |
| 7 | Flexibility and Efficiency | 2 | No sort, no age, no bulk, no next-case; list_query round-trip is the one win |
| 8 | Aesthetic and Minimalist Design | 3 | Genuine restraint; Chýba / 0/2 / Chýba 2 state one fact three times |
| 9 | Error Recovery | 2 | role=alert and input preservation real; focusPageMessages never targets branch errors |
| 10 | Help and Documentation | 3 | .act-consequence exemplary; nothing explains why a suspension needs two posudky |
| **Total** | | **23/40** | **Acceptable - foundation sound, decision moment still not** |

Previous run: 18/40. Control/error/recovery moved from 1s to 2s; Match to the real world fell into the gap the work opened.

## Design Specificity Verdict

Roughly 70% authored. The stupeň glyph, named consequence branches, correct Slovak plurals and disciplined magenta are product-specific. But the suspension case wears the level-increase case's clothes: a complaints-driven case leads with Stav posudkov and a full-width "Dva nové posudky" requirement, while complaints get half a grid-two at 648px with a date cell measuring 86.9 x 83.5px (date wraps across three lines). Black bar reads "3. stupeň ... 3. stupeň" - a transition to itself.

DETECTOR CORRECTION: the bundled detector ran regex-only all session (htmlparser2, css-select, css-tree, domutils absent from the plugin cache). Assessment B installed them into a COPY (user cache untouched) and re-ran at full fidelity: 18 findings with config, 23 without. Every prior "detector clean" was the weak engine finding nothing. B verified 13 of 18 as false positives in-browser: 3x cramped-padding (static engine missed .criteria li:last-child border-bottom:0; real computed 0px none) and 10x marquee (transient states, covered by prefers-reduced-motion at app.css:3812). 5 substantive remain: 3x border-accent-on-rounded, 2x repeated-container-text. The side-tab ignore suppresses exactly 5 findings, one per page, all border-top:4px at app.css:133.

MEASURED CRAFT FLOOR: zero contrast failures across 277 text elements on five pages (lowest 4.60 at .neg-num and .label-req). Zero interactive elements under 44px at 390px. scrollWidth === clientWidth === 390. No duplicate ids. Every visible control has an accessible name. No heading skips, one h1 per page. Visible focus indicator on every tab stop.

## Overall Impression

The craft floor is high and measurable rather than asserted. What remains is not polish: one of the two case types was never designed. The increase case has a coherent argument; the suspension case borrows its skeleton, and the borrowed parts actively mislead.

## What's Working

1. .act-consequence - consequence copy at the control, in domain terms, before the click.
2. Mobile rules kept and measured: 23 interactive elements all >=44px, no horizontal scroll, 16px fields, every td labelled.
3. One Suspension Colour Rule survived: exactly two elements on the suspension page resolve to rgb(255,31,169) - the act top border and the button border. Never as type.

## Priority Issues

### [P1] Zrušiť návrh is a trap
Terminal, unconfirmed, adjacent to the destructive button on mobile, labelled with the word every mobile OS uses for "go back". The harden pass deliberately confirmed only the two actions changing accreditation state; rendered, that reasoning was wrong - the label makes it more dangerous than the button beside it.
Fix: data-confirm on reject and cancel reusing existing consequence sentences; rename to Ponechať akreditáciu / Uzavrieť bez opatrenia.
Command: /impeccable harden

### [P1] The suspension case is templated on the increase case
Cieľ kontroly renders target_level, equal to current level for suspensions. Stav posudkov and Dva nové posudky render unconditionally. Complaints panel half-width with broken date column.
Fix: branch summary on review_case.kind; drop or relabel Cieľ kontroly; promote complaints to full width above Stav posudkov.
Command: /impeccable shape

### [P1] The evidence never travels to the decision
At 390px .decision-panel starts at y=2897, suspend button at y=3158, panel restates nothing. The layout pass fixed vertical order, not availability at the moment of choosing.
Fix: evidence recap row inside .decision-panel reusing existing chips.
Command: /impeccable layout

### [P2] Closed cases still show live pending state
detail-decided renders gold Chýba chip, 0/2, and Chýba 2 on a case with status Návrh zrušený.
Fix: gate .requirement on status == "open", or restyle past-tense.
Command: /impeccable polish

### [P2] Nine tab stops before content, no skip link
No skip anywhere in HTML or CSS. Field focus is a 1px border where links/buttons get 2px + 2px offset - weakest indicator where text entry happens.
Fix: skip link to main; thicken field focus border.
Command: /impeccable harden

## Persona Red Flags

Alex: identical timestamps, no age, no sortable columns. Readiness chip 2/2 splnené is Federation Green in a column headed Posudky, where green means pozitívny posudok everywhere else. Classes are status-imported / status-replayed - import-log vocabulary borrowed for review progress.

Sam: no skip link, no landmark labels on any of six sections. At 390px thead goes display:none and tr/td become display:grid, stripping implicit table/row/cell roles - the primary evidence table becomes an unstructured text run with labels from ::before generated content. Good: .bricks aria-hidden with real text sibling, reject textarea required + aria-required, submit aria-busy.

Marek: 3616px of page. Screens 2-3 are the wrong case type's furniture. Decision panel with no evidence in view. The irreversible control (3.49:1 magenta edge) is quieter than the neutral one (21:1 black keyline).

## Minor Observations

- Not one tabular numeral on the entire review queue, against DESIGN.md's own rule. Only .pos-num, .neg-num, .cv on detail.
- .neg-num renders literal "-0"; Neutrálne unsigned "0"; Pozitívne "+0" - three conventions in one four-row list.
- app.css:1662 defines .decision-head .move .to in accent green - an arrow the template never emits.
- --surface-ink #0B0F0C used once, a fourth near-black outside the documented palette, a fill in a flat-by-keyline system - and the best-working element on the surface. Document it.
- list-decided shows "Kontroly · 2" (the open count) while displaying 1 prípad of decided cases.
- The two border-accent-on-rounded detector findings are the Edge Rule again - same false-positive class as side-tab.
- The 6 duplicated complaints are a seeding artifact, confirmed against the database (6 rows, 3 identical pairs, capture script ran twice). The unreadable date column, plain-text Stav, and missing scope/caption are real.
- Placeholder colour rgb(117,117,117) is the Chrome UA default, not authored; 4.61:1, would drift across engines.

## Questions to Consider

1. Which of the two case types did you actually design?
2. Is the Tabular Numeral Rule a rule or a note? There is not one on the queue.
3. Why does the action that ends a judge's accreditation have a softer edge than the one that clears them?
4. What is a live Chýba chip doing on a file closed three months ago?
5. Zrušiť návrh closes a case permanently, unconfirmed, under a thumb, labelled "cancel". Button or trap?
