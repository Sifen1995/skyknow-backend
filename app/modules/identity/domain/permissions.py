from enum import StrEnum


class Permission(StrEnum):
    """Fine-grained RBAC permissions across Knowledge Base and Tenant Admin actions."""

    # Knowledge Base
    ARTICLE_READ = "article:read"
    ARTICLE_CREATE = "article:create"
    ARTICLE_EDIT = "article:edit"
    ARTICLE_REVIEW = "article:review"
    ARTICLE_PUBLISH = "article:publish"
    ARTICLE_DELETE = "article:delete"
    CATEGORY_MANAGE = "category:manage"

    # Tenant Admin
    USER_MANAGE = "user:manage"
    ORG_UNIT_MANAGE = "org_unit:manage"
    IDP_MANAGE = "idp:manage"
    ROLE_MANAGE = "role:manage"
    AUDIT_READ = "audit:read"


ROLE_PERMISSIONS: dict[str, set[Permission]] = {
    "viewer": {Permission.ARTICLE_READ},
    "author": {
        Permission.ARTICLE_READ,
        Permission.ARTICLE_CREATE,
        Permission.ARTICLE_EDIT,
    },
    "reviewer": {
        Permission.ARTICLE_READ,
        Permission.ARTICLE_REVIEW,
    },
    "publisher": {
        Permission.ARTICLE_READ,
        Permission.ARTICLE_PUBLISH,
        Permission.CATEGORY_MANAGE,
    },
    "admin": set(Permission),
}
