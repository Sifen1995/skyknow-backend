from enum import StrEnum


class UserStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DISABLED = "disabled"


class SystemRole(StrEnum):
    VIEWER = "viewer"
    ADMIN = "admin"
    AUTHOR = "author"
    REVIEWER = "reviewer"
    PUBLISHER = "publisher"


class RoleScope(StrEnum):
    COMPANY = "company"
    UNIT_AND_BELOW = "unit_and_below"
    OWN_UNIT = "own_unit"


class IdPType(StrEnum):
    STANDALONE = "standalone"
    OIDC = "oidc"
    SAML = "saml"
    LDAP = "ldap"


class AuditAction(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    LOGIN = "LOGIN"
    LOGOUT = "LOGOUT"


class AuditTargetType(StrEnum):
    ORGANISATION_UNIT = "ORGANISATION_UNIT"
    USER = "USER"
    ROLE = "ROLE"
    IDENTITY_PROVIDER = "IDENTITY_PROVIDER"
    UNIT_TYPE = "UNIT_TYPE"
