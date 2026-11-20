---
name: Databáza SDA
description: The Slovak Debate Association's database of judges, debaters and results — a federation ledger drawn in keylines for the data, with the SDA brand register (colour fields, 1:1 Epilogue Bold, building-brick shapes) for public showcase moments.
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
    fontWeight: 820
    lineHeight: 1.08
    letterSpacing: "0"
  headline:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "24px"
    fontWeight: 820
    lineHeight: 1.08
    letterSpacing: "0"
  title:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "18px"
    fontWeight: 820
    lineHeight: 1.08
    letterSpacing: "0"
  body:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "15px"
    fontWeight: 450
    lineHeight: 1.5
    letterSpacing: "0"
  label:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "12px"
    fontWeight: 820
    lineHeight: 1.2
    letterSpacing: "0"
  micro:
    fontFamily: "Epilogue, Helvetica, Arial, sans-serif"
    fontSize: "10px"
    fontWeight: 820
    lineHeight: 1.1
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
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
    padding: "24px"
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
    rounded: "{rounded.sm}"
    padding: "7px 12px"
    height: "36px"
  nav-link-active:
    backgroundColor: "{colors.surface-muted}"
    textColor: "{colors.ink-black}"
    rounded: "{rounded.sm}"
    padding: "7px 12px"
    height: "36px"
  table-cell:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    padding: "12px 16px"
---

# Design System: Databáza SDA

## Overview

**Creative North Star: "The Officiating Ledger" with a brand register**

The system has **two registers** that share one palette, one typeface, and one logo:

- **The ledger register** (everything below unless a rule says otherwise): data tables, tabs, forms, and the whole internal Správa. Restrained, keylined, colour as an edge.
- **The brand register** (see *Brand Register* below): the public showcase moments of the SDA site, such as a tournament or league header, the TOP 3 podium, the season board on Domov, a person header, and empty states. It follows the SDA visual identity manual (Milk Studio, 2021): full colour fields, Epilogue Bold set 1:1, and the five building-brick shapes.

A page may hold both, but **never mixed in one block**: a brand block sits above or beside ledger content and hands over to it.

**The Officiating Ledger**

This is a federation's record book, not an admin panel. The structure is ledger structure — ruled rows, uppercase micro-labels above every value, tabular numerals that align down a column, and a hard rule under each row so the eye can travel sideways without losing its place. Everything a committee needs to defend a decision is on the page as a legible record, and the layout's job is to keep that record scannable at density rather than to make it pretty.

But it is not clerical. The mood is sporting and confident: Epilogue at weight 820 for every heading, a saturated Federation Green that reads as energy rather than as a UI accent, and controls drawn with a hard pure-black keyline that press down a real pixel when you click them. The tension between ledger discipline and federation energy is the identity. A screen that reads as a tax form has lost half of it; a screen that reads as a marketing page has lost the other half.

The surface world is flat and drawn, not lifted. Depth comes from 1px keylines and a three-step tonal ground (chalk page → white surface → muted fill), and the palette is deliberately restrained far below what the brand holds in reserve. Colour is applied as an edge — a 5px stripe, an inset rule, a left border — almost never as a fill. **Confirmed anti-reference: the generic SaaS dashboard.** No gradient hero cards, no glassmorphism, no floating soft-shadow tiles, no purple-blue accents, no big rounded corners.

**Key Characteristics:**

- Ledger-dense tables at 13px with uppercase 12px column heads
- Colour as an edge, not a fill
- Hard 1px pure-black keylines on every control
- Flat surfaces; exactly one real shadow in the whole system
- Tabular numerals wherever numbers are compared
- Heavy display weights (820) against a light body weight (450)
- Tables that become labelled cards on phones, not horizontal scrollers

## Colors

A restrained working palette on a warm-cool paper ground, where the green carries state and the neutrals carry everything else.

### Dark appearance

The header sun/moon icon toggles between light and dark mode. Before a manual choice, the appearance follows the system. `theme.js` applies the saved browser preference before styles load. Light mode retains the palette and typography documented below.

