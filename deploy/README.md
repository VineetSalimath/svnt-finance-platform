# Central-server deployment

Nothing has been deployed to the SVNT server. Confirm Windows/Linux, internal hostname, TLS provisioning and expected concurrency first.

Configure and verify [Microsoft Entra sign-in](../docs/MICROSOFT_SIGN_IN.md) before deployment. Use explicit identity links, keep module permissions separate, and omit query strings from authentication access logs. The local Microsoft launcher is for testing only; use protected environment settings and a service manager in production.

1. Copy source without `.venv`, `var`, caches or private data. Create a Python 3.12+ environment and install pinned `requirements.txt`.
2. Use a dedicated least-privilege service account. Protect configuration/database/private upload/report/temp directories using Linux mode 0700 or equivalent Windows ACLs. Keep all data outside the web root on local disk.
3. Supply production environment settings using `server.env.example` as a template. Generate a fresh signing secret securely. Keep source retention zero unless explicitly approved.
4. Prepare runtime directories, migrate the database, create accounts interactively and run `manage.py check --deploy` under production settings. No default credentials exist.
5. Run Waitress on loopback behind the company HTTPS reverse proxy. Restrict access to office/VPN networks, use exact allowed hosts/origins, limit requests to 22 MiB, allow a processing timeout above the matching budget (e.g. 120 seconds), and throttle logins. Do not directly expose the WSGI listener or serve report directories statically.
6. Set `SVNT_TRUST_PROXY=1` only if the trusted proxy overwrites forwarded-protocol headers. Production enables secure cookies, HTTPS redirects and HSTS; preload is intentionally off for the internal hostname.
7. Configure your OS service manager for startup/restart and protected settings. Run cleanup on startup. No timed reconciliation schedule is included.
8. Repeat the synthetic browser acceptance test through the internal hostname, verify authentication/source cleanup/expiry, then conduct a trial with Rehman Sir.

```text
waitress-serve --listen=127.0.0.1:8000 --threads=4 --max-request-body-size=23068672 svnt.wsgi:application
```

For PostgreSQL, install and pin a compatible psycopg driver, supply SVNT_DB_* variables securely, migrate, and repeat tests/concurrency checks. The delivered SQLite path is the one tested here. Back up the database/signing secret together; preserve audit data and avoid backing up transient financial files without an approved retention policy.
