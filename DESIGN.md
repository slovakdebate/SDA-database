---
name: Databáza SDA
description: The Slovak Debate Association's database of judges, debaters and results, designed as a record book. Plain headings, tables and links; the SDA green only where something is on, active or primary.
colors:
  federation-green: "#21D46E"
  deep-pitch-green: "#0F4B42"
  ink-black: "#000000"
  pure-white: "#FFFFFF"
  signal-red: "#E81525"
  alert-magenta: "#FF1FA9"
  caution-gold: "#F2A922"
  civic-blue: "#1480C2"
  chalk-ground: "#F4F6F3"
  surface: "#FFFFFF"
  surface-raised: "#FBFCFB"
  surface-muted: "#EEF4F0"
  text: "#101411"
  text-soft: "#3E4B43"
  muted: "#647068"
  faint: "#8A958C"
  line: "#D7DED9"
  line-strong: "#AEB9B2"
typography:
  display:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "32px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "0"
  headline:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "0"
  title:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "18px"
    fontWeight: 650
    lineHeight: 1.2
    letterSpacing: "0"
  body:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "16px"
    fontWeight: 450
    lineHeight: 1.5
    letterSpacing: "0"
  label:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "0"
  field-mobile:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "16px"
    fontWeight: 450
    lineHeight: 1.5
    letterSpacing: "0"
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, Liberation Mono, monospace"
    fontSize: "0.92em"
    fontWeight: 450
    lineHeight: 1.5
    letterSpacing: "0"
rounded:
  xs: "2px"
  sm: "4px"
  md: "8px"
  pill: "999px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "20px"
  "6": "24px"
  "8": "32px"
  "10": "40px"
  "12": "48px"
components:
  button-primary:
    backgroundColor: "{colors.federation-green}"
    textColor: "{colors.ink-black}"
    rounded: "{rounded.sm}"
    padding: "8px 16px"
    height: "38px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.sm}"
    padding: "8px 16px"
    height: "38px"
  button-danger:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.signal-red}"
    rounded: "{rounded.sm}"
    padding: "8px 16px"
    height: "38px"
  input:
    backgroundColor: "{colors.pure-white}"
    textColor: "{colors.text}"
    rounded: "{rounded.sm}"
    padding: "8px 12px"
    height: "38px"
  panel:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    padding: "0"
  status-chip:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "3px 8px 3px 13px"
    height: "24px"
  tag:
    backgroundColor: "{colors.surface-muted}"
    textColor: "{colors.muted}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "2px 8px"
  nav-link:
    backgroundColor: "transparent"
    textColor: "{colors.text-soft}"
    padding: "7px 8px"
  nav-link-active:
    backgroundColor: "transparent"
    textColor: "{colors.ink-black}"
    padding: "7px 8px"
  area-switch:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-black}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "36px"
  table-cell:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    padding: "12px 16px, 0 at the table's outer edges"
---

# Design System: Databáza SDA

## Overview

**North star: a record book, not an app.**

The site is the Slovak Debate Association's record of judges, debaters, tournaments and motions. It should read like a sports-reference site, a Wikipedia table or a printed tournament booklet: a title, then the data. Tables are the design. Sections are separated by a heading and space, not by boxes.

The SDA brand stays: Epilogue, Federation Green, the logo, dark mode. What changed in the December 2026 redesign is how much of it each screen uses. See `docs/redesign-strategy.md` for why.

**Anti-references.** The generic SaaS dashboard (stat tiles, to-do cards with a count box and a verb, feature grids with arrows, gradient or glass), and generated-UI habits: a sentence under every title, coaching sentences inside data, middle dots as glue, uppercase micro-labels, chips on every row.

**Key characteristics:**

- Content starts at the top: H1, then data. No lede.
- Tables at 14px, sentence-case column heads, 1px row rules, no outer border.
- At most one level of container; the default is none.
- Links in the text colour with a soft underline. Green means on, active or primary, never "this is a link".
- Tabular numerals wherever numbers are compared.
- Tables become labelled cards on phones, not horizontal scrollers.

