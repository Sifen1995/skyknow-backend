def get_tenant_schema_ddl() -> str:
    """
    DDL for tenant schemas in Schema-per-Tenant isolation.
    Contains:
      - Unit Types & Organization Units (with path GIST index and FK indexes)
      - Identity Providers (with unique auto-login index and type index)
      - Roles & System Role Enums
      - Users (with fillfactor=80, FK indexes, and unindexed last_login_at/updated_at for HOT updates)
      - User Identities (credentials & MFA)
      - Group Mappings
      - Refresh Tokens (with fillfactor=80, user_id index, and user_refresh_tokens view)
    """
    return """
    -- 1. Extensions & Enums
    CREATE EXTENSION IF NOT EXISTS ltree WITH SCHEMA public;
    CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public;
    CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

    DO $$ BEGIN
        CREATE TYPE idp_type_enum AS ENUM ('oidc', 'saml', 'ldap', 'standalone');
        CREATE TYPE user_status_enum AS ENUM ('pending', 'active', 'disabled');
        CREATE TYPE system_role_enum AS ENUM ('viewer', 'author', 'reviewer', 'publisher', 'admin');
        CREATE TYPE role_scope_enum AS ENUM ('own_unit', 'unit_and_below', 'company');
    EXCEPTION
        WHEN duplicate_object THEN null;
    END $$;

    -- 2. UNIT TYPES
    CREATE TABLE IF NOT EXISTS unit_types (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name VARCHAR(100) NOT NULL UNIQUE,
        level SMALLINT NOT NULL CHECK (level >= 0),
        capabilities JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    -- 3. ORGANISATION UNITS
    CREATE TABLE IF NOT EXISTS organisation_units (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        unit_type_id UUID NOT NULL REFERENCES unit_types(id) ON DELETE RESTRICT,
        parent_id UUID REFERENCES organisation_units(id) ON DELETE RESTRICT,
        name VARCHAR(150) NOT NULL,
        slug VARCHAR(64) NOT NULL CHECK (slug ~ '^[a-z0-9_]+$'),
        path LTREE NOT NULL UNIQUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (id != parent_id)
    );
    CREATE INDEX IF NOT EXISTS ix_org_units_path_gist ON organisation_units USING gist (path);
    CREATE INDEX IF NOT EXISTS ix_org_units_unit_type_id ON organisation_units (unit_type_id);
    CREATE INDEX IF NOT EXISTS ix_org_units_parent_id ON organisation_units (parent_id);

    -- 4. IDENTITY PROVIDERS
    CREATE TABLE IF NOT EXISTS identity_providers (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name VARCHAR(100) NOT NULL UNIQUE,
        type idp_type_enum NOT NULL,
        settings JSONB NOT NULL DEFAULT '{}'::jsonb,
        auto_login_enabled BOOLEAN NOT NULL DEFAULT false,
        enforce_sso BOOLEAN NOT NULL DEFAULT false,
        is_active BOOLEAN NOT NULL DEFAULT true,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (NOT (type = 'standalone' AND auto_login_enabled = true))
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ix_idp_one_autologin ON identity_providers (auto_login_enabled) 
    WHERE auto_login_enabled = true AND is_active = true;
    CREATE INDEX IF NOT EXISTS ix_identity_providers_type ON identity_providers (type);

    -- 5. ROLES & ROLE PERMISSIONS
    CREATE TABLE IF NOT EXISTS roles (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name system_role_enum NOT NULL,
        scope role_scope_enum NOT NULL DEFAULT 'unit_and_below',
        description VARCHAR(255),
        is_system BOOLEAN NOT NULL DEFAULT false,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (name, scope)
    );

    CREATE TABLE IF NOT EXISTS role_permissions (
        role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
        permission_code VARCHAR(100) NOT NULL REFERENCES public.permissions(code) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (role_id, permission_code)
    );

    -- 6. USERS
    -- fillfactor = 80 reserves 20% page headroom for in-place Heap-Only Tuple (HOT) updates.
    CREATE TABLE IF NOT EXISTS users (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        organisation_unit_id UUID REFERENCES organisation_units(id) ON DELETE RESTRICT,
        role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
        name VARCHAR(150) NOT NULL,
        email CITEXT NOT NULL UNIQUE,
        status user_status_enum NOT NULL DEFAULT 'active',
        onboarding_required BOOLEAN NOT NULL DEFAULT false,
        last_login_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    ) WITH (fillfactor = 80, autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_threshold = 50);

    -- Indexes on foreign keys and filtering columns:
    CREATE INDEX IF NOT EXISTS ix_users_org_unit_id ON users (organisation_unit_id);
    CREATE INDEX IF NOT EXISTS ix_users_role_id ON users (role_id);
    CREATE INDEX IF NOT EXISTS ix_users_status ON users (status);

    -- =========================================================================
    -- CRITICAL HOT UPDATE (HEAP-ONLY TUPLES) OPTIMIZATION:
    -- Frequently updated columns ('last_login_at' and 'updated_at') are
    -- intentionally NOT indexed. In PostgreSQL, an UPDATE cannot be a HOT update
    -- if any indexed column changes. By leaving 'last_login_at' and 'updated_at'
    -- unindexed and setting fillfactor = 80, login timestamps and touch updates
    -- remain within the same heap page, avoiding index write amplification and bloat.
    -- =========================================================================

    -- 7. USER IDENTITIES
    CREATE TABLE IF NOT EXISTS user_identities (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        identity_provider_id UUID NOT NULL REFERENCES identity_providers(id) ON DELETE RESTRICT,
        provider_user_id VARCHAR(255) NOT NULL,
        password_hash VARCHAR(255),
        mfa_secret VARCHAR(255),
        mfa_enabled BOOLEAN NOT NULL DEFAULT false,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (identity_provider_id, provider_user_id),
        UNIQUE (user_id, identity_provider_id)
    );
    CREATE INDEX IF NOT EXISTS ix_user_identities_user_id ON user_identities (user_id);
    CREATE INDEX IF NOT EXISTS ix_user_identities_identity_provider_id ON user_identities (identity_provider_id);

    -- 8. GROUP MAPPINGS
    CREATE TABLE IF NOT EXISTS group_mappings (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        identity_provider_id UUID NOT NULL REFERENCES identity_providers(id) ON DELETE CASCADE,
        external_group_key VARCHAR(255) NOT NULL,
        organisation_unit_id UUID REFERENCES organisation_units(id) ON DELETE CASCADE,
        role_id UUID REFERENCES roles(id) ON DELETE SET NULL,
        priority SMALLINT NOT NULL DEFAULT 100,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (identity_provider_id, external_group_key),
        CONSTRAINT chk_group_mappings_target_present CHECK (organisation_unit_id IS NOT NULL OR role_id IS NOT NULL)
    );
    CREATE INDEX IF NOT EXISTS ix_group_mappings_org_unit_id ON group_mappings (organisation_unit_id);
    CREATE INDEX IF NOT EXISTS ix_group_mappings_role_id ON group_mappings (role_id);

    -- 9. REFRESH TOKENS (Mirrors platform_admin_refresh_tokens column structure)
    CREATE TABLE IF NOT EXISTS refresh_tokens (
        family_id UUID PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        current_generation INTEGER NOT NULL DEFAULT 1,
        secret_hash VARCHAR(64) NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    ) WITH (fillfactor = 80, autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_threshold = 50);
    CREATE INDEX IF NOT EXISTS ix_refresh_tokens_user_id ON refresh_tokens (user_id);

    -- Alias view so queries referencing user_refresh_tokens also work
    CREATE OR REPLACE VIEW user_refresh_tokens AS SELECT * FROM refresh_tokens;

    -- 10. TENANT SCHEMA VERSION TRACKER
    -- Tracks applied schema migration scripts per tenant to ensure idempotent schema upgrades.
    CREATE TABLE IF NOT EXISTS schema_versions (
        version VARCHAR(100) PRIMARY KEY,
        description VARCHAR(255),
        applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    INSERT INTO schema_versions (version, description)
    VALUES ('0001_initial_schema', 'Initial tenant schema tables, indexes, and constraints')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0002_sso_jit_updates', 'Support SSO JIT onboarding, role-only group mappings, and enforce_sso flag')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0003_system_roles_viewer', 'Add is_system to roles and seed default system roles including viewer')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0004_role_permissions', 'Create role_permissions join table and seed default role permissions')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0005_categories_and_articles', 'Create categories and articles tables for knowledge base')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0006_article_versions_and_ingestion_jobs', 'Create article_versions and ingestion_jobs tables and alter articles')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0007_article_chunks', 'Create article_chunks table with vector(768) embeddings')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO schema_versions (version, description)
    VALUES ('0008_article_approval_workflow', 'Add approved/rejected statuses and reviewer tracking columns to articles and article_versions')
    ON CONFLICT (version) DO NOTHING;

    -- 11. KNOWLEDGE BASE: CATEGORIES & ARTICLES
    CREATE TABLE IF NOT EXISTS categories (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name VARCHAR(150) NOT NULL,
        slug VARCHAR(160) NOT NULL UNIQUE,
        description TEXT,
        parent_id UUID REFERENCES categories(id) ON DELETE SET NULL,
        organisation_unit_id UUID NOT NULL REFERENCES organisation_units(id) ON DELETE RESTRICT,
        created_by UUID REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (id != parent_id)
    );
    CREATE INDEX IF NOT EXISTS ix_categories_parent_id ON categories (parent_id);
    CREATE INDEX IF NOT EXISTS ix_categories_org_unit_id ON categories (organisation_unit_id);

    CREATE TABLE IF NOT EXISTS articles (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        title VARCHAR(255) NOT NULL,
        slug VARCHAR(260) NOT NULL UNIQUE,
        summary TEXT,
        content TEXT NOT NULL,
        category_id UUID NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
        organisation_unit_id UUID NOT NULL REFERENCES organisation_units(id) ON DELETE RESTRICT,
        author_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        status VARCHAR(30) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'approved', 'rejected', 'published', 'archived')),
        published_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_articles_category_id ON articles (category_id);
    CREATE INDEX IF NOT EXISTS ix_articles_org_unit_id ON articles (organisation_unit_id);
    CREATE INDEX IF NOT EXISTS ix_articles_author_id ON articles (author_id);
    CREATE INDEX IF NOT EXISTS ix_articles_status ON articles (status);

    CREATE TABLE IF NOT EXISTS article_versions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        article_id UUID NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL,
        title VARCHAR(255) NOT NULL,
        summary TEXT,
        content TEXT NOT NULL,
        content_hash VARCHAR(64) NOT NULL,
        status VARCHAR(30) NOT NULL DEFAULT 'draft'
            CHECK (status IN ('draft', 'in_review', 'approved', 'published', 'superseded', 'rejected')),
        change_note TEXT,
        created_by UUID NOT NULL REFERENCES users(id),
        reviewed_by UUID REFERENCES users(id),
        reviewed_at TIMESTAMPTZ,
        review_note TEXT,
        published_by UUID REFERENCES users(id),
        published_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (article_id, version_number)
    );
    CREATE INDEX IF NOT EXISTS idx_article_versions_article_id ON article_versions(article_id);
    CREATE INDEX IF NOT EXISTS idx_article_versions_status ON article_versions(status);

    ALTER TABLE articles
        ADD COLUMN IF NOT EXISTS published_version_id UUID
            REFERENCES article_versions(id) ON DELETE SET NULL,
        ADD COLUMN IF NOT EXISTS source_file_hash VARCHAR(64);
    CREATE INDEX IF NOT EXISTS idx_articles_published_version_id ON articles(published_version_id);
    CREATE INDEX IF NOT EXISTS idx_articles_source_file_hash ON articles(source_file_hash);

    CREATE TABLE IF NOT EXISTS ingestion_jobs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        batch_id UUID NOT NULL,
        article_id UUID REFERENCES articles(id) ON DELETE SET NULL,
        article_version_id UUID REFERENCES article_versions(id) ON DELETE SET NULL,
        filename VARCHAR(255) NOT NULL,
        relative_path TEXT,
        file_hash VARCHAR(64) NOT NULL,
        resolved_org_unit_id UUID REFERENCES organisation_units(id) ON DELETE SET NULL,
        resolved_category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
        classification_source VARCHAR(30)
            CHECK (classification_source IN ('folder_path', 'llm', 'fallback', 'manual')),
        classification_confidence NUMERIC(3, 2)
            CHECK (classification_confidence >= 0.00 AND classification_confidence <= 1.00),
        status VARCHAR(30) NOT NULL DEFAULT 'pending'
            CHECK (status IN (
                'pending',
                'processing',
                'ready_for_review',
                'indexing',
                'published',
                'skipped_duplicate',
                'failed'
            )),
        chunk_count INTEGER NOT NULL DEFAULT 0,
        error_message TEXT,
        uploaded_by UUID NOT NULL REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_batch_id ON ingestion_jobs(batch_id);
    CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_status ON ingestion_jobs(status);
    CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_file_hash ON ingestion_jobs(file_hash);
    CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_article_id ON ingestion_jobs(article_id);

    CREATE TABLE IF NOT EXISTS article_chunks (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        article_id UUID NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
        article_version_id UUID NOT NULL REFERENCES article_versions(id) ON DELETE CASCADE,
        chunk_index INTEGER NOT NULL,
        content TEXT NOT NULL,
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        embedding vector(768) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (article_version_id, chunk_index)
    );
    CREATE INDEX IF NOT EXISTS idx_article_chunks_article_id ON article_chunks(article_id);
    CREATE INDEX IF NOT EXISTS idx_article_chunks_version_id ON article_chunks(article_version_id);
    CREATE INDEX IF NOT EXISTS idx_article_chunks_embedding_hnsw ON article_chunks USING hnsw (embedding vector_cosine_ops);

    CREATE TABLE IF NOT EXISTS article_feedback (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        article_id UUID NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
        article_version_id UUID NOT NULL REFERENCES article_versions(id) ON DELETE CASCADE,
        submitted_by UUID NOT NULL REFERENCES users(id),
        is_helpful BOOLEAN NOT NULL,
        reason_tag VARCHAR(30)
            CHECK (reason_tag IN ('outdated', 'unclear', 'incorrect', 'missing_info')),
        comment TEXT,
        status VARCHAR(20) NOT NULL DEFAULT 'open'
            CHECK (status IN ('open', 'resolved', 'dismissed')),
        resolved_by UUID REFERENCES users(id),
        resolved_in_version_id UUID REFERENCES article_versions(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        resolved_at TIMESTAMPTZ
    );
    CREATE INDEX IF NOT EXISTS idx_article_feedback_article_id ON article_feedback(article_id);
    CREATE INDEX IF NOT EXISTS idx_article_feedback_version_id ON article_feedback(article_version_id);
    CREATE INDEX IF NOT EXISTS idx_article_feedback_status ON article_feedback(status);
    CREATE INDEX IF NOT EXISTS idx_article_feedback_submitted_by ON article_feedback(submitted_by);
    CREATE UNIQUE INDEX IF NOT EXISTS uq_article_feedback_open_per_user
        ON article_feedback (article_id, submitted_by)
        WHERE status = 'open';

    CREATE TABLE IF NOT EXISTS user_invitations (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash VARCHAR(64) NOT NULL UNIQUE,
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ,
        revoked_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_user_invitations_user_id ON user_invitations (user_id);
    CREATE UNIQUE INDEX IF NOT EXISTS ix_user_invitations_token_hash ON user_invitations (token_hash);

    -- 11. AUDIT LOGS
    CREATE TABLE IF NOT EXISTS audit_logs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_admin_id UUID,
        actor_id UUID,
        actor_email VARCHAR(255),
        actor_role VARCHAR(100),
        action VARCHAR(100) NOT NULL,
        target_type VARCHAR(100),
        target_id UUID,
        resource_type VARCHAR(64) NOT NULL DEFAULT 'unknown',
        resource_id UUID,
        organisation_unit_id UUID,
        status VARCHAR(20) NOT NULL DEFAULT 'success'
            CHECK (status IN ('success', 'denied', 'failure')),
        ip_address VARCHAR(64),
        user_agent TEXT,
        request_id VARCHAR(64),
        metadata JSONB DEFAULT '{}'::jsonb,
        details JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_audit_logs_tenant_admin_id ON audit_logs (tenant_admin_id);
    CREATE INDEX IF NOT EXISTS ix_audit_logs_action ON audit_logs (action);
    CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at_desc ON audit_logs (created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_audit_logs_action_created_at ON audit_logs (action, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_audit_logs_resource_created_at ON audit_logs (resource_type, resource_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_audit_logs_actor_created_at ON audit_logs (actor_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_audit_logs_org_unit_created_at ON audit_logs (organisation_unit_id, created_at DESC);

    -- 12. MIGRATION HISTORY
    CREATE TABLE IF NOT EXISTS migration_history (
        version VARCHAR(100) PRIMARY KEY,
        applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    INSERT INTO migration_history (version)
    VALUES ('001_create_audit_logs')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0002_sso_jit_updates')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0003_system_roles_viewer')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0004_role_permissions')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0005_categories_and_articles')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0006_article_versions_and_ingestion_jobs')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0007_article_chunks')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0008_article_approval_workflow')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0009_article_feedback')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0010_audit_logs_upgrade')
    ON CONFLICT (version) DO NOTHING;

    INSERT INTO migration_history (version)
    VALUES ('0011_user_invitations')
    ON CONFLICT (version) DO NOTHING;
    """
