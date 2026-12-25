"""Unit tests for tracker services, cursor pagination and ownership-scoped queries."""

from __future__ import annotations

import base64
import json
from collections import deque
from datetime import UTC, datetime, time
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import Deadline, Opportunity
from app.services.opportunities import (
    TrackerError,
    _decode_cursor,
    _encode_cursor,
    archive_opportunity,
    create_deadline,
    create_opportunity,
    delete_deadline,
    get_deadline,
    get_opportunity,
    list_deadlines,
    list_opportunities,
    update_deadline,
    update_opportunity,
)

NOW = datetime(2031, 12, 27, 12, 30, tzinfo=UTC)
USER_ID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_USER_ID = UUID("22222222-2222-2222-2222-222222222222")


class FakeScalarResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class FakeSession:
    """Small session double that records queries and emulates failures."""

    def __init__(
        self,
        *,
        scalar_results: list[Any] | None = None,
        row_results: list[list[Any]] | None = None,
        select_error: Exception | None = None,
        commit_error: Exception | None = None,
    ) -> None:
        self._scalar_results = deque(scalar_results or [])
        self._row_results = deque(row_results or [])
        self._select_error = select_error
        self._commit_error = commit_error
        self.statements: list[Any] = []
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.commits = 0
        self.rollbacks = 0

    def _run_select(self, statement: Any) -> None:
        self.statements.append(statement)
        if self._select_error is not None:
            raise self._select_error

    def scalar(self, statement: Any) -> Any:
        self._run_select(statement)
        return self._scalar_results.popleft() if self._scalar_results else None

    def scalars(self, statement: Any) -> FakeScalarResult:
        self._run_select(statement)
        rows = self._row_results.popleft() if self._row_results else []
        return FakeScalarResult(rows)

    def add(self, instance: Any) -> None:
        self.added.append(instance)

    def delete(self, instance: Any) -> None:
        self.deleted.append(instance)

    def commit(self) -> None:
        self.commits += 1
        if self._commit_error is not None:
            raise self._commit_error

    def rollback(self) -> None:
        self.rollbacks += 1

    def refresh(self, instance: Any) -> None:
        if getattr(instance, "id", None) is None:
            instance.id = uuid4()
        if getattr(instance, "created_at", None) is None:
            instance.created_at = NOW
        if getattr(instance, "updated_at", None) is None:
            instance.updated_at = NOW


def _opportunity(
    *,
    user_id: UUID = USER_ID,
    archived: bool = False,
    title: str = "Programme",
) -> Opportunity:
    opportunity = Opportunity(
        id=uuid4(),
        user_id=user_id,
        title=title,
        organisation=None,
        type=None,
        status="interested",
        tags=[],
        notes=None,
        source_url=None,
        archived_at=NOW if archived else None,
        created_at=NOW,
        updated_at=NOW,
    )
    return opportunity


def _deadline(
    *,
    user_id: UUID = USER_ID,
    opportunity_id: UUID | None = None,
    local_year: int | None = 2031,
    local_month: int = 12,
    local_day: int = 27,
    local_time: time | None = time(12, 30),
    time_zone: str | None = "Europe/London",
    utc_instant: datetime | None = NOW,
    state: str = "confirmed",
    kind: str = "final",
) -> Deadline:
    deadline = Deadline(
        id=uuid4(),
        user_id=user_id,
        opportunity_id=opportunity_id or uuid4(),
        kind=kind,
        local_year=local_year,
        local_month=local_month,
        local_day=local_day,
        local_time=local_time,
        time_zone=time_zone,
        utc_instant=utc_instant,
        state=state,
        source_snippet=None,
        created_at=NOW,
        updated_at=NOW,
    )
    return deadline


def _statement_params(statement: Any) -> dict[str, Any]:
    params: dict[str, Any] = statement.compile().params
    return params


def _assert_tracker_error(
    exc_info: pytest.ExceptionInfo[TrackerError], status_code: int, code: str
) -> None:
    assert exc_info.value.status_code == status_code
    assert exc_info.value.code == code


