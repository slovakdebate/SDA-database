# Bezpečnosť a prístupy

Bezpečnostný model, role, dvojfaktorové overenie a používateľské účty.

## Bezpečnostný model

- Všetky dátové stránky sú chránené cez Django auth a permission checks.
- Verejné sú iba login stránka, `/healthz/`, statické assets a API endpoint s bearer-token autentifikáciou.
- API token sa číta len z `TABBYCAT_FEEDBACK_API_TOKEN`.
- Normálne web formuláre používajú CSRF.
- Detail rozhodcu používa UUID `public_id`, nie sekvenčné databázové ID.
- Import log ukladá sanitizovaný payload; IP adresy, URL polia a interný admin user sa odstraňujú.

## Role

Po migráciách sa vytvoria skupiny:

- `viewer`
- `accreditation_admin_committee`
- `superadmin`

Používateľov do nich priraďte cez Django admin alebo shell. Django `is_superuser` má naďalej všetky oprávnenia.

## 2FA

Každý prihlásený používateľ si vie zapnúť TOTP dvojfaktorové overenie na
`/accounts/2fa/`. Po zapnutí bude po prihlásení potrebný 6-miestny kód z
autentifikačnej aplikácie. Administrátor môže v Django admin rozhraní vidieť stav
2FA nastavení a v prípade potreby používateľovi 2FA resetovať cez záznam
`UserTwoFactorConfig`. Po piatich nesprávnych kódoch aplikácia overovanie
dočasne uzamkne.

## Používateľské profily

Registrácia bežných účtov je po nasadení vypnutá. Zapína sa v Django
administrácii v zázname `Nastavenia databázy`. Registrovať sa vie iba osoba s
emailom priradeným presne k jednému rozhodcovskému profilu; registračný odkaz
overí mailbox pred vytvorením účtu. Vlastný profil potom ukazuje iba osobné
posudkové počty, akreditáciu a debate štatistiky, nie spätné väzby ani komentáre.
