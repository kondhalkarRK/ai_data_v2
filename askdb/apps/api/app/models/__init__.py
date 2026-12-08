"""ORM models for the application database (``askdb_app``).

Importing this package registers every table on ``Base.metadata``, which is what Alembic
autogenerate reads. New model modules must be imported here.
"""

from app.models.activity import Conversation, LlmUsage, QueryHistory, SavedAnalysis, SavedQuestion
from app.models.analytics_workspace import AnalyticsWorkspace
from app.models.askwiz import AutoDashboard
from app.models.audit import AuthAuditEvent
from app.models.base import Base
from app.models.bi_report import BiReportRecord
from app.models.catalog import CatalogChange, CatalogColumn, CatalogRefresh, CatalogValue
from app.models.chat_rating import ChatRating
from app.models.enums import AuthEventType, ExecutionMode, Role
from app.models.governance import AdminAudit, AppSetting, LoginAudit
from app.models.knowledge import (
    KnowledgeAclPrincipal,
    KnowledgeDocument,
    KnowledgeDocumentAcl,
    KnowledgeDocumentChunk,
    KnowledgeDocumentStatus,
    KnowledgeIngestJob,
    KnowledgeJobStatus,
    KnowledgeJobType,
    KnowledgeVisibility,
)
from app.models.refresh_token import RefreshToken
from app.models.region_access import UserRegionAccess
from app.models.reliability import DqRuleRun, DqRuleSetting, DqScoreSnapshot
from app.models.report_schedule import ReportDelivery, ReportSchedule
from app.models.user import User

__all__ = [
    "AdminAudit",
    "AnalyticsWorkspace",
    "AppSetting",
    "AuthAuditEvent",
    "AuthEventType",
    "AutoDashboard",
    "Base",
    "BiReportRecord",
    "CatalogChange",
    "CatalogColumn",
    "CatalogRefresh",
    "CatalogValue",
    "ChatRating",
    "Conversation",
    "DqRuleRun",
    "DqRuleSetting",
    "DqScoreSnapshot",
    "ExecutionMode",
    "KnowledgeAclPrincipal",
    "KnowledgeDocument",
    "KnowledgeDocumentAcl",
    "KnowledgeDocumentChunk",
    "KnowledgeDocumentStatus",
    "KnowledgeIngestJob",
    "KnowledgeJobStatus",
    "KnowledgeJobType",
    "KnowledgeVisibility",
    "LlmUsage",
    "LoginAudit",
    "QueryHistory",
    "RefreshToken",
    "ReportDelivery",
    "ReportSchedule",
    "Role",
    "SavedAnalysis",
    "SavedQuestion",
    "User",
    "UserRegionAccess",
]