Dark mode uses neutral charcoal for the page (`#181818`), panels (`#202020`), raised surfaces (`#262626`), and muted/hover fills (`#2C2C2C`). Headings and active controls use `#DEDEDE`, body text and data `#C6C6C6`, secondary text `#ACACAC`, and help text/placeholders `#989898`. Accreditation decision headers follow the same hierarchy rather than using pure white. Dividers use `#3B3B3B`, field borders `#707070`, and button keylines `#777777`. Field borders sit on panel surfaces; button keylines also remain distinguishable on hover fills.

The dark-only `Epilogue Dark` family points to the existing variable font, independently of the static Bold face used in light mode. Headings use weight 740, navigation and emphasis 650, field labels and ordinary numeric values 580, and form values/body text 450. Ranking totals use 650. Font sizes and layout remain unchanged. Inactive tabs use secondary text; active tabs retain brighter text and a green underline. Placeholder color and opacity are explicit, and help text uses the muted token.

SDA green remains on primary actions and status accents, and identifies field focus and keyboard focus. Primary actions keep black text on green. The weakest neutral text contrast is 4.84:1 (`#989898` on `#2C2C2C`); field borders reach 3.29:1 on panels, button keylines 3.12:1 on hover fills, and green focus 7.12:1 on hover fills. Decorative dividers are intentionally quieter than interactive boundaries.

Dark mode uses the supplied white-lettered SDA logo directly, preserving the original green tag and pink artwork without filters or color adjustments. Its SVG viewport trims only the transparent export margins; the PNG is unchanged. The shared logo include selects the appropriate asset for each theme. QR codes always retain a white backing for scanning.

### Primary

- **Federation Green** (`#21D46E`): The association's own green, and the only colour permitted to signal "on." It marks an active accreditation, a pozitívny posudok, the achieved bars in the stupeň glyph, the current nav item, and the positive share of a ratio bar. It fills exactly one thing — the primary button — and edges everything else.
- **Deep Pitch Green** (`#0F4B42`): The reading-weight companion. Every inline link and every panel action is set in this, so text-level interactivity stays legible against body copy where the bright green would vibrate. Darkens to pure black on hover.

### Secondary

- **Ink Black** (`#000000`): Not a text colour — a drawing colour. It is the keyline around every button, the focus outline, the hover state of every link, and the hamburger's three rules. Body text is never pure black.
- **Pure White** (`#FFFFFF`): Reserved for panels and input fields, so a field reads as a hole punched in the surface rather than a tinted box.

### Tertiary

The status spectrum. Each appears only as a 5px indicator stripe on a chip, or as a left border on a message — never as a background.

- **Signal Red** (`#E81525`): Negatívny assessment, failed import, destructive action.
- **Caution Gold** (`#F2A922`): Neutrálny assessment, replayed import — the "counts as seen, not as evidence" register.
- **Civic Blue** (`#1480C2`): Informational status with no judgement attached.
- **Alert Magenta** (`#FF1FA9`): Reserved for the one state that must never be mistaken for anything else — a suspended (`Pozastavená`) accreditation, including the suspended variant of the stupeň glyph.

### Neutral

- **Chalk Ground** (`#F4F6F3`): The page. A green-leaning off-white that keeps white panels reading as objects on paper.
- **Surface** (`#FFFFFF`) / **Surface Raised** (`#FBFCFB`) / **Surface Muted** (`#EEF4F0`): The three-step tonal ladder that replaces elevation. Raised is the row-hover and card-on-mobile tone; muted is the fill for tags, hovered nav, and inset intros.
- **Text** (`#101411`): Body and table values. Near-black with a green cast, never `#000`.
- **Text Soft** (`#3E4B43`): Field labels, nav at rest, page-header lead paragraphs.
- **Muted** (`#647068`): Column heads, secondary counts, mobile data-labels.
- **Faint** (`#8A958C`): The quietest tier, for text that must exist but must not compete.
- **Line** (`#D7DED9`) / **Line Strong** (`#AEB9B2`): The system's real structure. Line rules rows and bounds panels; Line Strong bounds inputs so a field is visibly heavier than a divider.

