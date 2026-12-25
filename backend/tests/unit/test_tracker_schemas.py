"""Unit tests for strict tracker request schemas and input limits."""

from __future__ import annotations

from datetime import UTC, time
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.v1.tracker import (
    DeadlineCreate,
    DeadlineResponse,
    DeadlineUpdate,
    DocumentCreate,
    DocumentInlineCreate,
    DocumentUpdate,
    OpportunityCreate,
    OpportunityUpdate,
)


def test_opportunity_create_trims_normalises_and_dedupes_tags() -> None:
    payload = OpportunityCreate(
        title="  MSc Data Science  ",
        organisation="  Example University  ",
        type="  ",
        tags=["  priority  ", "priority", "eu"],
        notes="  ",
        source_url="  https://example.test/apply  ",
    )
    assert payload.title == "MSc Data Science"
    assert payload.organisation == "Example University"
    assert payload.type is None
    assert payload.tags == ["priority", "eu"]
    assert payload.notes is None
    assert payload.source_url == "https://example.test/apply"
    assert payload.status == "interested"


def test_opportunity_update_only_includes_explicit_fields_and_allows_clearing_optional() -> None:
    update = OpportunityUpdate(title="New", notes=None)
    assert update.model_dump(exclude_unset=True) == {"title": "New", "notes": None}


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (OpportunityCreate, {"title": "x", "user_id": str(uuid4())}),
        (OpportunityCreate, {"title": "x", "id": str(uuid4())}),
        (OpportunityCreate, {"title": "x", "archived_at": "2031-01-01T00:00:00Z"}),
        (OpportunityUpdate, {"user_id": str(uuid4())}),
        (OpportunityUpdate, {"unknown": "value"}),
        (
            DeadlineCreate,
            {
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "user_id": "x",
            },
        ),
        (
            DeadlineCreate,
            {
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "opportunity_id": str(uuid4()),
            },
        ),
        (
            DeadlineCreate,
            {
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "utc_instant": "2031-12-27T00:00:00Z",
            },
        ),
        (DeadlineUpdate, {"utc_instant": "2031-12-27T00:00:00Z"}),
        (DeadlineUpdate, {"user_id": str(uuid4())}),
    ],
)
def test_unknown_and_ownership_fields_are_rejected(
    model: type[OpportunityCreate]
    | type[OpportunityUpdate]
    | type[DeadlineCreate]
    | type[DeadlineUpdate],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        model(**payload)  # type: ignore[arg-type]
    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (OpportunityUpdate, {"title": None}),
        (OpportunityUpdate, {"status": None}),
        (OpportunityUpdate, {"tags": None}),
        (DeadlineUpdate, {"kind": None}),
        (DeadlineUpdate, {"local_month": None}),
        (DeadlineUpdate, {"local_day": None}),
        (DeadlineUpdate, {"state": None}),
    ],
)
def test_update_rejects_explicit_null_for_required_fields(
    model: type[OpportunityUpdate] | type[DeadlineUpdate],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError, match="cannot be null"):
        model(**payload)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (OpportunityCreate, {"title": ""}),
        (OpportunityCreate, {"title": "x" * 301}),
        (OpportunityCreate, {"title": "x", "organisation": "x" * 301}),
        (OpportunityCreate, {"title": "x", "type": "x" * 101}),
        (OpportunityCreate, {"title": "x", "notes": "x" * 10_001}),
        (OpportunityCreate, {"title": "x", "source_url": "x" * 2_049}),
        (OpportunityCreate, {"title": "x", "tags": ["x"] * 26}),
        (OpportunityCreate, {"title": "x", "tags": ["x" * 51]}),
        (OpportunityCreate, {"title": "x", "tags": [""]}),
        (OpportunityCreate, {"title": "x", "status": "pending"}),
        (
            DeadlineCreate,
            {"kind": "other", "local_year": 2031, "local_month": 12, "local_day": 27},
        ),
        (
            DeadlineCreate,
            {"kind": "final", "local_year": 0, "local_month": 12, "local_day": 27},
        ),
        (
            DeadlineCreate,
            {"kind": "final", "local_year": 10_000, "local_month": 12, "local_day": 27},
        ),
        (
            DeadlineCreate,
            {"kind": "final", "local_year": 2031, "local_month": 13, "local_day": 1},
        ),
        (
            DeadlineCreate,
            {"kind": "final", "local_year": 2031, "local_month": 1, "local_day": 32},
        ),
        (
            DeadlineCreate,
            {
                "kind": "final",
                "local_year": 2031,
                "local_month": 1,
                "local_day": 1,
                "time_zone": "x" * 65,
            },
        ),
        (
            DeadlineCreate,
            {
                "kind": "final",
                "local_year": 2031,
                "local_month": 1,
                "local_day": 1,
                "source_snippet": "x" * 4_001,
            },
        ),
    ],
)
def test_input_lengths_and_enum_values_are_limited(
    model: type[OpportunityCreate] | type[DeadlineCreate],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        model(**payload)  # type: ignore[arg-type]


def test_deadline_local_time_rejects_utc_offset() -> None:
    with pytest.raises(ValidationError, match="must not include a UTC offset"):
        DeadlineCreate(
            kind="final",
            local_year=2031,
            local_month=12,
            local_day=27,
            local_time="12:00:00Z",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError, match="must not include a UTC offset"):
        DeadlineUpdate(local_time=time(12, 0, tzinfo=UTC))


def test_deadline_update_blank_zone_and_null_local_year_are_explicit_clears() -> None:
    update = DeadlineUpdate(local_year=None, time_zone="   ", local_time=None)
    assert update.model_dump(exclude_unset=True) == {
        "local_year": None,
        "time_zone": None,
        "local_time": None,
    }


def test_deadline_response_computed_flag_for_anywhere_on_earth() -> None:
    values = {
        "id": uuid4(),
        "opportunity_id": uuid4(),
        "kind": "final",
        "local_year": 2031,
        "local_month": 12,
        "local_day": 27,
        "local_time": None,
        "time_zone": None,
        "utc_instant": None,
        "state": "suggested",
        "source_snippet": None,
        "created_at": "2031-01-01T00:00:00Z",
        "updated_at": "2031-01-01T00:00:00Z",
    }
    aoe = DeadlineResponse.model_validate({**values, "time_zone": "Etc/GMT+12"})
    london = DeadlineResponse.model_validate({**values, "time_zone": "Europe/London"})
    assert aoe.requires_time_zone_confirmation is True
    assert london.requires_time_zone_confirmation is False


def test_opportunity_create_accepts_nested_deadlines_and_documents() -> None:
    payload = OpportunityCreate(
        title="MSc",
        deadlines=[
            {
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "time_zone": "Europe/London",
                "state": "confirmed",
            }
        ],
        documents=[
            {
                "name": "  Transcript  ",
                "required": True,
                "is_complete": False,
                "sort_order": 1,
                "deadline_index": 0,
            }
        ],
    )
    assert len(payload.deadlines) == 1
    assert payload.deadlines[0].kind == "final"
    assert payload.documents[0].name == "Transcript"
    assert payload.documents[0].deadline_index == 0


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (DocumentCreate, {"name": "Transcript", "user_id": str(uuid4())}),
        (DocumentCreate, {"name": "Transcript", "opportunity_id": str(uuid4())}),
        (DocumentInlineCreate, {"name": "Transcript", "opportunity_id": str(uuid4())}),
        (DocumentInlineCreate, {"name": "Transcript", "deadline_id": str(uuid4())}),
        (DocumentUpdate, {"user_id": str(uuid4())}),
        (DocumentUpdate, {"name": "Updated", "deadline_index": 0}),
    ],
)
def test_document_schemas_reject_ownership_and_inline_fields(
    model: type[DocumentCreate] | type[DocumentInlineCreate] | type[DocumentUpdate],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        model(**payload)  # type: ignore[arg-type]
    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (DocumentCreate, {"name": ""}),
        (DocumentCreate, {"name": "   "}),
        (DocumentCreate, {"name": "x" * 301}),
        (DocumentCreate, {"name": "Transcript", "sort_order": -1}),
        (DocumentCreate, {"name": "Transcript", "sort_order": 1_000_001}),
        (DocumentInlineCreate, {"name": "Transcript", "deadline_index": -1}),
        (
            DocumentInlineCreate,
            {"name": "Transcript", "deadline_index": 100},
        ),
        (DocumentUpdate, {"name": ""}),
        (DocumentUpdate, {"name": "   "}),
        (DocumentUpdate, {"name": "x" * 301}),
        (DocumentUpdate, {"sort_order": -1}),
        (DocumentUpdate, {"sort_order": 1_000_001}),
        (OpportunityCreate, {"title": "Valid", "deadlines": [{}] * 101}),
        (OpportunityCreate, {"title": "Valid", "documents": [{"name": "x"}] * 201}),
    ],
)
def test_document_and_nested_input_limits(
    model: type[DocumentCreate]
    | type[DocumentInlineCreate]
    | type[DocumentUpdate]
    | type[OpportunityCreate],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        model(**payload)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"name": None}, "cannot be null"),
        ({"required": None}, "cannot be null"),
        ({"is_complete": None}, "cannot be null"),
        ({"sort_order": None}, "cannot be null"),
    ],
)
def test_document_update_rejects_null_required_fields(
    payload: dict[str, object], match: str
) -> None:
    with pytest.raises(ValidationError, match=match):
        DocumentUpdate(**payload)  # type: ignore[arg-type]


def test_document_update_allows_clearing_deadline_link() -> None:
    update = DocumentUpdate(deadline_id=None)
    assert update.model_dump(exclude_unset=True) == {"deadline_id": None}
