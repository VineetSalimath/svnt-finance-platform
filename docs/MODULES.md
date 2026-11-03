# SVNT Finance modules

SVNT Finance is one authenticated application. Signing in opens the platform home at `/`, where users see only modules they can access. Bank reconciliation is the first module at `/reconciliation/`. New modules can be developed independently and added to the home page when ready.

## Structure

| Location | Responsibility |
|---|---|
| `svnt/modules.py` | Module catalogue and shared access checks |
| `svnt/urls.py` | Platform routes, module mounts and old-link compatibility |
| `webapp/views.py` | Platform home, sign-in, sign-out and stylesheet |
| `modules/bank_reconciliation/urls.py` | Namespaced reconciliation routes |
| `modules/bank_reconciliation/views.py` | Uploads, run review and workbook download |
| `templates/reconciliation/` | Reconciliation pages and calculation components |
| `templates/home.html`, `base.html`, `login.html` | Shared platform pages |
| `reconciliation/` | Existing parsing, matching and workbook engine |
| `webapp/models.py`, `forms.py`, `storage.py` | Existing reconciliation persistence/upload code retained for compatibility; new modules must not reuse Run as a generic job table |

The existing Run and TransactionSeen tables, run IDs, filenames, reports and accounting checks remain in place. Moving database tables would add migration risk without helping this structural change. Root template wrappers and `webapp.views.view_payload` remain for existing local scripts/tests. New code should use the module paths.

## Routes and saved links

- `/`: Finance home and the user's five most recent reconciliation runs, when authorized.
- `/reconciliation/`: upload and the user's latest fifteen runs.
- `/reconciliation/runs/<id>/`: review a run.
- `/reconciliation/runs/<id>/download/`: download its workbook.
- `/runs/<id>/` and its download URL: existing bookmarks still work with the same access and owner checks. Filters/query parameters still apply.
- POST to `/`: compatibility for an upload form left open during an upgrade. It delegates to the guarded reconciliation module; GET never shows the upload form.

Report retention and ownership still apply. An expired report stays expired, and module permission does not let a reviewer see another user's runs.

## Access and upgrade

Run the normal migration before starting the updated application:

```powershell
.\.venv\Scripts\python.exe manage.py migrate --noinput
```

Migration 0003 defines `webapp.access_reconciliation`. It does not grant it to every active user or change user roles. Existing active superusers retain Django's existing permission behavior. The inspected local installation has one existing account, already a superuser, so no new user grant is needed there.

For an ordinary existing reviewer, the administrator explicitly grants access on the trusted server:

```powershell
.\.venv\Scripts\python.exe manage.py set_module_access --user REVIEWER_USERNAME --module reconciliation --grant
```

To revoke a direct grant:

```powershell
.\.venv\Scripts\python.exe manage.py set_module_access --user REVIEWER_USERNAME --module reconciliation --revoke
```

The command refuses to claim revocation when superuser status or a group also grants access. Resolve that source of access separately. New users created directly through Django have no module access by default. The existing `create_reviewer` command explicitly creates a Bank reconciliation reviewer and grants only this module permission. `reconcile_files` also checks the chosen user's module access.

An authenticated user without assigned modules sees a clear empty state. Direct module URLs and uploads return an access-denied page. The module catalogue is not an authorization substitute: guard each view with `module_required` and retain object ownership checks.

## Adding the next module

1. Create `modules/<module_name>/` with its own views and namespaced URL configuration. Put its templates in a separate subfolder extending the shared platform base.
2. Give it separate business logic, models and migrations as needed. Register a Django app if it owns models. Use distinct storage/report paths and retention rules; do not route unrelated data through reconciliation's uploads or run tables.
3. Define a distinct Django permission and add a FinanceModule entry to `svnt/modules.py`. Grant access explicitly, then protect all entry points with the shared guard. New module URLs are mounted in `svnt/urls.py`.
4. Keep module-specific configuration out of shared platform startup so a bad module configuration does not prevent users opening Finance home.
5. Add tests for permission denial, user isolation, navigation and the module's calculations/workflow. Introduce its recent activity only when its ownership/access checks are implemented.

The home page lists Receivables and retention, Bank reconciliation and Pending billing when the signed-in user has their respective permissions. Active Django superusers have all three automatically. Module administrator roles do not confer platform superuser access or access to unrelated modules.

Receivables owns `modules/receivables/`; Pending Billing owns `modules/pending_billing/` at `/pending-billing/`. Each has separate tables, permissions and jobs. Their shared-record role policies differ from reconciliation's per-user runs. Pending Billing reads existing invoices through its narrow `receivables_gateway.py` and stores allocations in its own tables, leaving Receivables calculations unchanged. See [tracker operations](RECEIVABLES.md) and [Pending Billing operations](PENDING_BILLING.md).

After updating source, back up the platform database, run `python manage.py migrate --noinput` and restart the existing platform launcher. Continue using existing platform accounts and Microsoft sign-in. Do not replace the platform database with a test database. Test-account credentials, sample records and workbook imports are not transferred by code integration.

## Development and production

Module separation is a code and permissions boundary, not process isolation. All modules still run in one Django application. Use separate development/staging and production checkouts, databases, secrets and data directories. Develop with synthetic files; deploy a tested release with a backup and rollback plan. Do not edit a running production checkout to develop the next module. The source package excludes local configuration, uploaded files, reports and the database.

Microsoft Entra sign-in is now available through the shared platform authentication layer; see [setup and verification](MICROSOFT_SIGN_IN.md). It preserves the same explicit module permissions and per-user run ownership. A background worker, input confirmation preview, proposal acceptance/rejection, an accounting confirmation ledger and a production backup/restore service remain separate planned work.
