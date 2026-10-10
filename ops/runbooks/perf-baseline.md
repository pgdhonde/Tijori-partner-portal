# Performance baseline and load test (T-133)

**Audience:** the engineer running a load test against staging before a release.
**Pass criteria:** every k6 threshold in `tests/load/scenarios/partner_mix.js` holds. That means the design §22.2 p95 budgets per endpoint class, and an error rate under 1%.

## Before you start

- **Target staging only.** The seed script refuses `TJ_ENV=prod`, and the k6 script requires an https URL. Never point either at production.
- **Use a synthetic dataset.** Organisations are named "Load Test Partners NNN (synthetic)", and emails end in `@loadtest.invalid`.
- **Announce the test window** in the engineering channel. Load tests trip latency alerts.
- **Size staging like production:**
  - API: 3 tasks, autoscaling 3 → 12.
  - Database: db.r7g.xlarge.
  - PgBouncer: `default_pool_size=40`.

## Steps

0. **Take an RDS snapshot of staging** named `pre-load-test-<date>`.

1. **Seed** (from `backend/`, with staging settings exported):

   ```
   python ../tests/load/data-seed/seed.py --orgs 20 --advisors 10 --families 500 --out ../tests/load/credentials.json
   ```

   This creates 200 signed-in advisors and 10,000 families with snapshots and tasks. `credentials.json` holds live staging sessions. It is gitignored; delete it after the run.

2. **Run the three scenarios**, one at a time. Save each JSON summary under `tests/load/results/` (also gitignored):

   ```
   k6 run -e BASE_URL=https://partner.staging.tijori.ai -e SCENARIO=ramp  --summary-export tests/load/results/ramp.json  tests/load/scenarios/partner_mix.js
   k6 run -e BASE_URL=https://partner.staging.tijori.ai -e SCENARIO=soak  --summary-export tests/load/results/soak.json  tests/load/scenarios/partner_mix.js
   k6 run -e BASE_URL=https://partner.staging.tijori.ai -e SCENARIO=spike --summary-export tests/load/results/spike.json tests/load/scenarios/partner_mix.js
   ```

   | Scenario | Shape | What it proves |
   |---|---|---|
   | ramp | 20 → 500 RPS over 15 min, held for 10 min | Design capacity (5× the expected peak) |
   | soak | 100 RPS for 30 min | No leaks, pool exhaustion or creeping latency |
   | spike | 50 → 800 RPS in 30 s | Autoscaling and back-pressure; errors recover |

3. **Watch while it runs.** These are the Grafana dashboards in `ops/grafana/`:
   - API latency by route class
   - Database pool wait
   - Redis hit ratio
   - Outbox lag
   - ECS task count

4. **Record the results** in the table below, with the commit and the date. A failed threshold blocks the release until it is tuned or the budget is renegotiated with Product.

5. **Clean up:**
   - Delete `credentials.json`.
   - Restore the staging database from the snapshot taken before seeding (step 0). This is safer than deleting synthetic rows across dozens of foreign-key tables.

## Tuning checklist (if a budget fails)

- Run `EXPLAIN (ANALYZE, BUFFERS)` on the slow route's queries, with staging-sized data (design §22.3).
- Check `pg_stat_statements` for the top queries by total time.
- Dashboard over budget: check the Redis hit ratio and the 60-second cache. The dashboard's queries run one after another, which is a documented deviation; running them in parallel is the next step.
- Many requests waiting on the pool: raise `TJ_DB_POOL_SIZE` per worker, or the PgBouncer `default_pool_size`, watching database CPU.

## Results

| Date | Commit | Scenario | RPS achieved | Error rate | p95 cached / list / detail / dashboard / write / auth (ms) | Pass |
|---|---|---|---|---|---|---|
| — | — | — | Pending the first staging run (needs the staging environment) | | | |
