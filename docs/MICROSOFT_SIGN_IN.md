# Microsoft sign-in and deployment handover

SVNT Finance now supports a single Microsoft Entra workforce tenant using MSAL's authorization-code flow. Microsoft handles passwords and MFA. Registering the app alone does not enable sign-in: the server also needs its tenant/client IDs, a credential, matching callback URL and explicit user links.

## Local setup for Vineet

The supplied IDs are saved in private `var/entra.local.json` on this laptop. No client secret is saved there. Do not copy the entire `var` directory into a source package.

1. In **Entra ID → App registrations → SVNT Finance → Authentication**, add a **Web** platform with this exact redirect URI:

   `http://localhost:8000/auth/microsoft/callback/`

   Include the trailing slash. Do not select SPA/mobile, enable implicit grants, or enable public-client flows. Start local tests at **http://localhost:8000/login/** so the callback can use the same session cookie. An old 127.0.0.1 sign-in page redirects to localhost before starting authentication.

2. In **Certificates & secrets → Client secrets → New client secret**, create a development credential under your organisation's expiry policy. Copy its **Value**, not its Secret ID, into your approved password manager. Do not put it in chat, source files, shell commands/history or screenshots. Record its expiry with your IT administrator. A separate production registration/credential is preferred for deployment.

3. Under **Enterprise applications → SVNT Finance**, keep **Assignment required? = Yes** and assign the intended test user. The app requests only `openid` and `profile`, not mail/files/Graph data access or offline access. Have the tenant administrator complete any required consent. No Microsoft account passwords are collected by SVNT Finance.

4. Wait for any reconciliation to finish. Stop the old server with Ctrl+C in its PowerShell window. Then run:

   ```powershell
   cd B:\svnt-finance-platform
   powershell -ExecutionPolicy Bypass -File .\start-microsoft.ps1
   ```

   On the first start, the launcher reads the secret through a hidden prompt and saves an encrypted copy using Windows DPAPI under `var/credentials/` (or the configured runtime data directory). Later starts reuse that copy without prompting. The encrypted filename is specific to the tenant/application, and the directory is restricted to the current Windows account and SYSTEM. The decrypted value is passed to the application only through its process environment. The launcher creates and integrity-checks a SQLite backup, applies pending migrations, preserves the Microsoft identity link, and starts Waitress. It restores its previous environment when stopped. This is a laptop testing launcher, not a production service.

   To replace an expired or incorrect secret, stop the server and run `powershell -ExecutionPolicy Bypass -File .\start-microsoft.ps1 -RefreshSecret`. Enter the replacement only in the hidden prompt. Never commit `var/`, `*.dpapi.json`, or a plaintext secret. The cached file is not a portable credential for another machine or service account; use the appropriate protected service environment/secret manager for server deployment. A missing cache prompts once; an unreadable cache fails with replacement instructions rather than silently exposing or discarding it. Credential expiry remains controlled by Microsoft.

   Encryption uses PowerShell's [DPAPI-backed SecureString conversion](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/convertfrom-securestring?view=powershell-5.1), without a separately stored encryption key.

5. Open **http://localhost:8000/login/** and select **Sign in with Microsoft**. Verify Finance home, Bank reconciliation, and your existing run history. An old report can still have expired under the existing retention policy.

The current local password login remains available during testing. The migration creates one new table; it does not change invoices, reports, existing users or module permissions. The changed authentication backend paths mean sessions from the older release may require signing in again. The launcher deliberately refuses to replace a conflicting identity link.

## User mapping and permissions

Sign-in is authorised by the tuple **tenant ID + user Object ID**, explicitly linked to an existing Django user. Email addresses, display names and `@svntech.com` suffixes never establish permissions or link accounts. Use **Entra ID → Users → person → Overview → Object ID**, not the app/service principal Object ID.

For another existing user, run on the trusted server:

```text
python manage.py link_entra_user --user LOCAL_USERNAME --tenant-id TENANT_GUID --object-id USER_OBJECT_GUID
python manage.py set_module_access --user LOCAL_USERNAME --module reconciliation --grant
```

Linking grants no module, staff or administrator permission. Do not create a second SVNT account for an existing reviewer: existing reports are owned by the original user ID. There is no public registration or automatic account provisioning. Global Administrator status in Microsoft is not used to grant application access; explicit local linking still applies.

