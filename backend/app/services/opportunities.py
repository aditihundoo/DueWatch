"""User-scoped persistence for opportunities, deadlines and cursor pagination.

Every query in this module filters by ``user_id`` from the authenticated session;
client-supplied ownership fields are not accepted. Records owned by another user
behave exactly like missing records (404).
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.db.models import OPPORTUNITY_STATUSES, Deadline, Document, Opportunity
from app.domain.deadlines import (
    DEADLINE_KINDS,
    DeadlineRuleError,
    ResolvedDeadline,
    TimeDisambiguation,
    resolve_deadline,
)
from app.services.reminders import cancel_pending_notifications

OPPORTUNITY_UPDATE_FIELDS = frozenset(
    {
        "title",
        "organisation",
        "type",
        "status",
        "tags",
        "notes",
        "source_url",
    }
)
DEADLINE_UPDATE_FIELDS = frozenset(
    {
        "kind",
        "local_year",
        "local_month",
        "local_day",
        "local_time",
        "time_zone",
        "state",
        "source_snippet",
    }
)
MAX_CURSOR_LENGTH = 512
DASHBOARD_OPPORTUNITY_LIMIT = 200

DOCUMENT_UPDATE_FIELDS = frozenset(
    {
        "name",
        "required",
        "is_complete",
        "deadline_id",
        "sort_order",
    }
)


class TrackerError(Exception):
    """CRUD failure mapped to the unified API error shape."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


@dataclass(frozen=True)
class DeadlineInput:
    kind: str
    local_year: int | None
    local_month: int
    local_day: int
    local_time: time | None
    time_zone: str | None
    state: str
    source_snippet: str | None
    time_disambiguation: TimeDisambiguation | None = None


@dataclass(frozen=True)
class DocumentInput:
    name: str
    required: bool = True
    is_complete: bool = False
    sort_order: int = 0
    deadline_index: int | None = None


def _not_found(record: str) -> TrackerError:
    return TrackerError(
        status_code=404,
        code=f"{record}_not_found",
        message=f"{record.capitalize()} not found.",
    )


def _unavailable() -> TrackerError:
    return TrackerError(
        status_code=503,
        code="service_unavailable",
        message="The tracker service is temporarily unavailable. Please try again.",
    )


def _validation_error(
    code: str, message: str, details: dict[str, Any] | None = None
) -> TrackerError:
    return TrackerError(status_code=422, code=code, message=message, details=details)


def _resolve_or_raise(
    *,
    local_year: int | None,
    local_month: int,
    local_day: int,
    local_time: time | None,
    time_zone: str | None,
    state: str,
    time_disambiguation: TimeDisambiguation | None,
    existing_utc_instant: datetime | None = None,
) -> ResolvedDeadline:
    try:
        return resolve_deadline(
            local_year=local_year,
            local_month=local_month,
            local_day=local_day,
            local_time=local_time,
            time_zone=time_zone,
            state=state,
            time_disambiguation=time_disambiguation,
            existing_utc_instant=existing_utc_instant,
        )
    except DeadlineRuleError as exc:
        details = {"field": exc.field} if exc.field is not None else None
        raise _validation_error(exc.code, exc.message, details) from exc


def _resolve_deadline_input(spec: DeadlineInput) -> ResolvedDeadline:
    if spec.kind not in DEADLINE_KINDS:
        raise _validation_error("invalid_deadline_kind", "Invalid deadline kind.")
    return _resolve_or_raise(
        local_year=spec.local_year,
        local_month=spec.local_month,
        local_day=spec.local_day,
        local_time=spec.local_time,
        time_zone=spec.time_zone,
        state=spec.state,
        time_disambiguation=spec.time_disambiguation,
    )


