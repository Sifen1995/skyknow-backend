from app.core.errors import ApplicationError


class TenantNotFoundError(ApplicationError):
    status_code = 404
    code = "tenant_not_found"


class TenantInactiveError(ApplicationError):
    status_code = 403
    code = "tenant_inactive"


class TenantAuthError(ApplicationError):
    status_code = 401
    code = "tenant_auth_error"


class TenantAuthenticationFailedError(TenantAuthError):
    status_code = 401
    code = "authentication_failed"


class TenantUserDisabledError(TenantAuthError):
    status_code = 403
    code = "user_disabled"


class TenantUserPendingError(TenantAuthError):
    status_code = 403
    code = "user_pending"


class TenantAdminAccessDeniedError(TenantAuthError):
    status_code = 403
    code = "admin_access_required"


class TenantRefreshTokenInvalidError(TenantAuthError):
    status_code = 401
    code = "refresh_token_invalid"


class OrganisationUnitError(ApplicationError):
    status_code = 400
    code = "organisation_unit_error"


class InvalidOrganisationUnitDataError(OrganisationUnitError):
    status_code = 422
    code = "invalid_organisation_unit_data"


class UnitTypeNotFoundError(OrganisationUnitError):
    status_code = 404
    code = "unit_type_not_found"


class UnitTypeAlreadyExistsError(OrganisationUnitError):
    status_code = 409
    code = "unit_type_already_exists"


class InvalidUnitTypeDataError(OrganisationUnitError):
    status_code = 422
    code = "invalid_unit_type_data"


class ParentOrganisationUnitNotFoundError(OrganisationUnitError):
    status_code = 404
    code = "parent_organisation_unit_not_found"


class OrganisationUnitNotFoundError(OrganisationUnitError):
    status_code = 404
    code = "organisation_unit_not_found"


class OrganisationUnitAlreadyExistsError(OrganisationUnitError):
    status_code = 409
    code = "organisation_unit_already_exists"


class OrganisationUnitHasChildrenError(OrganisationUnitError):
    status_code = 409
    code = "organisation_unit_has_children"


class OrganisationUnitHasUsersError(OrganisationUnitError):
    status_code = 409
    code = "organisation_unit_has_users"


class UnitTypeInUseError(OrganisationUnitError):
    status_code = 409
    code = "unit_type_in_use"


class InvalidHierarchyLevelError(OrganisationUnitError):
    status_code = 422
    code = "invalid_hierarchy_level"


class IdentityProviderError(ApplicationError):
    pass


class IdentityProviderAlreadyExistsError(IdentityProviderError):
    status_code = 409
    code = "identity_provider_already_exists"


class IdentityProviderNotFoundError(IdentityProviderError):
    status_code = 404
    code = "identity_provider_not_found"


class IdentityProviderInUseError(IdentityProviderError):
    status_code = 409
    code = "identity_provider_in_use"


class AutoLoginConflictError(IdentityProviderError):
    status_code = 409
    code = "auto_login_already_enabled"


class InvalidIdentityProviderDataError(IdentityProviderError):
    status_code = 422
    code = "invalid_identity_provider_data"


class OIDCCallbackError(IdentityProviderError):
    status_code = 401
    code = "oidc_authentication_failed"


class OIDCExchangeError(IdentityProviderError):
    status_code = 400
    code = "oidc_exchange_invalid"


class OnboardingAlreadyCompletedError(TenantAuthError):
    status_code = 403
    code = "onboarding_already_completed"


class SystemRoleNotFoundError(IdentityProviderError):
    status_code = 500
    code = "system_role_missing"


class RoleNotFoundError(TenantAuthError):
    status_code = 404
    code = "role_not_found"


class InvalidPermissionCodeError(ApplicationError):
    status_code = 400
    code = "invalid_permission_code"


class SystemAdminRoleProtectedError(TenantAuthError):
    status_code = 403
    code = "system_admin_role_protected"
