# Database Reset & Fresh Bootstrap Guide

Use this step-by-step runbook whenever you accidentally run `docker compose down -v` (wiping Postgres/Redis volumes) or start from a brand-new empty database.

---

## Step 1: Confirm You Are on the Right Branch
`docker-compose.yml` bind-mounts your local folder (`./:/app`), so whichever branch is checked out is the exact code and migrations `skyknow_api` runs.

```bash
git branch --show-current
git status
```

Make sure you are on `knowlege` (or a branch that has merged `dev` with migrations `0003_public_permissions` through `0010_audit_logs_upgrade` and `swagger-ui-bundle` in `pyproject.toml`).

---

## Step 2: Start Docker Services Cleanly
*(Use `--no-build` unless `pyproject.toml` / `uv.lock` / `Dockerfile` changed — it is much faster.)*

```bash
docker compose up -d --no-build
```

If this is your first time or dependencies changed:
```bash
make dev
```

Verify containers are running and healthy:
```bash
docker compose ps
```

> **Tip:** To stop containers safely **without** losing database data, use `docker compose down` (no `-v` flag). Only `-v` deletes Postgres and Redis volumes.

---

## Step 3: Run Global Migrations **First**, Then Tenant Migrations
Order matters! `0010_audit_logs_upgrade` grants `audit:read` to tenant `admin` roles only if `public.permissions` already contains `audit:read`.

```bash
# 1. Global migrations (public schema: platform_admins, permissions, pgvector, audit:read)
docker compose exec api alembic upgrade head

# 2. Seed Platform Super-Super Admin
make seed-super-super-admin
```

*(Note: `skyknow_migration` normally runs these automatically on startup, but running them manually guarantees the `public` schema is completely initialized and seeded before provisioning tenants.)*

Verify `public.permissions` has all **12** permissions:
```bash
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT code FROM public.permissions ORDER BY code;"'
```

Expected codes:
`article:create`, `article:delete`, `article:edit`, `article:publish`, `article:read`, `article:review`, `audit:read`, `category:manage`, `idp:manage`, `org_unit:manage`, `role:manage`, `user:manage`.

---

## Step 4: Provision a Tenant (e.g., `cbe`)
1. Open Swagger UI at `http://localhost:8000/docs` (self-hosted, no CDN required).
2. Log in as Platform Admin via **`POST /api/v1/platform-admin/login`** (using the credentials from `.env` used by `seed_super_super_admin`).
3. Click **Authorize** and paste the `access_token`.
4. Provision the tenant via **`POST /api/v1/platform-admin/tenants`** (example: `subdomain: "cbe"`, `name: "Commercial Bank Of Ethiopia"`, plus admin email/name/password).
5. *(Optional)* Upload tenant logo via **`POST /api/v1/platform-admin/tenants/cbe/logo`**.

---

## Step 5: Run Tenant Migrations & Verify Admin Permissions
Always run tenant migrations **after** provisioning (so any existing or newly provisioned tenant schemas have all tables, including `role_permissions`, `article_versions`, `article_chunks`, `article_feedback`, and upgraded `audit_logs`):

```bash
make migrate-tenants
```

Verify the `admin` role in `tenant_cbe` has **all 12 permissions** (especially `audit:read`):
```bash
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT r.name, rp.permission_code FROM tenant_cbe.role_permissions rp JOIN tenant_cbe.roles r ON r.id = rp.role_id WHERE r.name::text = '\''admin'\'' ORDER BY rp.permission_code;"'
```

If `audit:read` is ever missing on an existing tenant (e.g., tenant migrations ran before global migrations):
```bash
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "INSERT INTO tenant_cbe.role_permissions (role_id, permission_code) SELECT r.id, '\''audit:read'\'' FROM tenant_cbe.roles r WHERE r.name::text = '\''admin'\'' ON CONFLICT DO NOTHING;"'
```

---

## Step 6: Seed CBE Unit Types & Organisation Units (Optional)
Run this idempotent SQL block to populate `Division`, `Department`, `Team`, and all 14 units under `Headquarters` (`hq`) in `tenant_cbe`:

