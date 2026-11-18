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
