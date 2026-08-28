---
target: accreditation/reviews
total_score: 18
max_score: 40
na_heuristics: 
p0_count: 0
p1_count: 3
timestamp: 2026-08-28T08-29-18Z
slug: templates-registry-accreditation-review-list-html
---
Method: dual-agent (A: design review, isolated · B: detector + markup evidence, isolated).
Sequencing note: A's first run failed on a session limit and was relaunched, so B's evidence reached the synthesis context before A completed. A never saw B's output.

## Design Health Score

| # | Heuristic | Score | Key Issue |
|---|-----------|-------|-----------|
| 1 | Visibility of System Status | 2 | Decided cases vanish; success banner never names the judge |
| 2 | Match System / Real World | 3 | Domain language exact, but colour contradicts product semantics |
| 3 | User Control and Freedom | 1 | Four irreversible actions, zero confirmation, no undo, no reopen |
| 4 | Consistency and Standards | 2 | .primary-button inert on danger-action; deleting one row IS confirmed |
| 5 | Error Prevention | 1 | Mandatory comment is required=False in form, raises server-side |
| 6 | Recognition Rather Than Recall | 3 | Good single-page context; opened_by loaded twice, never rendered |
| 7 | Flexibility and Efficiency | 1 | Cannot filter or sort by the one column that says "actionable" |
| 8 | Aesthetic and Minimalist Design | 2 | Kind, target level, level badge each restated 2-3x in top 40 lines |
| 9 | Error Recovery | 1 | Redirect on failure: scroll resets, typed comment discarded |
| 10 | Help and Documentation | 2 | Nothing says approving closes the cycle and archives every posudok |
| **Total** | | **18/40** | **Poor - major UX work needed on the decision moment** |

Heuristics 3, 5, 9 and much of 1 share one root cause: the decision moment has no ceremony, no client-side parity with server rules, and no record afterward.

## Design Specificity Verdict

LLM assessment: vocabulary is product-specific (Zamietnuté zvýšenie, Posúdenie pozastavenia, and the policy sentence at detail:68). Composition is not: four decision forms are identical textarea+button stacks differing only in border colour and label, so Pozastaviť akreditáciu is drawn with the same grammar as Zrušiť návrh. The black .decision-head bar is an orphan: --surface-ink is referenced exactly once in 3713 lines and appears nowhere in DESIGN.md.

Deterministic scan: 0 findings, and near-meaningless. The bundled detector has no node_modules in this install (htmlparser2, css-select, css-tree, domutils unresolvable), so it ran regex-only and never evaluated custom properties, selector matching, or computed contrast - the exact axis this custom-property-driven stylesheet lives on. A --no-config run was byte-identical, so the side-tab suppression is inert against markup. Three suppressed-pattern declarations do render on this surface: app.css:2193, 2247, 2299.

Headline: the deterministic layer found nothing on a surface scoring 18/40. Future clean scans are not reassurance.

Visual overlays: none, no screenshot produced. No dev server running; /accreditation/reviews/ gated by permission_required("registry.decide_accreditationproposal") at views.py:2072; all 42 sessions expired 2026-06-03. Every route to a rendered page needs a login, which writes a session row - forbidden under the read-only constraint. The 820px card transformation was verified statically only.

## Overall Impression

The surface knows what it is about and almost nothing about what it is for. Domain modelling is excellent, copy understands governance, the template never offers a button the service layer would reject. Then it fires the most consequential action in the product on an unconfirmed click.

Biggest opportunity: this page thinks it is a task queue; the database thinks it is a record. decided_by, decided_at, decision_note are written and displayed on no screen; the list hard-filters to open cases so a decided case leaves the interface forever.

## What's Working

1. The requirement block states a rule and refuses to enforce it as a gate (detail:56-72). Nothing disables the approve button when has_required_assessments is false - correct about who holds authority over a governing body.
2. The kind-gate keeps the template honest (detail:77, detail:94), mirroring the service guards one-for-one.
3. Markup fundamentals are clean: exactly one h1 per page, no heading skips across twelve headings, zero inline style attributes, every POST form has csrf_token, the only img has alt. Every td carries data-label except two empty-state rows, which app.css:3280-3286 explicitly handles. The 820px card transformation is not broken.

## Priority Issues

### [P1] Two irreversible acts fire on an unconfirmed click, while deleting one row is protected
What: Potvrdiť zvýšenie (detail:83) runs increase_accreditation, closing the AccreditationCycle and archiving every posudok. Pozastaviť akreditáciu (detail:100) suspends an accreditation. Neither reversible from the UI. feedback_form.html:158 guards deleting a single posudok with confirm().
Why: The inconsistency is sharper than the omission - the product taught users that a confirm dialog means "serious", then withholds it at the two most serious moments. A decision with no restatement of consequence cannot be defended as informed (PRODUCT.md principle 1).
Fix: onsubmit confirm naming the consequence; better, render the consequence as static text inside the form, readable before the click.
Command: /impeccable harden

