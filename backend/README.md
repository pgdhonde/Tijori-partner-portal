# Partner Portal backend

FastAPI modular monolith with three entrypoints (design §1, ADR-01):

| Entrypoint | Surface | Module |
|---|---|---|
| `partner_api` | `partner.tijori.ai` | `app.entrypoints.partner_api:app` |
| `customer_partner_api` | `app.tijori.ai` (consent endpoints) | `app.entrypoints.customer_partner_api:app` |
| `admin_partner_api` | `admin.tijori.ai` | `app.entrypoints.admin_partner_api:app` |

```sh
pip install -e ".[dev]"
pytest
uvicorn app.entrypoints.partner_api:app --reload
```

Settings are `TJ_*` environment variables; see `app/core/config.py` and `../.env.example`.