Disable the local Django account to stop its access immediately. Removing Entra assignment prevents new Microsoft sign-ins, but an already established SVNT session can persist for up to its one-hour lifetime. The application's **Sign out** ends only the SVNT session, not the user's other Microsoft sessions. Next sign-in displays Microsoft's account selector. Entra MFA/Conditional Access policy is managed by IT, not bypassed by this app.

## Production settings

The final server, hostname and networking are not yet confirmed. `finance.svntech.com` is a proposed hostname, not a deployed service. For that hostname, the production Web redirect would be:

`https://finance.svntech.com/auth/microsoft/callback/`

Configure `deploy/server.env.example` through the protected service environment/secret manager. This application does not automatically read `.env` files. Production startup validates the explicit tenant/client IDs, secret, exact allowed host, callback path and HTTPS. Do not commit environment credentials. The local profile is not loaded in production.

After a successful live Microsoft test, set **SVNT_LOCAL_LOGIN_ENABLED=0** and restart to require Microsoft sign-in. This disables the local login handler and invalidates sessions using the local backend. Keep server-level administrative recovery under IT control. Do not disable local login before confirming Microsoft login works.

Use a separate test environment and backup before deployment. Keep the application behind HTTPS and office/VPN network access, with the Waitress listener private. Coordinate the DNS record, certificate, reverse proxy, service startup, outbound HTTPS to Microsoft and backups with IT. Do not alter the ticketing service as part of initial setup.

## Safe diagnostics

The callback uses a query response for compatibility with SameSite=Lax sessions on localhost and production. Microsoft authorization codes can therefore appear in request URLs. The callback redirects immediately, sends no-store/no-referrer headers and does not persist tokens. Ordinary pages use `Referrer-Policy: same-origin` so browser form posts pass Django's origin/referer checks. Do not set `no-referrer` globally in the app or reverse proxy: browsers may send `Origin: null` on form submissions and trigger a CSRF 403. Configure the reverse proxy/APM to **omit query strings** on authentication endpoints; never capture callback request bodies, headers, cookies or tokens. For Nginx use `$uri`, not `$request`/`$request_uri`, in the relevant access-log format. Avoid Django's development request logging for live SSO tests; the supplied launcher uses Waitress.

Library errors are not displayed or logged verbatim. Investigate Microsoft sign-in failures in the tenant's sign-in logs. Typical checks:

| Symptom | Check |
|---|---|
| Redirect mismatch | Web platform URI, scheme, hostname, port and trailing slash exactly match |
| Sign-in attempt expired | Restart from localhost, allow cookies, use one sign-in tab, finish within ten minutes |
| Account not enabled | Correct tenant/user Object ID linked to an active existing local user |
| No modules assigned | Local module permission; linking alone grants none |
| Microsoft access denied | Enterprise app assignment, consent and tenant policy |
| Microsoft temporarily unavailable | Network access, credential value/expiry and tenant/client IDs |
| No Microsoft button | Restart with the Microsoft launcher, not ordinary start.ps1 |
| Server cannot bind port 8000 | Stop the prior server after current processing finishes |

## Verification and rollback

Synthetic tests cover CSRF, real MSAL PKCE/state/nonce behavior with mocked HTTP, wrong tenant/audience/issuer, expired identity claims, disabled/unlinked accounts, local-login disablement, safe error messages, user-link conflicts and report ownership. Real Microsoft sign-in still requires the portal setup and private credential above.

The local launcher stores SQLite backups under the protected runtime `backups` directory. These backups include personal metadata and session records; they are not source files and are not automatically expired. IT must manage their retention. The signing secret remains in its existing protected location and should be preserved with a production backup according to policy.

To recover from an SSO configuration problem, stop the server and run ordinary `start.ps1` from a clean shell with SSO variables unset. Existing local accounts/passwords remain unchanged. Prefer this configuration rollback over restoring a database. If database restoration is actually needed, stop all writers, preserve the current database and any WAL/SHM files, restore the verified backup in a separate location with the matching settings/secret, test it, then switch the service to it. A pre-upgrade database restore loses subsequent changes. The synthetic backup test exercises SQLite copy/restore; it is not a completed production disaster-recovery exercise.

References: [Microsoft app registration](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app), [user assignment](https://learn.microsoft.com/en-us/entra/identity-platform/howto-restrict-your-app-to-a-set-of-users), [MSAL authorization-code flow](https://learn.microsoft.com/en-us/entra/msal/python/getting-started/acquiring-tokens), [identity claims](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference).
