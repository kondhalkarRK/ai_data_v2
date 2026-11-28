"""Audited data-owner attestations, stored in existing application settings.

An attestation is administrative evidence, not a DQ score or an inference from
warehouse rows. Only a global Automotive fact_sales range is supported initially.
No user question, LLM output or regional user can certify a warehouse load.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.core.config import Industry
from app.core.exceptions import AuthorizationError
from app.core.exceptions import ValidationError as RequestValidationError
from app.models import AppSetting, Role
from app.schemas.common import ApiModel
from app.services.chat.analytical_plan_validation import CompletenessSource, scope_fingerprint
from app.services.chat.request_context import pack_fingerprint
from app.services.chat.request_contract import ContractModel
from app.services.governance.audit import record_admin_action

SETTING_KEY = "chat_load_completeness_automotive_fact_sales"


def now_utc():
    return datetime.now(UTC)


class CertifyLoadRequest(ApiModel):
    model_config = ConfigDict(extra="forbid")
    start: date
    end_exclusive: date
    evidence_ref: str = Field(min_length=3, max_length=500)
    valid_for_hours: int = Field(default=24, ge=1, le=168, strict=True)
    confirm_all_regions: Literal[True]


class LoadCertificate(ContractModel):
    version: Literal[1] = 1
    industry: Literal["automotive"] = "automotive"
    fact: Literal["fact_sales"] = "fact_sales"
    scope: Literal["all_regions"] = "all_regions"
    start: date
    end_exclusive: date
    revision: str
    semantic_version: str
    warehouse_fingerprint: str
    approved_by: str
    approved_at: datetime
    expires_at: datetime
    evidence_ref: str
    revoked: bool = False


def require_owner(actor, scope, industry):
    if actor.role != Role.ADMIN or not actor.is_active or not scope.unrestricted:
        raise AuthorizationError("An unrestricted administrator must certify dataset loads.")
    if industry != Industry.AUTOMOTIVE:
        raise RequestValidationError("Load certification currently supports Automotive only.")


def warehouse_fingerprint(settings):
    url = make_url(settings.automotive_database_url)
    # Bind approval to the configured target and reader, without persisting the
    # connection string or credentials. Password rotation need not alter coverage.
    identity = url.render_as_string(hide_password=True)
    return hashlib.sha256(identity.encode()).hexdigest()


async def certify(session, *, actor, scope, industry, pack, body, settings):
    require_owner(actor, scope, industry)
    now = now_utc()
    business_date = (now + timedelta(minutes=pack.model.query_policy.utc_offset_minutes)).date()
    if not body.start < body.end_exclusive <= business_date:
        raise ValueError("Certify a nonempty loaded interval ending no later than today (exclusive).")
    if not body.evidence_ref.strip():
        raise ValueError("Provide a data-owner or load-system evidence reference.")
    certificate = LoadCertificate(
        start=body.start, end_exclusive=body.end_exclusive,
        revision=str(uuid.uuid4()), semantic_version=pack_fingerprint(pack),
        warehouse_fingerprint=warehouse_fingerprint(settings),
        approved_by=str(actor.id), approved_at=now,
        expires_at=now + timedelta(hours=body.valid_for_hours),
        evidence_ref=body.evidence_ref.strip(),
    )
    row = await session.scalar(select(AppSetting).where(AppSetting.key == SETTING_KEY).with_for_update())
    if row is None:
        row = AppSetting(key=SETTING_KEY, value={}, updated_by=actor.id)
        session.add(row)
    row.value = certificate.model_dump(mode="json")
    row.updated_by = actor.id
    await record_admin_action(
        session, actor.id, "CERTIFIED_CHAT_LOAD",
        json.dumps(row.value, sort_keys=True),
    )
    return row.value


async def revoke(session, *, actor, scope, industry):
    require_owner(actor, scope, industry)
    row = await session.scalar(select(AppSetting).where(AppSetting.key == SETTING_KEY).with_for_update())
    if row:
        row.value = {**row.value, "revoked": True, "revision": str(uuid.uuid4())}
        row.updated_by = actor.id
    await record_admin_action(session, actor.id, "REVOKED_CHAT_LOAD", "Automotive fact_sales")


async def read_certificate(session):
    # Refresh on every read: another request may revoke/replace it while the LLM
    # is interpreting. Never reuse a process cache or identity-map copy.
    row = await session.get(AppSetting, SETTING_KEY, populate_existing=True)
    if not row:
        return None
    try:
        return LoadCertificate.model_validate_json(json.dumps(row.value))
    except (ValidationError, TypeError, ValueError):
        return None


async def approved_sources(session, principal, pack, settings):
    if principal.industry != Industry.AUTOMOTIVE:
        return ()
    certificate = await read_certificate(session)
    now = now_utc()
    business_date = (now + timedelta(minutes=pack.model.query_policy.utc_offset_minutes)).date()
    if (
        certificate is None or certificate.revoked
        or certificate.semantic_version != pack_fingerprint(pack)
        or certificate.warehouse_fingerprint != warehouse_fingerprint(settings)
        or not certificate.start < certificate.end_exclusive <= business_date
        or certificate.expires_at.tzinfo is None or certificate.approved_at.tzinfo is None
        or not certificate.approved_at <= now < certificate.expires_at
        or certificate.expires_at - certificate.approved_at > timedelta(hours=168)
        or not certificate.evidence_ref.strip() or not certificate.revision
    ):
        return ()
    # Global load evidence is valid for an authorized subset; it does not grant
    # access to any region. The evidence descriptor is bound to THIS principal.
    return (CompletenessSource(
        reference="admin_load:" + SETTING_KEY, kind="load_status",
        scope_fingerprint=scope_fingerprint(principal.binding),
        revision=certificate.revision, start=certificate.start,
        end_exclusive=certificate.end_exclusive, loaded_data_verified=True,
    ),)