def _raw_cursor(payload: object) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def test_cursor_round_trip_and_validation() -> None:
    row_id = uuid4()
    encoded = _encode_cursor(NOW, row_id)
    assert "=" not in encoded
    assert _decode_cursor(encoded) == (NOW, row_id)

    naive_payload = {"created_at": "2031-12-27T12:30:00", "id": str(row_id)}
    invalid_cursors = [
        "",
        "x" * 513,
        "not base64!",
        _raw_cursor([]),
        _raw_cursor({"created_at": "2031-12-27T12:30:00Z"}),
        _raw_cursor(naive_payload),
        _raw_cursor({"created_at": "not-a-date", "id": str(row_id)}),
        _raw_cursor({"created_at": NOW.isoformat(), "id": "not-a-uuid"}),
    ]
    for cursor in invalid_cursors:
        with pytest.raises(TrackerError) as exc_info:
            _decode_cursor(cursor)
        _assert_tracker_error(exc_info, 422, "invalid_cursor")


def test_create_opportunity_persists_and_validates_status() -> None:
    session = FakeSession()
    created = create_opportunity(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        title="MSc",
        organisation="University",
        type="Masters",
        status="preparing",
        tags=["priority"],
        notes=None,
        source_url="https://example.test",
    )
    assert created.id is not None
    assert created.user_id == USER_ID
    assert created.title == "MSc"
    assert created.tags == ["priority"]
    assert session.added == [created]
    assert session.commits == 1
    assert session.rollbacks == 0

    with pytest.raises(TrackerError) as exc_info:
        create_opportunity(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            title="MSc",
            organisation=None,
            type=None,
            status="unknown",
            tags=[],
            notes=None,
            source_url=None,
        )
    _assert_tracker_error(exc_info, 422, "invalid_opportunity_status")


