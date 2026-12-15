# Backend deployment

The backend is a Django application that can run on any platform supporting
Python and WSGI. Production hostnames and allowed frontend origins are supplied
through environment variables rather than application source.

## Secrets and ignored files

Keep local credentials in `.env` and production credentials in the hosting
provider's secret settings. Never commit `.env` or other credential-bearing
files. The backend `.gitignore` excludes environment files, Python caches,
local databases, generated media/static files, and local KYC uploads. Ignore
rules do not remove files already tracked by Git.

**Do not publish this repository history as-is.** A prior commit includes
`backend/.env` and private local data. Rotate every credential that was ever
stored in that environment file, and remove sensitive files from Git history
before publishing the repository publicly. Deleting them in a later commit is
not sufficient.

## Production setup

Configure the required production variables below in the hosting provider.
Set `FRONTEND_URL` to the deployed frontend's
HTTPS origin. `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` accept
comma-separated HTTPS origins and default to `FRONTEND_URL`; set them only when
additional exact origins are required. Set `ALLOWED_HOSTS` to the backend
hostnames provided by the platform. This keeps domain changes in deployment
configuration rather than source code. Use a Neon PostgreSQL connection string,
a TLS-protected Redis/Valkey URL, distinct room-media and private-KYC R2
credentials and buckets, Hostinger SMTP credentials (port 465 with
`EMAIL_USE_SSL=True` and `EMAIL_USE_TLS=False`), and exact HTTPS host/origin
values.
Set the Cashfree live endpoint when enabling production payment credentials.
Never commit real values or provide them in issue reports.

HSTS uses a one-year max-age by default. `SECURE_HSTS_INCLUDE_SUBDOMAINS` and
`SECURE_HSTS_PRELOAD` default to false; enable them only after verifying all
affected subdomains use HTTPS and the domain is intentionally being submitted
for preload.

The web service runs with `backend.settings.prod`, which rejects unsafe
production configuration. Scheduled jobs use `backend.settings.base` with
`DEBUG=False`; they need the database and SMTP settings but do not require the
web service's Redis or R2 configuration.

Before deploying, run:

```powershell
python manage.py check --deploy --settings=backend.settings.prod
python manage.py makemigrations --check --dry-run --settings=backend.settings.dev
python manage.py test
```

Run migration checks and tests only with a dedicated staging or disposable
database configured; do not point them at production data.

Deploy only after the checks pass and the production secrets are configured.
Verify authentication/OTP, uploads, payments, email, and scheduled jobs against
staging before switching real users to the service.