### Named Rules

**The Edge Rule (ledger register).** Colour marks an edge; it does not fill a shape. Statuses carry a 5px stripe (`::before`, not a background). Messages and form intros carry a 5px left border. The active nav item carries an inset rule (`inset 0 -2px 0`, `inset 4px 0 0` on mobile). Attention panels carry a 3px top border. Inside the ledger register, the only permitted colour fills are the primary button and the achieved bars of the stupeň glyph. Brand-register blocks are the one exception, with their own rules below.

**The Reserve Palette Rule (ledger register).** The full SDA brand palette is declared in `:root` and is binding identity. In the ledger register, Pink (`#FFAFD3`), Yellow (`#FFD900`), Cyan (`#00E0FF`), Sky (`#00C1F2`) and Pea (`#8CC53F`) stay in reserve and never encode a *state*. Do not reach for one to differentiate a new state; extend the existing status spectrum instead. The brand register uses them for shapes and for league (sub-brand) identity, never as status.

**The One Suspension Colour Rule.** Alert Magenta means suspended accreditation and nothing else. Never use it for a generic warning, a highlight, or an unrelated urgent state — its whole value is that it is unambiguous on a judge's record. It appears on the suspended stupeň glyph, the suspended status chip, and the edge of the control that suspends. Never as label text: at `3.49:1` it clears the 3:1 bar for a border and fails the 4.5:1 bar for type.

## Typography

**Display Font:** Epilogue (with Helvetica, Arial, sans-serif)
**Body Font:** Epilogue (with Helvetica, Arial, sans-serif)
**Machine Font:** ui-monospace / SFMono-Regular / Menlo / Consolas / Liberation Mono, at `0.92em` — the system font stack, never a webfont.

Numeric *alignment* is achieved with `font-variant-numeric: tabular-nums` on Epilogue, not by switching families.

**Character:** One self-hosted variable family doing all the work, pushed hard at both ends of its axis. Headings sit at 820 with line-height 1.08 — tight, heavy, sporting. Body sits at 450 with line-height 1.5 — light, open, readable through a long committee session. The gap between those two weights is the entire hierarchy; there is no decorative second typeface to fall back on.

### Hierarchy