def _encode_cursor(created_at: datetime, row_id: UUID) -> str:
    payload = {
        "created_at": created_at.astimezone(UTC).isoformat(),
        "id": str(row_id),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    if not cursor or len(cursor) > MAX_CURSOR_LENGTH:
        raise _validation_error("invalid_cursor", "Invalid pagination cursor.")
    try:
        padding = "=" * (-len(cursor) % 4)
        decoded = json.loads(
            base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")
        )
        if not isinstance(decoded, dict):
            raise ValueError("cursor payload must be an object")
        created_at_raw = decoded.get("created_at")
        row_id_raw = decoded.get("id")
        if not isinstance(created_at_raw, str) or not isinstance(row_id_raw, str):
            raise ValueError("cursor is missing keys")
        created_at = datetime.fromisoformat(created_at_raw)
        if created_at.tzinfo is None:
            raise ValueError("cursor timestamp must be timezone-aware")
        row_id = UUID(row_id_raw)
    except (ValueError, TypeError, binascii.Error, UnicodeError) as exc:
        raise _validation_error("invalid_cursor", "Invalid pagination cursor.") from exc
    return created_at.astimezone(UTC), row_id


def _opportunity_query(user_id: UUID, opportunity_id: UUID) -> Select[Opportunity]:
    return select(Opportunity).where(
        Opportunity.id == opportunity_id,
        Opportunity.user_id == user_id,
    )


def _deadline_query(user_id: UUID, deadline_id: UUID) -> Select[Deadline]:
    return select(Deadline).where(
        Deadline.id == deadline_id,
        Deadline.user_id == user_id,
    )


def _get_opportunity(db: ORMSession, *, user_id: UUID, opportunity_id: UUID) -> Opportunity:
    try:
        opportunity = db.scalar(_opportunity_query(user_id, opportunity_id))
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    if opportunity is None:
        raise _not_found("opportunity")
    return opportunity


def _get_deadline(db: ORMSession, *, user_id: UUID, deadline_id: UUID) -> Deadline:
    try:
        deadline = db.scalar(_deadline_query(user_id, deadline_id))
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    if deadline is None:
        raise _not_found("deadline")
    return deadline


def create_opportunity(
    db: ORMSession,
    *,
    user_id: UUID,
    title: str,
    organisation: str | None,
    type: str | None,
    status: str,
    tags: list[str],
    notes: str | None,
    source_url: str | None,
    deadlines: Sequence[DeadlineInput] = (),
    documents: Sequence[DocumentInput] = (),
) -> Opportunity:
    if status not in OPPORTUNITY_STATUSES:
        raise _validation_error("invalid_opportunity_status", "Invalid opportunity status.")

    resolved_deadlines: list[tuple[DeadlineInput, ResolvedDeadline]] = [
        (spec, _resolve_deadline_input(spec)) for spec in deadlines
    ]
    deadline_count = len(resolved_deadlines)
    for document in documents:
        if document.deadline_index is not None and not (
            0 <= document.deadline_index < deadline_count
        ):
            raise _validation_error(
                "invalid_deadline_index",
                "deadline_index must reference a deadline included in the same request.",
                {"field": "deadline_index"},
            )

    opportunity = Opportunity(
        user_id=user_id,
        title=title,
        organisation=organisation,
        type=type,
        status=status,
        tags=list(tags),
        notes=notes,
        source_url=source_url,
    )
    created_deadlines: list[Deadline] = []
    try:
        db.add(opportunity)
        if resolved_deadlines or documents:
            db.flush()
            for spec, resolved in resolved_deadlines:
                deadline = Deadline(
                    user_id=user_id,
                    opportunity_id=opportunity.id,
                    kind=spec.kind,
                    local_year=resolved.local_year,
                    local_month=resolved.local_month,
                    local_day=resolved.local_day,
                    local_time=resolved.local_time,
                    time_zone=resolved.time_zone,
                    utc_instant=resolved.utc_instant,
                    state=resolved.state,
                    source_snippet=spec.source_snippet,
                )
                db.add(deadline)
                created_deadlines.append(deadline)
            if created_deadlines:
                db.flush()
            for document in documents:
                deadline_id = (
                    None
                    if document.deadline_index is None
                    else created_deadlines[document.deadline_index].id
                )
                db.add(
                    Document(
                        user_id=user_id,
                        opportunity_id=opportunity.id,
                        deadline_id=deadline_id,
                        name=document.name,
                        required=document.required,
                        is_complete=document.is_complete,
                        sort_order=document.sort_order,
                    )
                )
        db.commit()
        db.refresh(opportunity)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    return opportunity


def list_opportunities(
    db: ORMSession,
    *,
    user_id: UUID,
    limit: int,
    cursor: str | None = None,
    include_archived: bool = False,
) -> tuple[list[Opportunity], str | None]:
    if not 1 <= limit <= 100:
        raise _validation_error("invalid_limit", "limit must be between 1 and 100.")
    statement = select(Opportunity).where(Opportunity.user_id == user_id)
    if not include_archived:
        statement = statement.where(Opportunity.archived_at.is_(None))
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        statement = statement.where(
            or_(
                Opportunity.created_at < cursor_created_at,
                and_(
                    Opportunity.created_at == cursor_created_at,
                    Opportunity.id < cursor_id,
                ),
            )
        )
    statement = statement.order_by(Opportunity.created_at.desc(), Opportunity.id.desc()).limit(
        limit + 1
    )
    try:
        rows = list(db.scalars(statement).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc

    next_cursor: str | None = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = _encode_cursor(last.created_at, last.id)
    return rows, next_cursor


def get_dashboard(
    db: ORMSession,
    *,
    user_id: UUID,
) -> tuple[list[tuple[Opportunity, list[Deadline]]], bool]:
    """Return active opportunities with deadlines in a fixed two-query set."""
    opportunity_statement = (
        select(Opportunity)
        .where(
            Opportunity.user_id == user_id,
            Opportunity.archived_at.is_(None),
        )
        .order_by(Opportunity.created_at.desc(), Opportunity.id.desc())
        .limit(DASHBOARD_OPPORTUNITY_LIMIT + 1)
    )
    try:
        rows = list(db.scalars(opportunity_statement).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc

    truncated = len(rows) > DASHBOARD_OPPORTUNITY_LIMIT
    opportunities = rows[:DASHBOARD_OPPORTUNITY_LIMIT]
    if not opportunities:
        return [], truncated

    deadlines_by_opportunity: dict[UUID, list[Deadline]] = {
        opportunity.id: [] for opportunity in opportunities
    }
    deadline_statement = (
        select(Deadline)
        .where(
            Deadline.user_id == user_id,
            Deadline.opportunity_id.in_(list(deadlines_by_opportunity)),
        )
        .order_by(
            Deadline.opportunity_id.asc(),
            Deadline.utc_instant.asc().nulls_last(),
            Deadline.created_at.asc(),
            Deadline.id.asc(),
        )
    )
    try:
        deadlines = list(db.scalars(deadline_statement).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc

    for deadline in deadlines:
        opportunities_for_deadline = deadlines_by_opportunity.get(deadline.opportunity_id)
        if opportunities_for_deadline is not None:
            opportunities_for_deadline.append(deadline)
    return (
        [(opportunity, deadlines_by_opportunity[opportunity.id]) for opportunity in opportunities],
        truncated,
    )


def get_opportunity(db: ORMSession, *, user_id: UUID, opportunity_id: UUID) -> Opportunity:
    return _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)


def update_opportunity(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID,
    changes: Mapping[str, Any],
) -> Opportunity:
    unknown = set(changes) - OPPORTUNITY_UPDATE_FIELDS
    if unknown:
        raise _validation_error(
            "unknown_update_field",
            "One or more update fields are not allowed.",
            {"fields": sorted(unknown)},
        )
    for required_field in ("title", "status", "tags"):
        if required_field in changes and changes[required_field] is None:
            raise _validation_error(
                "validation_error",
                f"{required_field} cannot be null.",
                {"field": required_field},
            )
    if "status" in changes and changes["status"] not in OPPORTUNITY_STATUSES:
        raise _validation_error("invalid_opportunity_status", "Invalid opportunity status.")

    opportunity = _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)
    for field, value in changes.items():
        setattr(opportunity, field, list(value) if field == "tags" else value)
    try:
        if changes:
            cancel_pending_notifications(db, user_id=user_id, opportunity_id=opportunity_id)
            db.commit()
            db.refresh(opportunity)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    return opportunity


def archive_opportunity(db: ORMSession, *, user_id: UUID, opportunity_id: UUID) -> Opportunity:
    opportunity = _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)
    if opportunity.archived_at is None:
        opportunity.archived_at = datetime.now(UTC)
        try:
            cancel_pending_notifications(db, user_id=user_id, opportunity_id=opportunity_id)
            db.commit()
            db.refresh(opportunity)
        except SQLAlchemyError as exc:
            db.rollback()
            raise _unavailable() from exc
    return opportunity


def create_deadline(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID,
    kind: str,
    local_year: int | None,
    local_month: int,
    local_day: int,
    local_time: time | None,
    time_zone: str | None,
    state: str,
    source_snippet: str | None,
    time_disambiguation: TimeDisambiguation | None = None,
) -> Deadline:
    if kind not in DEADLINE_KINDS:
        raise _validation_error("invalid_deadline_kind", "Invalid deadline kind.")
    _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)
    resolved = _resolve_or_raise(
        local_year=local_year,
        local_month=local_month,
        local_day=local_day,
        local_time=local_time,
        time_zone=time_zone,
        state=state,
        time_disambiguation=time_disambiguation,
    )
    deadline = Deadline(
        user_id=user_id,
        opportunity_id=opportunity_id,
        kind=kind,
        local_year=resolved.local_year,
        local_month=resolved.local_month,
        local_day=resolved.local_day,
        local_time=resolved.local_time,
        time_zone=resolved.time_zone,
        utc_instant=resolved.utc_instant,
        state=resolved.state,
        source_snippet=source_snippet,
    )
    try:
        db.add(deadline)
        db.commit()
        db.refresh(deadline)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    return deadline


