# Runbook: database bootstrap (once per environment)

Creates the PostgreSQL roles the application connects as (design §7.7) after Terraform has created the RDS instance (T-017). Run this once per environment, and again only when you add a role.

## Why this is a manual step

Terraform generates each role's password and stores a full connection string in Secrets Manager under `tijori-partner-<env>/db/<role>`. Terraform cannot create the roles inside PostgreSQL itself without network access to the database, and the database sits in isolated subnets. So a one-off ECS task inside the VPC does it.

## Roles

| Role | Login | BYPASSRLS | Used by |
|---|---|---|---|
| `partner_migrator` | yes | no | Alembic migrations only. Owns the schema. |
| `partner_app` | yes | no | `partner_api` |
| `customer_partner_app` | yes | no | `customer_partner_api` |
| `admin_partner_app` | yes | no | `admin_partner_api` |
| `partner_worker` | yes | no | relay, scheduler, workers |
| `partner_rls_definer` | **no** | yes | Owns the `auth_find_login` and `tj_maintain_partitions` functions only |

No login role may have `BYPASSRLS` or `SUPERUSER`. `test_no_login_role_can_bypass_rls` checks this in CI; re-run it against the environment after bootstrapping.

## Steps

1. **Get the master credentials.** Use the RDS-managed secret (`module.database.master_secret_arn` in the Terraform outputs). Do not copy it anywhere else.
2. **Run the bootstrap task.** Use the backend image, in the private subnets, with the app security group:
   ```sh
   aws ecs run-task --cluster tijori-partner-<env> --launch-type FARGATE \
     --task-definition tijori-partner-<env>-relay \
     --network-configuration 'awsvpcConfiguration={subnets=[<private-subnet-ids>],securityGroups=[<app-sg>]}' \
     --overrides '{"containerOverrides":[{"name":"relay","command":["python","-m","app.tools.bootstrap_roles"]}]}'
   ```
   The bootstrap tool is still to be written; it is tracked in tasks.md §1.4 against T-017. It must read every role's password from its secret, then for each role run `CREATE ROLE ... LOGIN NOBYPASSRLS PASSWORD ...`, or `ALTER ROLE ... PASSWORD` if the role already exists. It must also create the `partner_rls_definer` role, grant it to `partner_migrator`, and apply the database and schema grants from `infra/local/init.sql`. Passwords must never be logged.
3. **Migrate.** Run `alembic upgrade head` as `partner_migrator`. This is the same one-off task with the command `["alembic","upgrade","head"]`, run before every deploy (design §4).
4. **Verify.** Connect as `partner_app` and check that:
   - `SELECT count(*) FROM partner_organisations` returns 0 without an organisation context;
   - `\du` shows no `BYPASSRLS` on any login role.

## Rotation

Change the password in Secrets Manager (a new secret version), re-run step 2 (it runs `ALTER ROLE`), then force a new deployment of the services. The old password stops working once the role is altered, so rotate during a deploy window.
