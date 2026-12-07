"""
Tenant Schema Migration: 0002_sso_jit_updates
Prepares existing tenant tables for OIDC/SAML SSO and Just-In-Time (JIT) provisioning.
"""

from sqlalchemy import text

VERSION = "0002_sso_jit_updates"
DESCRIPTION = (
    "Support SSO JIT onboarding, role-only group mappings, and enforce_sso flag"
)

STATEMENTS = [
    # 1. Allow JIT-provisioned SSO users to complete first-login department selection
    "ALTER TABLE users ALTER COLUMN organisation_unit_id DROP NOT NULL",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_required BOOLEAN NOT NULL DEFAULT false",
    # 2. Allow role-only IdP group mappings (must map to at least an org unit OR a role)
    "ALTER TABLE group_mappings ALTER COLUMN organisation_unit_id DROP NOT NULL",
    """DO $$ BEGIN
        ALTER TABLE group_mappings
            ADD CONSTRAINT chk_group_mappings_target_present
            CHECK (organisation_unit_id IS NOT NULL OR role_id IS NOT NULL);
    EXCEPTION
        WHEN duplicate_object THEN null;
    END $$;""",
    # 3. Add enforce_sso and updated_at to identity_providers
    """ALTER TABLE identity_providers
        ADD COLUMN IF NOT EXISTS enforce_sso BOOLEAN NOT NULL DEFAULT false,
        ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()""",
    # 4. Record migration version
    """INSERT INTO schema_versions (version, description)
    VALUES ('0002_sso_jit_updates', 'Support SSO JIT onboarding, role-only group mappings, and enforce_sso flag')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """
    Execute against a tenant-scoped async connection (SQLAlchemy AsyncSession)
    whose search_path is already set to the target tenant schema.
    """
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
