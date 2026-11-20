# Security and access

Security model, roles, two-factor authentication and user accounts.

## Security model

- All data pages are protected by Django auth and permission checks.
- Only the login page, `/healthz/`, static assets and the bearer-token API endpoints under `/api/v1/` are public.
- API tokens are read only from environment variables (`API_TOKENS_TABBYCAT`). Each client token is limited to its scopes and to its own `source_system`; see [Machine API](tabbycat-api.md).
- Tabbycat is a trusted source: the emails it sends are added to judge profiles, and self-service registration (after mailbox verification) may claim a profile by any of its emails. Anyone with admin access to the SDA Tabbycat can therefore influence which mailbox can claim a profile; keep that access limited.
- Regular web forms use CSRF protection.
- Judge detail pages use a UUID `public_id`, not a sequential database ID.
- The import log stores a sanitized payload; IP addresses, URL fields and the internal admin user are removed.

## Roles

Migrations create these groups:

- `viewer`
- `accreditation_admin_committee`
- `accreditation_decider`
- `superadmin`

Assign users to them in the Django admin or the shell. Django `is_superuser` still has all permissions.
Every deploy only *adds* permissions that are missing from these groups; permissions you grant or
remove by hand in the admin are kept.

## Accreditation decisions

- Raising a stupeň is always a committee decision on a proposal. The bulk page creates proposals
  instead of raising levels, and only users with `decide_accreditationproposal` can set a starting
  level on a new profile or change the level or accreditation status in the Django admin or the
  profile form. Everyone else suspends through a review case.
- Nobody can decide about the judge profile linked to their own account (proposals, review cases,
  level and status changes).
- The thresholds (3 positive posudky from 2 assessors at ≥ 60 % may be proposed; 5 from 3 must be;
  complaint review at 2, mandatory at 4 from 2 clubs; 2 new posudky before a review decision) live
  only in `registry/domain/accreditation_policy.py`.

## Audit log

Every decision and sensitive change is written to an append-only audit log (Django admin →
**Audit**): proposals created, approved and rejected; review case decisions; level and status
changes; profile creation, edits and merges; feedback edits and deletions; assessor authorizations
granted or revoked; complaints; 2FA resets. Entries record who, when, which profile and a short
summary. They cannot be edited or deleted, in the admin or in code. The accreditation history
(`AccreditationEvent`) is read-only in the admin as well.

## Two-factor authentication

Every signed-in user can turn on TOTP two-factor authentication at
`/accounts/2fa/`. Once enabled, signing in requires a 6-digit code from an
authenticator app. After five wrong codes (when signing in or when turning 2FA
on), verification is locked for 10 minutes.

**2FA is mandatory** for accounts that can change accreditation data: Django
staff and superusers and anyone with `manage_accreditation` or
`decide_accreditationproposal`. Until they turn it on, every page redirects to
the 2FA setup, and they cannot turn it off. The rule is on in production and can
be switched off with `DJANGO_REQUIRE_2FA_FOR_STAFF=False`.

The Django admin shows each user's 2FA status but never the TOTP secret. A user
who lost their device is helped with the **Resetovať 2FA** action on the
`2FA nastavenia` list; they then set it up again.

## Rate limits

Counted per client IP and per username or email, in the shared database cache:

| What | Limit |
| --- | --- |
| Failed sign-ins | 10 per username, 30 per IP, per 15 minutes; then sign-in is refused (HTTP 429) without checking the password |
| Password reset emails | 3 per address, 10 per IP, per hour; further requests show the same page but send nothing |
| Registration emails | 3 per address, 10 per IP, per hour |

The registration form gives the same answer whether or not the email belongs to
a judge or an existing account, so it cannot be used to test addresses. Changing
an account's email requires the current password.

## User accounts

Self-registration is off after deployment. It is turned on in the Django admin
in the `Nastavenia databázy` (database settings) record. Only a person whose
email is assigned to exactly one judge profile can register; the registration
link verifies the mailbox before the account is created. Their own profile then
shows only personal assessment counts, accreditation and debate statistics, not
feedback or comments.
