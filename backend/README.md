# Partner Portal backend

FastAPI modular monolith with three entrypoints (design §1, ADR-01):

| Entrypoint | Surface | Module |
|---|---|---|
| `partner_api` | `partner.tijori.ai` | `app.entrypoints.partner_api:create` |
| `customer_partner_api` | `app.tijori.ai` (consent endpoints) | `app.entrypoints.customer_partner_api:create` |
| `admin_partner_api` | `admin.tijori.ai` | `app.entrypoints.admin_partner_api:create` |

```sh
pip install -e ".[dev]"
pytest
python scripts/dev_stack.py --port 8100   # local DB, migrations, seed data, API (recommended)
# or, against a database you configured yourself (TJ_* variables):
uvicorn --factory app.entrypoints.partner_api:create --reload
```

Settings are `TJ_*` environment variables; see `app/core/config.py` and `../.env.example`.