```bash
docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
BEGIN;

SET LOCAL search_path TO tenant_cbe, public;

INSERT INTO unit_types (name, level, capabilities)
VALUES
  ('Division',   1, '{"domain_governance": true, "publish_department": true, "review_content": true, "consume_knowledge": true}'::jsonb),
  ('Department', 2, '{"author_content": true, "review_content": true, "publish_department": true, "consume_knowledge": true}'::jsonb),
  ('Team',       3, '{"author_content": true, "publish_local": true, "consume_knowledge": true}'::jsonb)
ON CONFLICT (name) DO UPDATE
  SET level = EXCLUDED.level,
      capabilities = EXCLUDED.capabilities;

INSERT INTO organisation_units (unit_type_id, parent_id, name, slug, path)
SELECT
  (SELECT id FROM unit_types WHERE name = 'Division'),
  (SELECT id FROM organisation_units WHERE path = 'hq'),
  v.name, v.slug, text2ltree('hq.' || v.slug)
FROM (VALUES
  ('Retail & Branch Banking', 'retail_branch_banking'),
  ('Digital Banking',         'digital_banking'),
  ('Credit & Risk',           'credit_risk'),
  ('Corporate Services',      'corporate_services')
) AS v(name, slug)
ON CONFLICT (path) DO NOTHING;

INSERT INTO organisation_units (unit_type_id, parent_id, name, slug, path)
SELECT
  (SELECT id FROM unit_types WHERE name = 'Department'),
  (SELECT id FROM organisation_units WHERE path = text2ltree(v.parent_path)),
  v.name, v.slug, text2ltree(v.parent_path || '.' || v.slug)
FROM (VALUES
  ('hq.retail_branch_banking', 'Branch Operations',         'branch_operations'),
  ('hq.retail_branch_banking', 'Retail Loans',              'retail_loans'),
  ('hq.digital_banking',       'Mobile & Internet Banking', 'mobile_internet_banking'),
  ('hq.digital_banking',       'Card & ATM Operations',     'card_atm_operations'),
  ('hq.credit_risk',           'Corporate Credit',          'corporate_credit'),
  ('hq.credit_risk',           'Compliance & Audit',        'compliance_audit'),
  ('hq.corporate_services',    'Human Resources',           'human_resources'),
  ('hq.corporate_services',    'IT & Infrastructure',       'it_infrastructure')
) AS v(parent_path, name, slug)
ON CONFLICT (path) DO NOTHING;

INSERT INTO organisation_units (unit_type_id, parent_id, name, slug, path)
SELECT
  (SELECT id FROM unit_types WHERE name = 'Team'),
  (SELECT id FROM organisation_units WHERE path = 'hq.retail_branch_banking.branch_operations'),
  v.name, v.slug, text2ltree('hq.retail_branch_banking.branch_operations.' || v.slug)
FROM (VALUES
  ('Teller & Cash Services', 'teller_cash_services'),
  ('Customer Onboarding',    'customer_onboarding')
) AS v(name, slug)
ON CONFLICT (path) DO NOTHING;

COMMIT;
SQL
```

---

## Step 7: Final Sanity Checks
- `GET http://localhost:8000/health` → `200 OK`
- `GET http://localhost:8000/docs` → Swagger UI loads cleanly (OpenAPI `3.0.3`, self-hosted)
- `GET http://localhost:8000/api/v1/auth/sso-providers` with `X-Tenant-Subdomain: cbe` → `200 OK`
- Log into the tenant portal as `cbe` admin and verify **Roles & Permissions**, **Organisation Units**, **Users**, **Knowledge Base**, and **Audit Logs** all load.

---

## Common Errors & Instant Fixes

| Error | Cause | Fix |
| --- | --- | --- |
| `404` on `/api/v1/auth/sso-providers` | `public.tenants` is empty (DB was wiped) | Provision tenant (`POST /api/v1/platform-admin/tenants`) |
| `relation "public.permissions" does not exist` | Global Alembic migrations didn't run | `docker compose exec api alembic upgrade head` |
| `relation "tenant_cbe.role_permissions" does not exist` | Tenant migrations didn't run | `make migrate-tenants` |
| `relation "article_feedback" does not exist` | Tenant migrations behind `0009` | `make migrate-tenants` |
| `403` on `/api/v1/admin/audit-logs` as admin | Tenant migrations ran before global migrations, so `audit:read` wasn't seeded | Run the `INSERT INTO tenant_cbe.role_permissions ... 'audit:read'` snippet in Step 5 |
| `404` on roles/permissions endpoints | Checked out on an older branch (e.g. `tenant`) | Switch to `knowlege` (or merge latest `dev`) |
| `ModuleNotFoundError: No module named 'swagger_ui_bundle'` | Running an older Docker image built before `swagger-ui-bundle` was added | `docker compose exec -T api uv pip install --python /opt/venv/bin/python swagger-ui-bundle==1.1.0 && docker compose restart api` (or rebuild image with `make dev`) |
| `UniqueViolationError: pg_type_typname_nsp_index` on `public.tenants` | One-time race when two requests hit an empty DB simultaneously | Harmless once `public.tenants` exists; run `alembic upgrade head` before opening the frontend |
| All containers suddenly show `unhealthy` & commands hang | `dockerd`/`containerd` stuck at high CPU (often with `lazydocker` polling) | Quit `lazydocker`, run `sudo systemctl restart docker containerd`, then `docker compose up -d --no-build` |

