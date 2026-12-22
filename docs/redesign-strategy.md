# Redesign strategy: from "generated" to "made"

Date: 2026-12-21. Applies to the whole site: Výsledky, Správa, Môj profil, login.

Status: all phases done (December 2026). The rules now live in `DESIGN.md`; this file keeps the reasoning. Where the two differ, `DESIGN.md` is current.

## Why it looks AI-made today

Looking at Domov, a person page, the Správa judge page, Prehľad and Turnaje, the same habits repeat:

1. **Every page explains itself.** An H1 followed by a grey sentence about what the page is ("Rýchly pohľad na rozhodnutia komisie…", "Výsledky turnajov tak, ako ich zverejnil Tabbycat."). Real sites let the content say it.
2. **Coaching sentences inside data.** "Spĺňaš podmienky, aby ťa komisia mohla navrhnúť…", "Vidíš len ty a správcovia.", "Posudky, spätná väzba a sťažnosti sa verejne nezobrazujú." The reader didn't ask.
3. **Middle dots as glue.** `debaty: 3 · ako predseda: 3`, `Návrhy · 4`. 52 places. It's the typographic signature of generated UI: data that should be in columns is flattened into a sentence.
4. **Boxes inside boxes.** Panel → card → chip. The timeline row sits in a bordered card inside the page; home sections are a bordered 2×2 grid with "→" and a blurb under each title. That's the stock "feature grid" layout.
5. **Uppercase micro-labels over big numbers.** ROZHODOVANÉ DEBATY / 3. It's a stat tile even without the tile.
6. **Chips everywhere.** "Len správcovia", "skryté verejne" in dashed boxes on every row. Repeated 20× on a page, they become noise.
7. **Dashboard to-do cards.** Count in a box + title + one-line description + verb link ("Otvoriť", "Prejsť", "Skontrolovať"). Every AI dashboard has this.
8. **Two-row header with segmented control.** Výsledky | Správa pill switch plus a second row of pill tabs.
9. **Decoration without meaning.** The pink pill shape after a person's name.

## The direction: a record book, not an app

Reference points: sports-reference sites (basketball-reference), Wikipedia infoboxes and tables, statistiky.debatovani.cz, a printed tournament booklet. What they share:

- **Content starts at the top of the page.** Title, then data. No intro.
- **Tables are the design.** Good column headers, right-aligned numbers, quiet row rules, no cards.
- **Few containers.** Sections are separated by a heading and space, not borders.
- **Plain facts in one line** under a name: "Rozhodca od 2026/2027, 1. stupeň." Commas and full stops, not dots.
- **Links look like links.** Underlined, in the text colour, not buttons.

The SDA brand stays (Epilogue, Federation Green, the logo). What changes is how much of it each screen uses: brand on the header and the season page, plain typography everywhere else.

On "Claude design": the parts worth taking are its restraint — warm neutral ground, one accent, generous line-height, a real type hierarchy, almost no borders, and copy that says only what's needed. Not its look (serif headings, beige), which would fight the SDA brand.

## Rules (apply to every page)

**Copy**
- No sentence under a page title. Delete, don't rewrite.
- No sentence explaining who can see something. Visibility is shown once per page, not per row (see Staff markers).
- No coaching or status sentences ("Spĺňaš…", "Najbližší … vyprší …"). If the fact matters, show it as data: a row "Najbližšie vypršanie | 18. 3. 2027".
- Empty states: one short phrase, e.g. "Žiadne sťažnosti."
- No `·`. Use a table column, a comma, a line break, or an en dash for ranges. Counts in tabs as a plain number: "Návrhy 4".

**Type**
- Epilogue stays. Headings 700, not 820; body 400–450 at 16px; tables 14px.
- Sentence-case labels, never uppercase micro-labels. Column heads in normal weight, muted colour.
- Numbers: tabular, right-aligned, same size as the text around them. No "big number" stats.

**Layout**
- One content width (~1100px), left-aligned.
- At most one level of container. Default is no container: heading + content + 48px gap.
- Panels only where something is truly a separate object (a form, a dialog, the Akcie side column).
- Tables full-width, 1px row rules, no outer border, no rounded card around them.

**Colour**
- Green for active state and the primary button only. Links are the text colour with an underline (changed during phase 2: the dark green read as a leftover accent).
- Dark mode keeps parity.

**Staff markers**
- Replace per-row "Len správcovia" / "skryté verejne" chips with one bar at the top of the page: "Táto stránka nie je verejná." Per row, a small lock icon with a `title`, only where a row differs from the page.

## Structure

**Header (one row):** logo, the area's nav, then the area switch and the account menu. Account, language and theme share one dropdown.

As built: the switch between Výsledky and Správa stays a visible outlined button ("Správa" / "Výsledky" with a Lucide icon) instead of moving into the account menu, because admins would not find the judge half of the site behind a menu. An earlier green filled button and a dark green "Správa" tag were tried and dropped as too loud. Search sits on Domov, not in the header.

**Domov:** search box at the top, then real content instead of section cards:
- "Najnovšie turnaje": table of the last 8 (date, name, league, teams).
- "Sezóna 2026/2027": link list per league and region to the standings.
- Nothing else. No blurbs, no arrows.

**Person page (Ľudia and Môj profil):**
- Breadcrumb, name as H1 (no pill shape), one facts line: "Rozhodca od 2026/2027, debatér od 2023/2024. 1. stupeň."
- Tabs Debatér / Rozhodca / Posudky as plain underlined tabs.
- Summary as one small table (Debaty, Predseda, Turnaje), not stat tiles.
- Career as one table grouped by season header rows: Dátum, Turnaj, Debaty, Predseda, Vyraďovacie. No timeline dots, no cards.
- Môj profil: accreditation progress as a 3-row table (Kritérium, Máš, Treba), no progress bars and no sentences.

Decided: the green name banners are removed on every page (person, judge, season), along with the SDA shapes.

**Tournament, season, motions:** already table-heavy. Mostly the copy and dot rules, plus removing ledes and outer panel borders.

**Správa, Prehľad:** a plain worklist. Heading "Vyžaduje pozornosť", then a three-row table: Návrhy na rozhodnutie 0, Odporúčania 15, Otvorené kontroly 3, each name a link. No descriptions, no verbs, no count boxes. Season tables below without panel boxes.

**Správa, judge page:** same name header as the person page. Left column data in tables; the right Akcie column stays a panel (it's a real separate tool).

## Phases

Each phase landed with its tests updated.

0. **Copy cleanup** (done): page ledes, helper and coaching sentences, and `·` separators removed across templates.
1. **Foundation** (done): `app.css` tokens (type weights and sizes, no panel borders or shadows by default, sentence-case labels, link style). Single-row header, Správa into the account menu. Biggest visual change for the smallest diff.
2. **Public pages** (done, plus the account dropdown and link colour): Domov content, person page table layout, staff marker bar. Then tournament, season and motions passes.
3. **Správa** (done, plus Lucide icons): Prehľad worklist, judge page header, lists and filters without boxes.
4. **Docs** (done): `DESIGN.md` rewritten to these rules.

## Not changing

Brand colours, Epilogue, the logo, dark mode, mobile table-to-card behaviour, accessibility rules (44px touch targets, 16px fields, focus rings), what is public vs private.
