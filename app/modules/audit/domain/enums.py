from enum import StrEnum


class AuditStatus(StrEnum):
    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"


class ExportFormat(StrEnum):
    CSV = "csv"
    JSON = "json"
