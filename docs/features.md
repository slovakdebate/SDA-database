# Interface features

Details of individual features in the application.

## Email export

On the **Profily** (Profiles) tab, the **Exportovať emaily** (Export emails) button
prepares the addresses of active, inactive or all judges, optionally narrowed by the
current search. The export is available to anyone with the `view_judgeprofile`
permission and covers all result pages. By default it uses primary addresses; a
toggle adds additional emails. Duplicates and invalid addresses are skipped
automatically and listed in the summary. Addresses can be copied separated by
commas or semicolons, or downloaded as TXT or CSV. Files are generated in the
browser from the same result as the preview; addresses are not saved to the
browser's persistent storage.

## Appearance

The moon or sun icon in the header switches between light and dark mode, also
before signing in. Without a saved choice, the appearance follows the device
setting. A manual choice is saved in the browser and synced across open tabs.
Interface colors are defined in `app.css`; `theme.js` sets the theme before the
stylesheets load, so the page never flashes the opposite theme.

## People

Every human in the database is a **Person** (`registry.Person`), whatever
roles they have. A judge is a Person with a judge profile; a debater imported
from tournament results is a Person without one; someone who does both is one
Person with both records.

- A judge profile and its Person share the same `public_id`, so existing
  links keep working.
- For now, judge identity is still edited on the judge profile. Every save
  copies the name, emails and external ID to the Person
  (`registry/people.py`).
- Emails are stored per person (`PersonEmail`) with where they came from
  (judge profile, Tabbycat import, registration, manual). The same email may
  belong to several people, because siblings often share a parent's address.
  A shared email is never used to match anyone.
- IDs from source systems (`PersonIdentifier`), for example a Tabbycat
  speaker ID, make re-imports and manual corrections stable.
- Merging two judge profiles also merges their People. The merged Person
  stays, pointing to the one it was merged into.
- **Hide name publicly** on a Person makes public pages show "anonymous
  speaker" instead of the name.

The results import that creates debaters is described in
[results-api.md](results-api.md).
