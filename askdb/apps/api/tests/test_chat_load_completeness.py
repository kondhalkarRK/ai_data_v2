"""Owner approval and source lifecycle on real app persistence, no live warehouse."""
# ruff: noqa: F811

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.api import deps
from app.core.config import Industry
from app.models import AdminAudit, AppSetting, Role
from app.services.chat import load_completeness as loads
from app.services.chat.request_context import RequestPrincipal
from app.services.security.region_scope import RegionScope
from tests.test_chat_request_preview import preview_api  # noqa: F401

NOW = datetime(2026, 11, 27, 12, tzinfo=UTC)
PATH = "/api/v1/admin/chat/load-completeness"
BODY = {
    "start": "2025-10-01", "endExclusive": "2026-11-01",
    "evidenceRef": "Approved fixture load reconciliation ticket QA-1",
    "validForHours": 24, "confirmAllRegions": True,
}


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch, preview_api):
    monkeypatch.setattr(loads, "now_utc", lambda: NOW)
    preview_api.client.cookies.set("nql_csrf", "test-load-csrf")
    preview_api.client.headers["x-csrf-token"] = "test-load-csrf"


async def get_sources(e, scope=None):
    scope = scope or RegionScope.all_regions(e.user)
    semantic = e.app.dependency_overrides[deps.get_semantic_service]()
    pack = await semantic.get_pack(Industry.AUTOMOTIVE)
    principal = RequestPrincipal(e.user.id, scope, Industry.AUTOMOTIVE)
    return await loads.approved_sources(e.session, principal, pack, e.settings)


async def test_owner_publish_read_revoke_is_audited_and_scoped(preview_api):
    e = preview_api
    assert not await get_sources(e)
    result = await e.client.put(PATH, json=BODY)
    assert result.status_code == 200, result.text
    certificate = result.json()["certificate"]
    assert certificate["approved_by"] == str(e.user.id)
    sources = await get_sources(e)
    assert len(sources) == 1 and sources[0].loaded_data_verified
    assert sources[0].revision == certificate["revision"]
    regional = await get_sources(e, RegionScope(False, ("West",), e.user.id))
    assert regional[0].scope_fingerprint != sources[0].scope_fingerprint
    assert regional[0].start == sources[0].start  # Metadata is not a permission grant.
    assert (await e.client.get(PATH)).json()["active"]
    result = await e.client.delete(PATH)
    assert result.status_code == 200 and not await get_sources(e)
    events = (await e.session.scalars(select(AdminAudit))).all()
    assert {event.action for event in events} >= {"CERTIFIED_CHAT_LOAD", "REVOKED_CHAT_LOAD"}
    e.forbidden.assert_not_called()
    e.llm.assert_not_called()


@pytest.mark.parametrize("role,restricted", [(Role.USER, False), (Role.ADMIN, True)])
@pytest.mark.parametrize("method", ["get", "put", "delete"])
async def test_nonowners_cannot_read_publish_or_revoke(preview_api, role, restricted, method):
    e = preview_api
    e.user.role = role
    if restricted:
        e.app.dependency_overrides[deps.get_region_scope] = lambda: RegionScope(
            False, ("West",), e.user.id
        )
    response = await getattr(e.client, method)(PATH, **({"json": BODY} if method == "put" else {}))
    assert response.status_code == 403
    assert not await e.session.get(AppSetting, loads.SETTING_KEY)


@pytest.mark.parametrize("update", [
    {"start": "2026-11-01", "endExclusive": "2026-10-01"},
    {"endExclusive": "2027-01-01"}, {"validForHours": 169},
    {"confirmAllRegions": False}, {"evidenceRef": "   "},
    {"loaded_data_verified": True},
])
async def test_invalid_or_self_certifying_payloads_rejected(preview_api, update):
    e = preview_api
    response = await e.client.put(PATH, json=BODY | update)
    assert response.status_code in {400, 422}
    assert not await e.session.get(AppSetting, loads.SETTING_KEY)


@pytest.mark.parametrize(
    "change", ["expiry", "revoked", "semantic", "warehouse", "corrupt", "future"]
)
async def test_stale_evidence_fails_closed_without_cached_approval(
    preview_api, monkeypatch, change
):
    e = preview_api
    assert (await e.client.put(PATH, json=BODY)).status_code == 200
    original = await get_sources(e)
    row = await e.session.get(AppSetting, loads.SETTING_KEY)
    if change == "expiry":
        monkeypatch.setattr(loads, "now_utc", lambda: NOW + timedelta(hours=25))
    else:
        key, value = {
            "revoked": ("revoked", True), "semantic": ("semantic_version", "changed"),
            "warehouse": ("warehouse_fingerprint", "other-database"),
            "corrupt": ("start", "not-a-date"), "future": ("end_exclusive", "2027-01-01"),
        }[change]
        row.value = row.value | {key: value}
        await e.session.flush()
    assert original and not await get_sources(e)


async def test_replacement_rotates_revision_even_if_dates_unchanged(preview_api):
    e = preview_api
    await e.client.put(PATH, json=BODY)
    first = await get_sources(e)
    await e.client.put(PATH, json=BODY)
    second = await get_sources(e)
    assert first != second
    assert replace(first[0], revision=second[0].revision) == second[0]


async def test_cookie_mutation_still_requires_csrf(preview_api):
    e = preview_api
    del e.client.headers["x-csrf-token"]
    result = await e.client.put(PATH, json=BODY)
    assert result.status_code == 403 and "csrf" in result.text.lower()
    assert not await e.session.get(AppSetting, loads.SETTING_KEY)
