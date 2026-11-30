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
