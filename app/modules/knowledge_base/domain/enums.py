from enum import StrEnum


class ArticleStatus(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class ArticleVersionStatus(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    PUBLISHED = "published"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


class IngestionJobStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    READY_FOR_REVIEW = "ready_for_review"
    INDEXING = "indexing"
    PUBLISHED = "published"
    SKIPPED_DUPLICATE = "skipped_duplicate"
    FAILED = "failed"


class FeedbackReasonTag(StrEnum):
    OUTDATED = "outdated"
    UNCLEAR = "unclear"
    INCORRECT = "incorrect"
    MISSING_INFO = "missing_info"


class FeedbackStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"