## Copy

Copy is part of the design, and most of the redesign was deleting it.

- **No sentence under a page title.** Delete, don't rewrite.
- **No coaching or status sentences** ("Spĺňaš podmienky…", "Najbližší posudok vyprší…"). If the fact matters, show it as data in a table row.
- **No sentence explaining who can see something.** Visibility is shown once per page by the staff marker (see Components).
- **Empty states are one short phrase:** "Žiadne debaty.", "Zatiaľ nie sú importované žiadne spätné väzby."
- **No `·` middle dot.** Use a table column, a comma, a line break, or an en dash for ranges. Counts in tabs are a plain number: "Návrhy 4". Lists of facts are joined with commas (CSS `span + span::before { content: ", " }` where the parts are separate elements).
- Labels say what the thing is, not what to do: "Vyžaduje pozornosť" lists items; there is no "Otvoriť" / "Prejsť" button beside each.

## Colors

### Primary

- **Federation Green** (`#21D46E`): the only colour that means "on". Active accreditation, pozitívny posudok, the achieved stupeň bars, the active nav underline, the positive share of a ratio bar, field focus. It fills exactly one thing: the primary button.
- **Deep Pitch Green** (`#0F4B42`): brand colour only. It is no longer the link colour (`--accent-strong` still exists for a few status texts such as positive counts and met criteria).

### Links

`--link` is `--text-strong` (black in light mode, `#DEDEDE` in dark). Links in running content (`.page a:not([class])`) carry a 1px underline in Line Strong that turns to the text colour on hover. Links in tables (names, tournaments) are bold without an underline. Classed link controls (rail actions, panel actions, summaries) use `--link` too.

### Status spectrum

Each appears as a 5px stripe on a chip or a left border on a message, never as a background.

- **Signal Red** (`#E81525`): negatívny posudok, failed import, destructive action.
- **Caution Gold** (`#F2A922`): neutrálny posudok, replayed import, staff-only marker edge.
- **Civic Blue** (`#1480C2`): informational, open review case.
- **Alert Magenta** (`#FF1FA9`): suspended accreditation and nothing else. Border only, never text (3.49:1).

The rest of the brand palette (Pink, Yellow, Cyan, Sky, Pea) stays in `:root` and is not used in the UI. Do not reach for one to mark a new state.

### Neutral

- **Ground** (`#F4F6F3`), **Surface** (`#FFFFFF`), **Surface Raised** (`#FBFCFB`), **Surface Muted** (`#EEF4F0`).
- **Text** (`#101411`), **Text Soft** (`#3E4B43`), **Muted** (`#647068`), **Faint** (`#8A958C`).
- **Line** (`#D7DED9`) rules rows; **Line Strong** (`#AEB9B2`) bounds inputs and underlines links.

### Dark appearance

The theme toggle lives in the account menu (or the header for signed-out visitors). Before a manual choice the appearance follows the system; `theme.js` applies a saved choice before styles load.

Dark mode uses neutral charcoal: page `#181818`, panels `#202020`, raised `#262626`, muted and hover `#2C2C2C`. Headings and links `#DEDEDE`, body `#C6C6C6`, secondary `#ACACAC`, help text `#989898`. Dividers `#3B3B3B`, field borders `#707070`, button keylines `#777777`. The `Epilogue Dark` family maps to the variable font: headings 740, emphasis 650, labels 580, body 450. The white-lettered logo is used as supplied. QR codes keep a white backing.

## Typography

**One family: Epilogue** (Helvetica, Arial fallback). Monospace (`ui-monospace` stack at 0.92em) only for machine strings: UUIDs, external IDs, idempotency keys (`.mono`).

