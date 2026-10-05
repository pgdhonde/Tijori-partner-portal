# Tijori.ai Partner Portal

The secure workspace at `partner.tijori.ai` for external professionals and institutions working with Tijori families.

The portal is built specification-first:

| Document | Purpose |
|---|---|
| [specs/partner-portal/requirements.md](specs/partner-portal/requirements.md) | Testable requirements (EARS), with stable `REQ-*` IDs |
| [specs/partner-portal/design.md](specs/partner-portal/design.md) | Architecture, security, data model, APIs |
| [specs/partner-portal/tasks.md](specs/partner-portal/tasks.md) | Dependency-ordered implementation tasks (`T-*`) |
| [docs/adr/](docs/adr/) | Architecture decision records |

## Non-negotiables

Partners never get unrestricted vault access. All partner access is purpose-bound, scope-bound, time-bound, revocable and audited. The server never decrypts protected customer content. Authorisation is enforced only server-side, and every security path fails closed. See requirements §1.3.

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI modular monolith: `partner_api`, `customer_partner_api`, `admin_partner_api`, workers |
| `frontend/` | Flutter Web partner client |
| `e2e/` | Playwright end-to-end tests |
| `infra/` | Terraform, Cloudflare, local dev configuration |
| `ops/` | Dashboards, alert rules, runbooks |
| `tests/load/` | k6 load tests |

## Local development

Requirements: Python 3.12, Flutter (version pinned in `frontend/.fvmrc`), and either a local PostgreSQL 16+ installation or Docker.

**Without Docker** (uses your installed PostgreSQL binaries, with a private cluster in `backend/.devdb`):

```sh
cd backend
python -m venv .venv && .venv/Scripts/activate        # macOS/Linux: . .venv/bin/activate
pip install --require-hashes --no-deps -r requirements-dev.lock && pip install --no-deps -e .
python scripts/dev_stack.py --port 8100               # prints a demo login and TOTP setup key

cd ../frontend
flutter run -d chrome --web-port 8080 --dart-define=API_BASE_URL=http://localhost:8100
```

The design-system gallery is at `/dev/gallery` in debug builds.

To try partner onboarding locally, open `http://localhost:8080/apply` and submit an application. The dev stack writes every email to `backend/.devdb/mail/` (one file per message). Open the invitation link from that file, set a password, sign in and set up the authenticator app. Then complete the onboarding wizard. Reviewer actions (review, approve, activate) are on the admin API, which needs an admin IdP token. Uploading proof documents needs object storage (MinIO or S3), so in the Docker-less dev stack the upload button says storage is unavailable. Device keys need a current Chrome, Edge, Firefox or Safari.

**With Docker:** `docker compose up -d` starts postgres, pgbouncer, redis, rabbitmq, minio, mailpit, clamav and toxiproxy (not yet exercised; see tasks.md §1.4).

**Tests:** `cd backend && pytest` (starts a throwaway PostgreSQL automatically) and `cd frontend && flutter test`.

**After editing `backend/pyproject.toml`**, regenerate the locks with `make lock`.

## Contributing

Every PR references its task ID and completes the Definition of Done checklist in the PR template. Install the hooks with `pip install pre-commit && pre-commit install`.