def list_deadlines(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID,
    limit: int,
    cursor: str | None = None,
) -> tuple[list[Deadline], str | None]:
    if not 1 <= limit <= 100:
        raise _validation_error("invalid_limit", "limit must be between 1 and 100.")
    _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)
    statement = select(Deadline).where(
        Deadline.user_id == user_id,
        Deadline.opportunity_id == opportunity_id,
    )
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        statement = statement.where(
            or_(
                Deadline.created_at < cursor_created_at,
                and_(
                    Deadline.created_at == cursor_created_at,
                    Deadline.id < cursor_id,
                ),
            )
        )
    statement = statement.order_by(Deadline.created_at.desc(), Deadline.id.desc()).limit(limit + 1)
    try:
        rows = list(db.scalars(statement).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc

    next_cursor: str | None = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = _encode_cursor(last.created_at, last.id)
    return rows, next_cursor


def get_deadline(db: ORMSession, *, user_id: UUID, deadline_id: UUID) -> Deadline:
    return _get_deadline(db, user_id=user_id, deadline_id=deadline_id)


def update_deadline(
    db: ORMSession,
    *,
    user_id: UUID,
    deadline_id: UUID,
    changes: Mapping[str, Any],
    time_disambiguation: TimeDisambiguation | None = None,
) -> Deadline:
    unknown = set(changes) - DEADLINE_UPDATE_FIELDS
    if unknown:
        raise _validation_error(
            "unknown_update_field",
            "One or more update fields are not allowed.",
            {"fields": sorted(unknown)},
        )
    for required_field in ("kind", "local_month", "local_day", "state"):
        if required_field in changes and changes[required_field] is None:
            raise _validation_error(
                "validation_error",
                f"{required_field} cannot be null.",
                {"field": required_field},
            )
    if "kind" in changes and changes["kind"] not in DEADLINE_KINDS:
        raise _validation_error("invalid_deadline_kind", "Invalid deadline kind.")

    deadline = _get_deadline(db, user_id=user_id, deadline_id=deadline_id)
    final_values: dict[str, Any] = {
        "kind": deadline.kind,
        "local_year": deadline.local_year,
        "local_month": deadline.local_month,
        "local_day": deadline.local_day,
        "local_time": deadline.local_time,
        "time_zone": deadline.time_zone,
        "state": deadline.state,
        "source_snippet": deadline.source_snippet,
    }
    final_values.update(changes)

    local_fields_changed = any(
        final_values[field] != getattr(deadline, field)
        for field in ("local_year", "local_month", "local_day", "local_time", "time_zone")
    )
    resolved = _resolve_or_raise(
        local_year=final_values["local_year"],
        local_month=final_values["local_month"],
        local_day=final_values["local_day"],
        local_time=final_values["local_time"],
        time_zone=final_values["time_zone"],
        state=final_values["state"],
        time_disambiguation=time_disambiguation,
        existing_utc_instant=None if local_fields_changed else deadline.utc_instant,
    )

    deadline.kind = final_values["kind"]
    deadline.local_year = resolved.local_year
    deadline.local_month = resolved.local_month
    deadline.local_day = resolved.local_day
    deadline.local_time = resolved.local_time
    deadline.time_zone = resolved.time_zone
    deadline.utc_instant = resolved.utc_instant
    deadline.state = resolved.state
    deadline.source_snippet = final_values["source_snippet"]
    try:
        cancel_pending_notifications(db, user_id=user_id, deadline_id=deadline_id)
        db.commit()
        db.refresh(deadline)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    return deadline


def delete_deadline(db: ORMSession, *, user_id: UUID, deadline_id: UUID) -> None:
    deadline = _get_deadline(db, user_id=user_id, deadline_id=deadline_id)
    try:
        cancel_pending_notifications(db, user_id=user_id, deadline_id=deadline_id)
        db.delete(deadline)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc


def _get_document(db: ORMSession, *, user_id: UUID, document_id: UUID) -> Document:
    try:
        document = db.scalar(
            select(Document).where(
                Document.id == document_id,
                Document.user_id == user_id,
            )
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    if document is None:
        raise _not_found("document")
    return document


def _ensure_deadline_in_opportunity(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID,
    deadline_id: UUID,
) -> None:
    try:
        matched = db.scalar(
            select(Deadline.id).where(
                Deadline.id == deadline_id,
                Deadline.opportunity_id == opportunity_id,
                Deadline.user_id == user_id,
            )
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    if matched is None:
        raise _not_found("deadline")


def list_documents(db: ORMSession, *, user_id: UUID, opportunity_id: UUID) -> list[Document]:
    _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)
    statement = (
        select(Document)
        .where(
            Document.user_id == user_id,
            Document.opportunity_id == opportunity_id,
        )
        .order_by(Document.sort_order.asc(), Document.created_at.asc(), Document.id.asc())
    )
    try:
        return list(db.scalars(statement).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc


def create_document(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID,
    name: str,
    required: bool,
    is_complete: bool,
    sort_order: int,
    deadline_id: UUID | None = None,
) -> Document:
    _get_opportunity(db, user_id=user_id, opportunity_id=opportunity_id)
    if deadline_id is not None:
        _ensure_deadline_in_opportunity(
            db,
            user_id=user_id,
            opportunity_id=opportunity_id,
            deadline_id=deadline_id,
        )
    document = Document(
        user_id=user_id,
        opportunity_id=opportunity_id,
        deadline_id=deadline_id,
        name=name,
        required=required,
        is_complete=is_complete,
        sort_order=sort_order,
    )
    try:
        db.add(document)
        db.commit()
        db.refresh(document)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    return document


def update_document(
    db: ORMSession,
    *,
    user_id: UUID,
    document_id: UUID,
    changes: Mapping[str, Any],
) -> Document:
    unknown = set(changes) - DOCUMENT_UPDATE_FIELDS
    if unknown:
        raise _validation_error(
            "unknown_update_field",
            "One or more update fields are not allowed.",
            {"fields": sorted(unknown)},
        )
    for required_field in ("name", "required", "is_complete", "sort_order"):
        if required_field in changes and changes[required_field] is None:
            raise _validation_error(
                "validation_error",
                f"{required_field} cannot be null.",
                {"field": required_field},
            )

    document = _get_document(db, user_id=user_id, document_id=document_id)
    if "deadline_id" in changes and changes["deadline_id"] is not None:
        _ensure_deadline_in_opportunity(
            db,
            user_id=user_id,
            opportunity_id=document.opportunity_id,
            deadline_id=changes["deadline_id"],
        )
    for field, value in changes.items():
        setattr(document, field, value)
    try:
        if changes:
            db.commit()
            db.refresh(document)
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
    return document


def delete_document(db: ORMSession, *, user_id: UUID, document_id: UUID) -> None:
    document = _get_document(db, user_id=user_id, document_id=document_id)
    try:
        db.delete(document)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _unavailable() from exc