| Role | Size | Weight | Notes |
|---|---|---|---|
| H1 | 32px | 700 | One per page, line-height 1.2 |
| H2 | 22px | 700 | Section heading |
| H3 | 18px | 650 | Sub-section |
| Body | 16px | 450 | Line-height 1.5 |
| Table, label, column head | 14px | 450–500 | Sentence case, column heads muted |
| Small | 12px | | Chips, staff notes |

- **No uppercase** anywhere in the UI, and no `letter-spacing`.
- **No big-number stats.** A count is the same size as the text around it, in a table or a facts line.
- **Tabular numerals** (`font-variant-numeric: tabular-nums`) on any number compared with another; numbers right-aligned in tables (`td.num`).

## Layout

- One centred column, `min(1320px, calc(100vw - 48px))`, content left-aligned.
- A section is a heading, its content, and 40px (`--space-10`) before the next. `.panel` has no border, background, shadow or padding; it only sets `overflow-x: auto` and the gap between panels.
- Real boxes only for real objects: forms on their own (`.auth-panel`), the dropdown menu, dialogs. The judge page's Akcie column is the one side rail.
- Tables are full width with 1px row rules and no outer border. The first and last cells have no outer padding, so the table lines up with the heading above it.
- Filter bars are a plain auto-fit row of fields (`minmax(170px, 1fr)`) with no frame.
- Breakpoints: **980px** relaxes multi-column grids, **820px** is phone (hamburger, tables become cards, 44px targets), **640px** the narrowest tightening.

### Header

One row, sticky, solid surface, 1px bottom line, 60px tall: logo, area nav, then on the right the area switch and the account menu.

- **Nav links:** 15px, weight 500, no box. Active: weight 650 with a 2px Federation Green underline drawn inside the link (`aria-current="page"`).
- **Area switch (staff only):** a neutral outlined button with a Lucide icon. In Výsledky it reads "Správa" (layout-dashboard icon); in Správa it reads "Výsledky" (trophy icon). It is always visible, including on phones, so admins can always find the other half of the site. No colour fill and no area tag next to the logo.
- **Account menu:** a `<details>` dropdown holding Môj profil, language (SK/EN), theme, and Odhlásiť. The trigger shows a person icon and the email (just the icon on phones). It closes on outside click and Escape (`app.js`). Signed-out visitors see language, theme and "Prihlásiť sa" in the header instead.

### Named rules

**No horizontal scroll.** Below 820px a data table becomes cards: `thead` hidden, each `tr` a card on Surface Raised, each `td` a label/value row with the label from `content: attr(data-label)`. **Every `<td>` in a data table needs a `data-label`.** Exceptions that stay tables on phones: `.breaks-table` (secondary columns hide via `.col-secondary`, details move into `.breaks-sub`), `.person-summary` and `.worklist`. A row whose only cell is a `colspan` message stays a plain sentence, not a card.

**44px touch targets** below 820px. **16px fields** below 820px, so iOS Safari doesn't zoom on focus.

## Elevation & shapes

Flat. The only real shadow is the dropdown menu's (`0 14px 34px rgba(0,0,0,0.12)`), removed on phones where menus render inline. Field focus adds a 3px 14% green ring.

Corners: 2px for the stupeň bars, 4px for controls (buttons, inputs, chips, area switch), 8px for the few containers (menus, auth panel, mobile row cards). `999px` only for the ratio bar and the spinner.

## Icons

**Lucide** (lucide.dev, ISC licence), inlined through `registry/includes/icon.html`:

```django
{% include "registry/includes/icon.html" with name="search" %}
```

Add a new icon by adding its paths as another `{% elif name == "…" %}` branch, copied from Lucide. Icons are 18px, stroke `currentColor` at 1.75, round caps, always `aria-hidden` next to a visible text label. Use them sparingly, where they help find a control: the area switch, the account menu and its items, the theme toggle, the search button. Not in the main nav, table rows or headings. No other icon set.

## Components

### Buttons