def test_create_opportunity_maps_database_failure_to_503() -> None:
    session = FakeSession(commit_error=SQLAlchemyError("boom"))
    with pytest.raises(TrackerError) as exc_info:
        create_opportunity(
            session,  # type: ignore[arg-type]
            user_id=USER_ID,
            title="MSc",
            organisation=None,
            type=None,
            status="interested",
            tags=[],
            notes=None,
            source_url=None,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert session.rollbacks == 1


def test_list_opportunities_scopes_archives_and_emits_cursor() -> None:
    rows = [_opportunity(title="A"), _opportunity(title="B"), _opportunity(title="C")]
    session = FakeSession(row_results=[rows])
    items, next_cursor = list_opportunities(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        limit=2,
    )
    assert items == rows[:2]
    assert len(items) == 2
    assert next_cursor is not None
    cursor_created_at, cursor_id = _decode_cursor(next_cursor)
    assert cursor_created_at == rows[1].created_at.astimezone(UTC)
    assert cursor_id == rows[1].id

    statement = session.statements[0]
    assert _statement_params(statement)["user_id_1"] == USER_ID
    compiled = str(statement)
    assert "opportunities.archived_at IS NULL" in compiled
    assert "ORDER BY opportunities.created_at DESC, opportunities.id DESC" in compiled

    session_including_archived = FakeSession(row_results=[[rows[0], rows[1]]])
    items_archived, no_cursor = list_opportunities(
        session_including_archived,  # type: ignore[arg-type]
        user_id=USER_ID,
        limit=2,
        include_archived=True,
    )
    assert items_archived == rows[:2]
    assert no_cursor is None
    assert "archived_at IS NULL" not in str(session_including_archived.statements[0])

    cursor_session = FakeSession(row_results=[[rows[2]]])
    cursor_items, end_cursor = list_opportunities(
        cursor_session,  # type: ignore[arg-type]
        user_id=USER_ID,
        limit=2,
        cursor=_encode_cursor(NOW, rows[1].id),
    )
    assert cursor_items == [rows[2]]
    assert end_cursor is None
    cursor_statement = cursor_session.statements[0]
    assert "opportunities.created_at <" in str(cursor_statement)
    assert _statement_params(cursor_statement)["user_id_1"] == USER_ID


def test_list_opportunities_rejects_bad_limit_cursor_and_maps_db_failure() -> None:
    with pytest.raises(TrackerError) as exc_info:
        list_opportunities(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            limit=0,
        )
    _assert_tracker_error(exc_info, 422, "invalid_limit")

    with pytest.raises(TrackerError) as exc_info:
        list_opportunities(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            limit=101,
        )
    _assert_tracker_error(exc_info, 422, "invalid_limit")

    with pytest.raises(TrackerError) as exc_info:
        list_opportunities(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            limit=20,
            cursor="bad",
        )
    _assert_tracker_error(exc_info, 422, "invalid_cursor")

    session = FakeSession(select_error=SQLAlchemyError("boom"))
    with pytest.raises(TrackerError) as exc_info:
        list_opportunities(
            session,  # type: ignore[arg-type]
            user_id=USER_ID,
            limit=20,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert session.rollbacks == 1


def test_get_opportunity_scopes_to_user_and_handles_missing_or_failure() -> None:
    opportunity = _opportunity()
    session = FakeSession(scalar_results=[opportunity])
    assert (
        get_opportunity(
            session,  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
        )
        is opportunity
    )
    params = _statement_params(session.statements[0])
    assert params["id_1"] == opportunity.id
    assert params["user_id_1"] == USER_ID

    with pytest.raises(TrackerError) as exc_info:
        get_opportunity(
            FakeSession(),  # type: ignore[arg-type]
            user_id=OTHER_USER_ID,
            opportunity_id=opportunity.id,
        )
    _assert_tracker_error(exc_info, 404, "opportunity_not_found")

    failing = FakeSession(select_error=SQLAlchemyError("boom"))
    with pytest.raises(TrackerError) as exc_info:
        get_opportunity(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_update_opportunity_validates_persists_and_handles_noop() -> None:
    opportunity = _opportunity()
    session = FakeSession(scalar_results=[opportunity])
    updated = update_opportunity(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=opportunity.id,
        changes={"title": "Updated", "tags": ("a", "b"), "notes": None},
    )
    assert updated.title == "Updated"
    assert updated.tags == ["a", "b"]
    assert updated.notes is None
    assert session.commits == 1

    noop_target = _opportunity()
    noop = FakeSession(scalar_results=[noop_target])
    update_opportunity(
        noop,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=noop_target.id,
        changes={},
    )
    assert noop.commits == 0

    with pytest.raises(TrackerError) as exc_info:
        update_opportunity(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            changes={"user_id": OTHER_USER_ID},
        )
    _assert_tracker_error(exc_info, 422, "unknown_update_field")
    assert exc_info.value.details == {"fields": ["user_id"]}

    for field in ("title", "status", "tags"):
        with pytest.raises(TrackerError) as exc_info:
            update_opportunity(
                FakeSession(),  # type: ignore[arg-type]
                user_id=USER_ID,
                opportunity_id=opportunity.id,
                changes={field: None},
            )
        _assert_tracker_error(exc_info, 422, "validation_error")

    with pytest.raises(TrackerError) as exc_info:
        update_opportunity(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            changes={"status": "unknown"},
        )
    _assert_tracker_error(exc_info, 422, "invalid_opportunity_status")

    target = _opportunity()
    failing = FakeSession(
        scalar_results=[target],
        commit_error=SQLAlchemyError("boom"),
    )
    with pytest.raises(TrackerError) as exc_info:
        update_opportunity(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=target.id,
            changes={"title": "Updated"},
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_archive_opportunity_sets_timestamp_once_and_handles_failure() -> None:
    opportunity = _opportunity()
    session = FakeSession(scalar_results=[opportunity])
    archived = archive_opportunity(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=opportunity.id,
    )
    assert archived.archived_at is not None
    assert archived.archived_at.tzinfo is not None
    assert session.commits == 1

    already_archived = _opportunity(archived=True)
    original_timestamp = already_archived.archived_at
    session_again = FakeSession(scalar_results=[already_archived])
    same = archive_opportunity(
        session_again,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=already_archived.id,
    )
    assert same.archived_at == original_timestamp
    assert session_again.commits == 0

    target = _opportunity()
    failing = FakeSession(
        scalar_results=[target],
        commit_error=SQLAlchemyError("boom"),
    )
    with pytest.raises(TrackerError) as exc_info:
        archive_opportunity(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=target.id,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_create_deadline_validates_ownership_kind_and_dst() -> None:
    opportunity = _opportunity()
    session = FakeSession(scalar_results=[opportunity])
    created = create_deadline(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=opportunity.id,
        kind="final",
        local_year=2031,
        local_month=12,
        local_day=27,
        local_time=time(12, 30),
        time_zone="Europe/London",
        state="confirmed",
        source_snippet="Deadline",
    )
    assert created.user_id == USER_ID
    assert created.opportunity_id == opportunity.id
    assert created.utc_instant == NOW
    assert created.id is not None
    assert session.added == [created]
    assert session.commits == 1

    with pytest.raises(TrackerError) as exc_info:
        create_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            kind="other",
            local_year=2031,
            local_month=12,
            local_day=27,
            local_time=None,
            time_zone="Europe/London",
            state="suggested",
            source_snippet=None,
        )
    _assert_tracker_error(exc_info, 422, "invalid_deadline_kind")

    with pytest.raises(TrackerError) as exc_info:
        create_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=OTHER_USER_ID,
            opportunity_id=opportunity.id,
            kind="final",
            local_year=2031,
            local_month=12,
            local_day=27,
            local_time=None,
            time_zone="Europe/London",
            state="suggested",
            source_snippet=None,
        )
    _assert_tracker_error(exc_info, 404, "opportunity_not_found")

    with pytest.raises(TrackerError) as exc_info:
        create_deadline(
            FakeSession(scalar_results=[opportunity]),  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            kind="final",
            local_year=2024,
            local_month=3,
            local_day=10,
            local_time=time(2, 30),
            time_zone="America/New_York",
            state="confirmed",
            source_snippet=None,
        )
    _assert_tracker_error(exc_info, 422, "deadline_time_nonexistent")

    failing = FakeSession(
        scalar_results=[opportunity],
        commit_error=SQLAlchemyError("boom"),
    )
    with pytest.raises(TrackerError) as exc_info:
        create_deadline(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            kind="final",
            local_year=2031,
            local_month=12,
            local_day=27,
            local_time=None,
            time_zone="Europe/London",
            state="suggested",
            source_snippet=None,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_list_deadlines_requires_owned_opportunity_and_paginates() -> None:
    opportunity = _opportunity()
    deadlines = [
        _deadline(opportunity_id=opportunity.id),
        _deadline(opportunity_id=opportunity.id),
        _deadline(opportunity_id=opportunity.id),
    ]
    session = FakeSession(
        scalar_results=[opportunity],
        row_results=[deadlines],
    )
    items, next_cursor = list_deadlines(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=opportunity.id,
        limit=2,
    )
    assert items == deadlines[:2]
    assert next_cursor is not None
    assert _decode_cursor(next_cursor) == (deadlines[1].created_at.astimezone(UTC), deadlines[1].id)
    deadline_statement = session.statements[1]
    params = _statement_params(deadline_statement)
    assert params["user_id_1"] == USER_ID
    assert params["opportunity_id_1"] == opportunity.id

    missing = FakeSession()
    with pytest.raises(TrackerError) as exc_info:
        list_deadlines(
            missing,  # type: ignore[arg-type]
            user_id=OTHER_USER_ID,
            opportunity_id=opportunity.id,
            limit=2,
        )
    _assert_tracker_error(exc_info, 404, "opportunity_not_found")

    with pytest.raises(TrackerError) as exc_info:
        list_deadlines(
            FakeSession(scalar_results=[opportunity]),  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            limit=0,
        )
    _assert_tracker_error(exc_info, 422, "invalid_limit")

    failing = FakeSession(
        scalar_results=[opportunity],
        select_error=SQLAlchemyError("boom"),
    )
    with pytest.raises(TrackerError) as exc_info:
        list_deadlines(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            opportunity_id=opportunity.id,
            limit=2,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_get_deadline_scopes_to_user_and_maps_failures() -> None:
    deadline = _deadline()
    session = FakeSession(scalar_results=[deadline])
    assert (
        get_deadline(
            session,  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=deadline.id,
        )
        is deadline
    )
    params = _statement_params(session.statements[0])
    assert params["id_1"] == deadline.id
    assert params["user_id_1"] == USER_ID

    with pytest.raises(TrackerError) as exc_info:
        get_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=OTHER_USER_ID,
            deadline_id=deadline.id,
        )
    _assert_tracker_error(exc_info, 404, "deadline_not_found")

    failing = FakeSession(select_error=SQLAlchemyError("boom"))
    with pytest.raises(TrackerError) as exc_info:
        get_deadline(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=deadline.id,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_update_deadline_recomputes_and_preserves_ambiguous_fold() -> None:
    earlier_utc = datetime(2024, 11, 3, 5, 30, tzinfo=UTC)
    later_utc = datetime(2024, 11, 3, 6, 30, tzinfo=UTC)
    ambiguous = _deadline(
        local_year=2024,
        local_month=11,
        local_day=3,
        local_time=time(1, 30),
        time_zone="America/New_York",
        utc_instant=earlier_utc,
    )
    preserved_session = FakeSession(scalar_results=[ambiguous])
    preserved = update_deadline(
        preserved_session,  # type: ignore[arg-type]
        user_id=USER_ID,
        deadline_id=ambiguous.id,
        changes={"source_snippet": "Updated quote"},
    )
    assert preserved.utc_instant == earlier_utc
    assert preserved.source_snippet == "Updated quote"
    assert preserved_session.commits == 1

    switched = update_deadline(
        FakeSession(
            scalar_results=[
                _deadline(
                    local_year=2024,
                    local_month=11,
                    local_day=3,
                    local_time=time(1, 30),
                    time_zone="America/New_York",
                    utc_instant=earlier_utc,
                )
            ]
        ),  # type: ignore[arg-type]
        user_id=USER_ID,
        deadline_id=ambiguous.id,
        changes={},
        time_disambiguation="later",
    )
    assert switched.utc_instant == later_utc

    fixed_time = _deadline()
    recomputed = update_deadline(
        FakeSession(scalar_results=[fixed_time]),  # type: ignore[arg-type]
        user_id=USER_ID,
        deadline_id=fixed_time.id,
        changes={"local_time": time(18, 0)},
    )
    assert recomputed.utc_instant == datetime(2031, 12, 27, 18, 0, tzinfo=UTC)

    now_ambiguous = _deadline(
        local_year=2024,
        local_month=11,
        local_day=2,
        local_time=time(1, 30),
        time_zone="America/New_York",
        utc_instant=datetime(2024, 11, 2, 5, 30, tzinfo=UTC),
    )
    with pytest.raises(TrackerError) as exc_info:
        update_deadline(
            FakeSession(scalar_results=[now_ambiguous]),  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=now_ambiguous.id,
            changes={"local_day": 3},
            time_disambiguation=None,
        )
    _assert_tracker_error(exc_info, 422, "deadline_time_ambiguous")


def test_update_deadline_validates_and_handles_missing_or_failure() -> None:
    deadline = _deadline()
    with pytest.raises(TrackerError) as exc_info:
        update_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=deadline.id,
            changes={"utc_instant": NOW},
        )
    _assert_tracker_error(exc_info, 422, "unknown_update_field")

    for field in ("kind", "local_month", "local_day", "state"):
        with pytest.raises(TrackerError) as exc_info:
            update_deadline(
                FakeSession(),  # type: ignore[arg-type]
                user_id=USER_ID,
                deadline_id=deadline.id,
                changes={field: None},
            )
        _assert_tracker_error(exc_info, 422, "validation_error")

    with pytest.raises(TrackerError) as exc_info:
        update_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=deadline.id,
            changes={"kind": "other"},
        )
    _assert_tracker_error(exc_info, 422, "invalid_deadline_kind")

    with pytest.raises(TrackerError) as exc_info:
        update_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=OTHER_USER_ID,
            deadline_id=deadline.id,
            changes={"source_snippet": "x"},
        )
    _assert_tracker_error(exc_info, 404, "deadline_not_found")

    target = _deadline()
    failing = FakeSession(
        scalar_results=[target],
        commit_error=SQLAlchemyError("boom"),
    )
    with pytest.raises(TrackerError) as exc_info:
        update_deadline(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=target.id,
            changes={"source_snippet": "Updated"},
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1


def test_delete_deadline_scopes_and_handles_failure() -> None:
    deadline = _deadline()
    session = FakeSession(scalar_results=[deadline])
    delete_deadline(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        deadline_id=deadline.id,
    )
    assert session.deleted == [deadline]
    assert session.commits == 1

    with pytest.raises(TrackerError) as exc_info:
        delete_deadline(
            FakeSession(),  # type: ignore[arg-type]
            user_id=OTHER_USER_ID,
            deadline_id=deadline.id,
        )
    _assert_tracker_error(exc_info, 404, "deadline_not_found")

    target = _deadline()
    failing = FakeSession(
        scalar_results=[target],
        commit_error=SQLAlchemyError("boom"),
    )
    with pytest.raises(TrackerError) as exc_info:
        delete_deadline(
            failing,  # type: ignore[arg-type]
            user_id=USER_ID,
            deadline_id=target.id,
        )
    _assert_tracker_error(exc_info, 503, "service_unavailable")
    assert failing.rollbacks == 1