- **Display** (820, 32px, 1.08): Page titles (`h1`). One per screen.
- **Headline** (820, 24px, 1.08): Panel titles (`h2`).
- **Title** (820, 18px, 1.08): Sub-panel headings (`h3`), and the lead paragraph size in a page header.
- **Body** (450, 15px, 1.5): Default page text. (The manual's body weight is Epilogue Regular 400. The ledger keeps 450 for screen legibility at 13–15px; brand-register body text uses 400.) Page-header lead paragraphs are capped at 760px.
- **Label** (820, 12px, uppercase, no tracking): Table column heads and the mobile `data-label` prefixes. Also the size for chips, tags, and subnotes (at weight 730, sentence case).
- **Table body** (450, 13px, 1.5): Deliberately one step below body size. Density is the point.
- **Micro** (820, 10-11px, uppercase, 1.1): Exists only below 820px, for mobile `data-label` prefixes, stat captions, and compact checkbox rows. Do not use it on desktop — if a desktop label needs to be smaller than 12px, the layout is wrong.
- **Mono** (450, 0.92em): Machine identifiers only — UUID `public_id`, `external_id`, Tabbycat idempotency keys. Applied with `.mono`. It marks a value as a system string the user should copy, never retype.

### Named Rules

**The Untracked Caps Rule.** Uppercase labels take `letter-spacing: 0`. The conventional move is to add tracking to caps; this system explicitly does not. Headings set it to `0` too. Do not introduce letter-spacing anywhere.

**The Tabular Numeral Rule.** Any number a user will compare against another number gets `font-variant-numeric: tabular-nums` — ratios, signed posudok counts, activity totals. A count that sits in a column and does not align is a defect.

**The Machine String Rule.** Monospace is reserved for strings a machine generated and a human only ever copies — UUIDs, external IDs, idempotency keys. It is never used for emphasis, code-styling of ordinary content, or numbers. If a human wrote it or a human compares it, it is Epilogue.

## Layout

A single centred column: `min(1320px, calc(100vw - 48px))`, with 40px of air above and 64px below. Content is organised into panels; panels are grouped by a small set of grids — an even two-column (`grid-two`), a weighted dashboard split (`0.95fr / 1.05fr`), and an auto-fit management grid (`minmax(280px, 1fr)`). Filter bars and form grids auto-fit at `minmax(170px, 1fr)` and `minmax(210px, 1fr)` respectively, so they reflow without breakpoints.

Rhythm runs on a 4px base: 4, 8, 12, 16, 20, 24, 32, 40, 48. Panel padding is 24px; table cells are 12px × 16px; the gap between panels is 24px.

Three breakpoints, each with a job: **980px** relaxes the multi-column grids, **820px** is the real transition to phone (nav collapses behind a hamburger, tables become cards, touch targets grow to 44px), and **640px** handles the narrowest tightening. The header is sticky at `z-index: 30` with a 4px Federation Green top border and a 14px backdrop blur over 96%-opaque white.

### Named Rules

**The No Horizontal Scroll Rule.** Below 820px, tables stop being tables. `thead` is hidden, each `tr` becomes a bordered card on Surface Raised, and each `td` becomes a two-column row whose label comes from `content: attr(data-label)`. **Every `<td>` in a data table must carry a `data-label` attribute matching its column head** — a cell without one silently loses its label on mobile. Never solve narrow screens by letting a table scroll sideways.

**The 44px Touch Rule.** Below 820px every interactive target — nav links, logout, buttons — goes to a minimum height of 44px and full width. Judges use this at tournaments on phones.

**The 16px Field Rule.** Below 820px, `input`, `select`, and `textarea` go to `font-size: 16px` and `min-height: 44px`. The 16px is not a type decision — it is the threshold below which iOS Safari zooms the viewport on focus. Never let a mobile field drop under it.

## Elevation & Depth

**Flat by keyline.** This system has no elevation ladder. Depth is drawn, not lit: a 1px `Line` border defines every panel, row, and card, and a three-step tonal ground (Chalk Ground → Surface → Surface Raised / Surface Muted) does the work that shadows do elsewhere. Row hover changes tone, not height.

### Shadow Vocabulary

- **Menu** (`box-shadow: 0 14px 34px rgba(0, 0, 0, 0.12)`): The only real shadow in the system. Reserved exclusively for dropdown menus that genuinely float above the page. On mobile, where menus render inline, it is removed.
- **Panel** (`box-shadow: 0 1px 0 rgba(0, 0, 0, 0.03)`): A hairline seat, not a lift. It is nearly imperceptible by design and should stay that way.
- **Focus ring** (`box-shadow: 0 0 0 3px rgba(33, 212, 110, 0.14)` with a black border): Fields only. Buttons and links use a 2px black outline at 2px offset instead.

### Named Rules

**The One Shadow Rule.** If a new component wants a shadow, it is either a floating menu — in which case it uses the Menu shadow verbatim — or it does not get one. Adding a third shadow value breaks the flat world.

## Shapes

Corners are small and consistent: **2px** for the stupeň glyph's bars alone, **4px** for everything interactive or inline (buttons, inputs, chips, tags, nav links, messages, inset intros) and **8px** for containers (panels, filter bars, menus, mobile row-cards). `999px` exists for exactly two things — the ratio bar and the button's loading spinner. There is no large-radius tier; nothing in this system is soft.

The recurring silhouette is **the ruled rectangle**: a right-angled box bounded by a 1px line, optionally stripped down one edge in a state colour. It appears at every scale — a 24px status chip, a 38px input, a 24px-padded panel, a full-width mobile card. Borders are always 1px except where they carry meaning: 5px for a state stripe, 4px for the header's brand rule, 3px for an attention panel's top edge.

## Brand Register

Source of truth: the SDA visual identity manual (`sda-brand-manual`, Milk Studio, 2021). Where this section and the manual disagree, the manual wins.

### Where it is used

Public showcase blocks only: the header band of a tournament, league, season or person page; the TOP 3 podium; the season board on Domov; and empty states ("no results yet"). Never in Správa, in tables, in forms, or on anything a committee member works in.

### Colour fields

- A brand block is a **full colour field**. The default is **Zelená SDA** (`#21D46E`) with white or black type, whichever passes 4.5:1. Black type on green is the safe default for text smaller than 24px.
- **League = sub-brand colour.** The manual gives each SDA activity its own colour, used primarily as a background:
  - Stredoškolská debatná liga (SDL): **Modrá obloha `#00C1F2`**
  - Základoškolská debatná liga: **Zlatožltá `#F2A922`** (applied to JDL; to be confirmed with SDA)
  - Absolventský debatný klub: **Hráškovozelená `#8CC53F`**
  - Verejné debaty: **Červená SDA `#E81525`**

  A tournament or league page takes its league's colour for the header field. Without a known league, use Zelená SDA.
- In the colour field, the logo uses the white-lettered variant. The manual prefers the logo in the top-right or bottom-right corner, so in brand blocks it may sit bottom-right. The site header keeps it top-left for navigation.

### Type in the brand register

- Headlines are Epilogue **Bold**, with **line-height equal to font size (1:1)**, so that stacked lines "build" on each other.
- Headlines are left-aligned and **anchored to the bottom edge** of the field ("gravitácia"): never centred, never hugging the top edge.
- Results are set like the manual's TOP 3 post: a huge rank numeral, the team name at the same weight, the points small and right-aligned on a hairline rule.

### The five shapes ("stavba argumentov")

The sprite is `registry/static/registry/img/sda-shapes.svg`, extracted from `tvary-SDA.ai`. It has symbols `sda-shape-pill`, `-star`, `-triangle`, `-circle` and `-square`, with fill from `currentColor`. The outline variant is `fill: none; stroke: currentColor`.

- Shapes appear **with type, never alone floating**. They sit on the text baseline, as tall as the cap height (about `0.7em`); the circle and the star overhang the baseline slightly for optical alignment. Leave a word-space between a shape and the type.
- **Gravity:** a shape-and-text composition sits on the bottom edge of its field and is built up like bricks.
- **At most two shapes side by side, and never two of the same shape in one block.** If a shape must repeat, change its colour. Spread shapes across the composition rather than piling them on one side.
- Shape colours come from the primary and secondary palette, with clear contrast against the field. A shape that melts into its background gets a different colour.
- The **pill** may stretch in length. The other shapes keep their proportions, and all shapes in one block keep the same optical height.
- Outlined shapes suit an adult or formal audience. Filled shapes are the default.
- Uses: a heading accent, a building brick in a headline, a **highlighter** behind the one key fact (e.g. the winner), and the rank marker on the podium.

### Icons

Outline only, one consistent stroke weight, medium complexity (neither minimal nor intricate), as in the manual's `ikony-SDA.ai`. No filled glyphs and no mixed icon sets.

## Components

### Buttons

- **Shape:** 4px corners (`--radius-sm`), 38px minimum height, 8px × 16px padding.
- **Primary:** Federation Green fill, pure black 1px border, black label at weight 730, 13px. The keyline is not optional — it is what makes the button read as a control rather than a coloured rectangle.
- **Secondary:** Identical geometry and keyline, Surface background, standard text colour. Used for logout and for any non-committing action.
- **Danger:** Surface background, `rgba(232, 21, 37, 0.55)` border, Signal Red label. Destructive actions are outlined in red, never filled with it.
- **Suspend:** Surface background, Alert Magenta border, standard ink label. The one control that produces a suspension carries suspension's colour on its edge — magenta is `3.49:1`, sound for a border and not for text, so the label stays readable.
- **Hover:** Deliberately near-silent — the border and label hold at black. Buttons do not change colour on hover; they respond on press.
- **Active:** `transform: translateY(1px)`. A real physical nudge, 140ms, on the standard ease.
- **Focus:** 2px solid black outline at 2px offset.
- **Disabled:** `opacity: 0.58`, `cursor: not-allowed`.
- **Submitting:** Label goes transparent and a 16px black ring with a transparent top spins at 700ms linear, centred. The button keeps its size, so nothing reflows.
- **Record action:** A button stripped back to a text link (`.record-action`) — Deep Pitch Green, 13px, weight 730, no border or padding — for inline actions inside a panel title or table row.

### Chips (status and assessment)

- **Style:** 24px tall, Surface background, 1px Line border, 4px corners, 12px label at weight 730, with left padding of 13px to clear the stripe.
- **The stripe:** A 5px absolutely-positioned `::before` filling the full height of the left edge, coloured by the `--indicator-color` custom property. The chip itself never changes background.
- **State mapping:** `--indicator-color` is set per modifier — Federation Green for imported / received / **pozitívny** / **met**, Caution Gold for replayed / **neutrálny** / **pending**, Signal Red for failed / **negatívny**, Civic Blue for informational and for an **open** review case, Alert Magenta for urgent and for a **suspended** accreditation. Duplicate-confidence chips reuse the same three-colour vocabulary.
- **Requirement states use the same chip.** `status-met` and `status-pending` express "Splnené" / "Chýba". There is no separate pill: a requirement is a status, and the chip already keeps its label at full contrast while the colour rides the stripe.

### Tags

- **Style:** Surface Muted fill, no border, 4px corners, 2px × 8px padding, 12px Muted text at weight 730. The quiet counterpart to a status chip — metadata, not state.

### Cards / Containers

- **Corner Style:** 8px (`--radius-md`).
- **Background:** Surface. Mobile row-cards use Surface Raised.
- **Shadow Strategy:** The hairline Panel shadow only — see Elevation & Depth.
- **Border:** 1px Line. An attention panel adds a 3px Federation Green top border.
- **Internal Padding:** 24px. Panels set `overflow-x: auto` so a wide table can scroll inside the panel rather than breaking the page.
- **Empty state:** `.empty-panel` holds a 170px minimum height with centred content, so an empty panel keeps the grid's shape instead of collapsing.
- **Loading state:** Skeleton blocks on Surface Muted with a Federation-Green-tinted shimmer sweeping across at 900ms — the one place the green animates.

### Inputs / Fields

- **Style:** Pure White fill (not Surface — the field is a hole, not a tile), 1px Line Strong border, 4px corners, 38px minimum height, 8px × 12px padding, full width.
- **Label:** A `display: grid` wrapper with an 8px gap, 13px Text Soft at weight 730. Labels sit above fields, always.
- **Focus:** Border goes pure black and a 3px `accent-muted` ring appears; the native outline is removed. This is the one place the green appears as a soft wash, and it is 14% opacity.

### Navigation

- **Style:** Sticky header, 64px minimum height, 96%-opaque white with a 14px backdrop blur, a 4px Federation Green top border, and a 1px Line bottom border.
- **Links:** 36px tall, 7px × 12px, 13px at weight 730, Text Soft, transparent 1px border that becomes visible on hover.
- **Hover:** Surface Muted fill, Line border, black label.
- **Active:** The hover treatment plus `box-shadow: inset 0 -2px 0` in Federation Green — an underline drawn inside the element. Marked with `aria-current="page"`.
- **Mobile (≤820px):** Logo moves right, a hamburger drawn from three CSS gradient rules takes the left, and the panel collapses to a stacked grid of full-width 44px links. The active marker rotates to `inset 4px 0 0` — a left edge instead of a bottom edge.

### The Stupeň Glyph (signature component)

The system's one true piece of iconography, and the fastest read on any screen: `.bricks` renders accreditation level as three ascending bars — 7px, 11px, 15px tall, 8px wide, 2px corners, 2px apart, bottom-aligned in a 22px box. Achieved levels are Federation Green; unachieved are Line Strong. A `.lg` variant scales to 30px (11px wide, 10/18/26px tall, 3px gaps) for detail pages.

**When the accreditation is suspended, the achieved bars turn Alert Magenta** — the level is still shown, but its colour says the status out loud. Paired with `.level-name` (13px, weight 730, no wrap) inside a `.level` flex wrapper.

This glyph is the visual argument of the whole product: a stupeň is a height you have climbed, not a badge you hold.

### Ratio Bar

A 7px pill-radius track on Surface Muted, filled by a Federation Green positive segment and a Signal Red negative segment, laid out beside its numeric value in a `minmax(74px, 96px) auto` grid. Signed counts beside it are colour-coded — positives in Deep Pitch Green, negatives in Signal Red, neutrals in Muted at 12px — and all of them are tabular.

### Messages

Full-width, Surface background, 1px Line border, 4px corners, and a **5px left border** that carries the meaning: Federation Green by default, Signal Red for errors, Caution Gold for warnings. 15px at weight 620, `overflow-wrap: anywhere`.

## Do's and Don'ts

### Do:

- **Do** apply colour as an edge — a 5px stripe, an inset rule, a left border. The Edge Rule is the system's strongest signature.
- **Do** put a hard 1px pure-black keyline on every button. It is what separates a control from a coloured rectangle.
- **Do** give every `<td>` in a data table a `data-label` matching its column head, so it survives the 820px card transformation.
- **Do** use `font-variant-numeric: tabular-nums` on any number a user compares against another number.
- **Do** reach for the tonal ladder (Surface → Surface Raised → Surface Muted) when you need separation, before you reach for a border, and long before you reach for a shadow.
- **Do** keep table body text at 13px. The density is deliberate; a committee scans hundreds of rows.
- **Do** give the stupeň glyph its suspended variant wherever a level is shown — a level without its status is an incomplete record.
- **Do** hold headings at weight 820 and body at 450. That gap is the hierarchy.
- **Do** set mobile fields to 16px so iOS Safari does not zoom on focus.
- **Do** mark machine-generated identifiers with `.mono` so a user knows to copy rather than retype them.

### Don't:

- **Don't** add a third shadow value. Menus get `0 14px 34px rgba(0,0,0,0.12)`; everything else gets the hairline or nothing.
- **Don't** fill a shape with a state colour. Statuses, messages, and intros stripe their edge; in the ledger register only the primary button and the achieved stupeň bars are filled. (Brand-register colour fields are identity, not state; see *Brand Register*.)
- **Don't** use Alert Magenta (`#FF1FA9`) for anything but a suspended accreditation.
- **Don't** use Pink, Yellow, Cyan, Sky, or Pea as UI state tokens. In the ledger register they never appear; in the brand register they are shape colours and league colours only.
- **Don't** use the brand register inside Správa, tables, or forms, and don't mix a colour field and ledger rows in one block.
- **Don't** let shapes float free, pile up, or repeat in one block: they sit on the text baseline at cap height, at most two side by side.
- **Don't** add `letter-spacing` — not to uppercase labels, not to headings. The Untracked Caps Rule is explicit in the CSS.
- **Don't** solve a narrow viewport with horizontal table scrolling. Tables become cards at 820px.
- **Don't** introduce a second typeface. Epilogue carries the whole hierarchy; the monospace stack is a system fallback for machine strings, not a design choice.
- **Don't** use the 10-11px Micro tier on desktop. It exists only below 820px.
- **Don't** use pure black (`#000`) for body text — it is the drawing colour, not the reading colour. Text is `#101411`.
- **Don't** add a large corner radius to UI chrome. Nothing above 8px exists except the two pill cases (ratio bar, spinner). The brand shapes keep their own drawn corners.
- **Don't** build gradient hero cards, glass panels, floating soft-shadow tiles, or purple-blue accents. The generic SaaS dashboard is the confirmed anti-reference.
