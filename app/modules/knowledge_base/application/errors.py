class KnowledgeBaseError(Exception):
    """Base application error for the knowledge_base module."""


class NotFoundError(KnowledgeBaseError):
    """Raised when a requested category, article, version, org unit, or job is missing."""


class ConflictError(KnowledgeBaseError):
    """Raised on duplicate slugs/names, invalid state transitions, or linked resources."""


class ForbiddenError(KnowledgeBaseError):
    """Raised when the caller lacks org-unit tree scope or role visibility."""


class BadRequestError(KnowledgeBaseError):
    """Raised on invalid input relationships (e.g., category/org-unit mismatch)."""