### [P1] The mandatory comment is enforced only after a round trip, and eats the user's typing
What: decision_note is required=False (forms.py:308-311); services.py:2346 raises ValueError("Zamietnutie musí mať komentár."); views.py:2222-2223 catches into messages.error and redirects, discarding POST data and resetting scroll. Textarea at detail:90 has no required, no aria-required, only a placeholder. None of the four textareas has a label. decision_form (which carries label="Komentár") is built at views.py:2068 and used by neither template.
Why: Two name="decision_note" fields with identical absent accessible names on one page. Screen-reader users tab into a box whose consequence is unknowable; sighted users lose three sentences of typing.
Fix: label for on all four textareas (detail:82, 90, 99, 107); required/aria-required on the reject note; use decision_form or delete it from views.py:2068.
Command: /impeccable harden

### [P1] The decision record is write-only - the audit trail exists in the database and on no screen
What: views.py:2076 hard-filters status=STATUS_OPEN with no status parameter. opened_by is select_related'd at views.py:2075 and 2120 and rendered nowhere; detail:41 shows when, never who. decided_by, decided_at, decision_note displayed nowhere in this flow.
Why: PRODUCT.md - "Every accreditation outcome should be traceable to the posudky, authorizations, cycle, and decider behind it. Surfaces that hide that chain fail the committee." You have a review queue, not a review record.
Fix: add Otvoril to the dl at detail:37-43; add a status filter alongside kind; render the decision block in the {% else %} that detail:75 lacks.
Command: /impeccable shape

### [P2] The design system's colour semantics are inverted on this page
What: .req-status.unmet renders Chýba in Alert Magenta (app.css:1712), reserved for suspended accreditation only. .criteria li.unmet .cv uses it again. The actual suspension button is red. detail:30 gives Otvorené a green stripe, where green signals "on". Both .req-status variants are fills where the system says colour marks an edge; .req-status uses radius-pill, reserved for two things.
Why: On the one screen where suspensions happen, magenta appears three times for unrelated reasons. Users trained by the rest of the product read this page's colour backwards.
Fix: replace the bespoke pill with the existing chip primitive (status status-imported / status status-replayed at detail:60,62); move Otvorené to status-info.
Command: /impeccable polish

### [P2] The evidence sits below the decision
What: .decision-actions closes at detail:113; "Nové posudky od otvorenia kontroly" begins at detail:116. On mobile both full-width forms with open textareas stack ahead of every posudok.
Why: Reading order is argument order. For a committee whose output must be defensible, evidence must precede the act.
Fix: move the grid-two section (detail:116-161) above the {% if review_case.status == "open" %} block at detail:75. app.css:1798-1805 already styles .decision-actions as a standalone grid.
Command: /impeccable layout

## Persona Red Flags

Alex (power user, processing a queue): list cannot be triaged - views.py:2077-2088 supports q and kind only; Posudky is neither sortable nor filterable though .sort-link exists elsewhere. Default ordering newest-first (models.py:343) is backwards for a governance queue. Every decision redirects with a bare redirect("accreditation_review_list") - no querystring - so filters are lost after every case. Four decisions produce four identical banners naming no judge while four rows vanish.

Sam (screen reader + keyboard): four unlabelled textareas, two sharing name="decision_note" with identical accessible names. Required field announces nothing. On failure focus resets to document start; the messages div (base.html:56) has no role="alert" and no aria-live. Bright spot: .status chips keep text at full contrast and carry colour only in the 5px stripe.

Marek (committee member, phone, between rounds at a tournament - PRODUCT.md's stated scene): Otvoriť is a 13px .record-action with min-height 0 and padding 0, ~16px tap target, failing the 44px Touch Rule, in a card containing a second competing link to a different destination. He scrolls through black header, 5-row dl, 4-row dl, requirement block before the forms, then past them for evidence and back. One-handed, next to Zrušiť návrh, he taps Pozastaviť akreditáciu and a person is suspended with no dialog. P1, P3 and P5 compound on the exact scenario PRODUCT.md calls first-class.

## Minor Observations

- Slovak plurals unhandled: "1 prípadov" (list:52, detail:120, detail:142). Needs 1 prípad / 2-4 prípady / 5+ prípadov.
- .primary-button on detail:100 is inert - .danger-action (app.css:316) overrides at equal specificity and later source order.
- title is "Kontroly akreditácií" but h1 is "Akreditácie"; only .active says which sub-view you are in.
- Complaints silently windowed to 365 days and capped at 100 (views.py:2058-2059); "Relevantné sťažnosti" never defines relevantné.
- opening_note - the reason the case exists - is the last dl row at 13px, quietest element on a page about justification.
- .decision sets overflow: hidden where DESIGN.md specifies overflow-x: auto on panels.
- app.js:304-317 gives every form aria-busy double-submit protection for free.

## Questions to Consider

1. What is a review case for once decided? Database says record, interface says task, PRODUCT.md says record twice.
2. Why does deleting one posudok deserve a confirmation and closing an accreditation cycle does not?
3. The four actions are one comment field and four URLs. What if they were one form with a decision radio?
4. What would this page look like printed and handed to someone appealing the decision?
5. If magenta is spent on Chýba and withheld from suspension, either the One Suspension Colour Rule is wrong or this page is.
