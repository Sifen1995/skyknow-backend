from collections.abc import Callable
from collections.abc import Set as AbstractSet
from typing import Annotated, Any, Protocol
from uuid import UUID

from fastapi import Depends, HTTPException, status


class RBACUser(Protocol):
    """Minimal user context required by RBAC permission and scope guards."""

    role_name: str
    organisation_unit_id: UUID | None
    onboarding_required: bool
    permissions: AbstractSet[str]


class OrgUnitScopeChecker(Protocol):
    """Port for resolving accessible org-unit subtrees and unit-type capabilities."""

    async def get_accessible_org_unit_ids(
        self, role_name: str, user_org_unit_id: UUID | None
    ) -> set[UUID] | None: ...

    async def check_unit_type_capability(
        self, target_org_unit_id: UUID, required_capability: str
    ) -> bool: ...


def build_require_permission(
    get_user_dep: Callable[..., Any],
) -> Callable[[Any], Any]:
    """Create a FastAPI dependency factory `require_permission(required)`."""

    def require_permission(required: Any) -> Any:
        required_code = required.value if hasattr(required, "value") else str(required)

        async def _dependency(
            current_user: Annotated[RBACUser, Depends(get_user_dep)],
        ) -> RBACUser:
            if current_user.onboarding_required:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Complete department onboarding before accessing this resource.",
                )
            if required_code not in current_user.permissions:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Missing required permission: {required_code}",
                )
            return current_user

        return _dependency

    return require_permission


async def assert_org_unit_access(
    scope_checker: OrgUnitScopeChecker,
    current_user: RBACUser,
    target_org_unit_id: UUID,
    required_capability: str | None = None,
) -> None:
    """Enforce org-unit tree scope and optional unit-type capability ceiling."""
    allowed_ids = await scope_checker.get_accessible_org_unit_ids(
        current_user.role_name,
        current_user.organisation_unit_id,
    )
    if allowed_ids is not None and target_org_unit_id not in allowed_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this organisation unit.",
        )

    if required_capability is not None:
        has_cap = await scope_checker.check_unit_type_capability(
            target_org_unit_id, required_capability
        )
        if not has_cap:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Target organisation unit lacks required capability '{required_capability}'."
                ),
            )