- 38px minimum height, 8px × 16px padding, 4px corners, 1px keyline (`--keyline`: black, `#777` in dark).
- **Primary:** Federation Green fill, black label. The one green fill.
- **Secondary:** surface background, text colour.
- **Danger:** surface background, red border and label. **Suspend:** magenta border, ink label.
- Hover holds still; active nudges 1px down; focus is a 2px outline at 2px offset; disabled is 58% opacity; submitting hides the label behind a 16px spinner without changing size.

### Person header (person page, judge page, season page)

No banner. Breadcrumb, H1 name, then plain lines:

- `p.person-facts`: facts joined by commas ("Rozhodca od 2025/2026, debatér od 2023/2024"), and "Akreditácia: 1. stupeň, aktívna" for staff.
- `p.person-links`: related links (Môj profil, Profil v Správe, Stránka osoby v Ľuďoch).

Below the header: `table.person-summary` (a few label/value rows) and the career as `table.breaks-table.person-timeline`, one `<tbody>` per season whose first row is a `th[scope=rowgroup]` season heading with its totals.

### Prehľad worklist

`table.worklist`: one row per queue, the name as a link and the count right-aligned. Rows with work (`.is-due`) are bold in the text colour; zeros stay muted. No descriptions, no count boxes, no verb buttons.

### Staff markers

Something staff can see but the public can't is marked once per page, not on every row:

- `.hidden-marker`: a quiet bar under the page header (Surface Muted, 3px gold left edge), e.g. "Táto stránka nie je verejná."
- `.hidden-chip`: plain faint small text where a single row or link differs from the rest of the page (e.g. "skryté verejne" next to a Domov section link).

### Chips

24px tall, surface background, 1px line, 4px corners, 12px label, with a 5px `::before` stripe coloured by `--indicator-color`: green for imported, pozitívny, met; gold for replayed, neutrálny, pending; red for failed, negatívny; blue for informational, open review; magenta for suspended. The chip background never changes. Requirement states ("Splnené" / "Chýba") use the same chip.

### Inputs

White fill, 1px Line Strong, 4px corners, 38px tall, labels above fields. Focus: border to the keyline colour plus the 3px green ring.

### Stupeň glyph

`.bricks`: three ascending bars (7/11/15px tall, 8px wide, 2px corners, 2px gaps) in a 22px box. Achieved bars Federation Green, the rest Line Strong. Suspended: achieved bars turn Alert Magenta. `.lg` scales it up for detail pages. Always paired with `.level-name`.

### Môj profil

Calmer than the rest: borderless panels with 14px corners, no lines between rows, 700px wide at most. Met conditions go grey so the missing one stands out. The stupeň bars stay grey here. Compass shows the same HTML with its own copy of the CSS.

### Ratio bar

A 7px pill track on Surface Muted with a green positive and red negative segment, next to its tabular value.

### Messages

Surface background, 1px line, 4px corners, a 5px left border carrying the meaning: green by default, red for errors, gold for warnings.

## Do's and Don'ts

### Do

- Start every page with the H1 and go straight to the data.
- Put data in tables with sentence-case heads, right-aligned tabular numbers and a `data-label` on every `<td>`.
- Separate sections with a heading and space.
- Show a fact as a table row or a comma-joined facts line.
- Mark staff-only content once per page with `.hidden-marker`.
- Keep the area switch visible for staff in both halves of the site.
- Use `--link` for links and Federation Green only for on, active and primary.

### Don't

- Don't write a sentence under a page title, or explain visibility or eligibility in prose.
- Don't use `·`, uppercase labels, `letter-spacing`, or big-number stat tiles.
- Don't wrap a table or section in a bordered, shadowed or rounded box. No boxes inside boxes.
- Don't build to-do cards, feature grids with arrows, or green banners behind names.
- Don't colour links green, or fill anything green except the primary button.
- Don't use Alert Magenta for anything but suspension, or the reserve brand colours as states.
- Don't let a table scroll sideways on a phone.
- Don't add a second typeface, a second icon set, or a second shadow.
- Don't use pure black for body text in light mode; text is `#101411`.
