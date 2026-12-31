import re
import uuid
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core.db import set_tenant_search_path, validate_schema_name
from app.core.security import hash_password
from app.modules.tenants.application.errors import TenantProvisioningFailedError
from app.modules.tenants.domain.repository import TenantSchemaProvisioner
from app.modules.tenants.infrastructure.ddl_templates import get_tenant_schema_ddl


def generate_schema_name(subdomain: str) -> str:
    clean = re.sub(r"[^a-z0-9]", "_", subdomain.lower()).strip("_")
    return f"tenant_{clean}"


class PostgresTenantSchemaProvisioner(TenantSchemaProvisioner):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def provision_schema(
        self,
        *,
        subdomain: str,
        admin_name: str,
        admin_email: str,
        temporary_password: str | None = None,
    ) -> UUID:
        schema_name = generate_schema_name(subdomain)

        try:
            # 1. Create the Schema
            safe_schema = validate_schema_name(schema_name)
            await self._session.execute(CreateSchema(safe_schema, if_not_exists=True))

            # 2. Execute multi-statement DDL via raw asyncpg driver connection
            conn = await self._session.connection()
            raw_conn = await conn.get_raw_connection()
            ddl_script = (
                f'SET search_path TO "{safe_schema}", public;\n'
                + get_tenant_schema_ddl()
            )
            driver_conn = raw_conn.driver_connection
            if driver_conn is None:
                raise TenantProvisioningFailedError(
                    "Failed to obtain raw database connection"
                )
            await driver_conn.execute(ddl_script)

            # Keep search path active for parameterised queries
            await set_tenant_search_path(self._session, safe_schema)

            # 3. Seed Default System Roles (viewer, author, reviewer, publisher, admin)
            default_roles = [
                ("viewer", "own_unit", "Read-Only Viewer"),
                ("author", "own_unit", "Content Author"),
                ("reviewer", "unit_and_below", "Content Reviewer"),
                ("publisher", "unit_and_below", "Content Publisher"),
                ("admin", "company", "Full Platform Administrator"),
            ]
            for role_name, role_scope, role_desc in default_roles:
                await self._session.execute(
                    text("""
                        INSERT INTO roles (id, name, scope, description, is_system)
                        VALUES (:id, :name, :scope, :description, true)
                        ON CONFLICT (name, scope) DO NOTHING
                    """),
                    {
                        "id": uuid.uuid4(),
                        "name": role_name,
                        "scope": role_scope,
                        "description": role_desc,
                    },
                )
            role_result = await self._session.execute(
                text("SELECT id FROM roles WHERE name = 'admin' AND scope = 'company'")
            )
            role_id = role_result.scalar_one()

            # 3b. Seed Default Role Permissions
            await self._session.execute(
                text("""
                    INSERT INTO role_permissions (role_id, permission_code)
                    SELECT r.id, v.permission_code
                    FROM roles r
                    JOIN (
                        VALUES
                            ('viewer', 'article:read'),
                            ('author', 'article:read'),
                            ('author', 'article:create'),
                            ('author', 'article:edit'),
                            ('reviewer', 'article:read'),
                            ('reviewer', 'article:review'),
                            ('publisher', 'article:read'),
                            ('publisher', 'article:publish'),
                            ('publisher', 'category:manage'),
                            ('admin', 'article:read'),
                            ('admin', 'article:create'),
                            ('admin', 'article:edit'),
                            ('admin', 'article:review'),
                            ('admin', 'article:publish'),
                            ('admin', 'article:delete'),
                            ('admin', 'category:manage'),
                            ('admin', 'user:manage'),
                            ('admin', 'org_unit:manage'),
                            ('admin', 'idp:manage'),
                            ('admin', 'role:manage'),
                            ('admin', 'audit:read')
                    ) AS v(role_name, permission_code)
                        ON r.name::text = v.role_name
                    JOIN public.permissions p
                        ON p.code = v.permission_code
                    ON CONFLICT (role_id, permission_code) DO NOTHING
                """)
            )

            # 4. Seed Unit Type: Headquarters
            unit_type_id = uuid.uuid4()
            await self._session.execute(
                text("""
                    INSERT INTO unit_types (id, name, level) 
                    VALUES (:id, 'Headquarters', 0)
                    ON CONFLICT (name) DO NOTHING
                """),
                {"id": unit_type_id},
            )
            unit_type_result = await self._session.execute(
                text("SELECT id FROM unit_types WHERE name = 'Headquarters'")
            )
            unit_type_id = unit_type_result.scalar_one()

            # 5. Seed Root Organisation Unit
            org_unit_id = uuid.uuid4()
            await self._session.execute(
                text("""
                    INSERT INTO organisation_units (id, unit_type_id, name, slug, path) 
                    VALUES (:id, :ut_id, 'Headquarters', 'hq', 'hq')
                    ON CONFLICT (path) DO NOTHING
                """),
                {"id": org_unit_id, "ut_id": unit_type_id},
            )
            org_unit_result = await self._session.execute(
                text("SELECT id FROM organisation_units WHERE path = 'hq'")
            )
            org_unit_id = org_unit_result.scalar_one()

            # 6. Create Initial Admin User in users table
            initial_status = "active" if temporary_password else "pending"
            admin_user_id = uuid.uuid4()
            await self._session.execute(
                text("""
                    INSERT INTO users (id, organisation_unit_id, role_id, name, email, status) 
                    VALUES (:id, :org_unit_id, :role_id, :name, :email, CAST(:status AS user_status_enum))
                    ON CONFLICT (email) DO UPDATE SET
                        role_id = EXCLUDED.role_id,
                        organisation_unit_id = EXCLUDED.organisation_unit_id,
                        name = EXCLUDED.name,
                        status = EXCLUDED.status,
                        updated_at = now()
                """),
                {
                    "id": admin_user_id,
                    "org_unit_id": org_unit_id,
                    "role_id": role_id,
                    "name": admin_name,
                    "email": admin_email,
                    "status": initial_status,
                },
            )
            admin_user_result = await self._session.execute(
                text("SELECT id FROM users WHERE email = :email"),
                {"email": admin_email},
            )
            raw_id = admin_user_result.scalar_one()
            admin_user_id = raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id))

            # 7. Seed Password Credentials in user_identities if provided
            if temporary_password:
                idp_id = uuid.uuid4()
                await self._session.execute(
                    text("""
                        INSERT INTO identity_providers (id, name, type, auto_login_enabled, is_active)
                        VALUES (:id, 'Local Authentication', 'standalone', false, true)
                        ON CONFLICT (name) DO NOTHING
                    """),
                    {"id": idp_id},
                )
                idp_result = await self._session.execute(
                    text(
                        "SELECT id FROM identity_providers WHERE name = 'Local Authentication'"
                    )
                )
                idp_id = idp_result.scalar_one()

                password_hash = hash_password(temporary_password)
                identity_id = uuid.uuid4()
                await self._session.execute(
                    text("""
                        INSERT INTO user_identities (id, user_id, identity_provider_id, provider_user_id, password_hash)
                        VALUES (:id, :user_id, :idp_id, :provider_user_id, :password_hash)
                        ON CONFLICT (identity_provider_id, provider_user_id) DO UPDATE SET
                            password_hash = EXCLUDED.password_hash
                    """),
                    {
                        "id": identity_id,
                        "user_id": admin_user_id,
                        "idp_id": idp_id,
                        "provider_user_id": admin_email,
                        "password_hash": password_hash,
                    },
                )

            return admin_user_id

        except Exception as exc:
            raise TenantProvisioningFailedError(
                f"Failed to provision tenant schema '{schema_name}': {exc}"
            ) from exc
        finally:
            await self._session.execute(text("SET search_path TO public"))

    async def drop_schema(self, *, subdomain: str) -> None:
        safe_schema = validate_schema_name(generate_schema_name(subdomain))
        await self._session.execute(text("SET search_path TO public"))
        await self._session.execute(
            DropSchema(safe_schema, cascade=True, if_exists=True)
        )
