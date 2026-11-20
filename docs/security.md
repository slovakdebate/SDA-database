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
- `superadmin`

Assign users to them in the Django admin or the shell. Django `is_superuser` still has all permissions.

## Two-factor authentication

Every signed-in user can turn on TOTP two-factor authentication at
`/accounts/2fa/`. Once enabled, signing in requires a 6-digit code from an
authenticator app. Administrators can see 2FA status in the Django admin and,
if needed, reset a user's 2FA through the `UserTwoFactorConfig` record. After
five wrong codes, verification is temporarily locked.

## User accounts

Self-registration is off after deployment. It is turned on in the Django admin
in the `Nastavenia databázy` (database settings) record. Only a person whose
email is assigned to exactly one judge profile can register; the registration
link verifies the mailbox before the account is created. Their own profile then
shows only personal assessment counts, accreditation and debate statistics, not
feedback or comments.
