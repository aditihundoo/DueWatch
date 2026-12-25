"""Authenticated, user-scoped opportunity and deadline CRUD endpoints."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)
from sqlalchemy.orm import Session as ORMSession

from app.api.v1.auth import require_auth
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.domain.deadlines import TimeDisambiguation
from app.domain.deadlines import requires_time_zone_confirmation as time_zone_needs_confirmation
from app.services.auth import (
    CSRF_COOKIE,
    CSRF_HEADER,
    AuthContext,
    verify_state_change,
)
from app.services.opportunities import (
    DeadlineInput,
    DocumentInput,
    TrackerError,
    archive_opportunity,
    create_deadline,
    create_document,
    create_opportunity,
    delete_deadline,
    delete_document,
    get_dashboard,
    get_opportunity,
    list_deadlines,
    list_documents,
    list_opportunities,
    update_deadline,
    update_document,
    update_opportunity,
)

router = APIRouter(tags=["tracker"])

OpportunityStatus = Literal[
    "interested",
    "preparing",
    "submitted",
    "result_awaited",
    "accepted",
    "rejected",
    "closed",
]
DeadlineKind = Literal["opens", "early", "final", "documents", "result"]
DeadlineState = Literal["suggested", "confirmed"]

MAX_TAGS = 25
MAX_TAG_LENGTH = 50
MAX_OPPORTUNITY_DEADLINES = 100
MAX_OPPORTUNITY_DOCUMENTS = 200
MAX_DOCUMENT_SORT_ORDER = 1_000_000


@contextmanager
def _db_session() -> Iterator[ORMSession]:
    try:
        factory = get_session_factory()
    except RuntimeError as exc:
        raise TrackerError(
            status_code=503,
            code="service_unavailable",
            message="The tracker service is temporarily unavailable. Please try again.",
        ) from exc
    with factory() as db:
        yield db


def require_state_change_auth(
    request: Request,
    auth: Annotated[AuthContext, Depends(require_auth)],
) -> AuthContext:
    """Require a signed-in session plus the origin and double-submit CSRF checks."""
    settings = get_settings()
    verify_state_change(
        origin=request.headers.get("origin"),
        sec_fetch_site=request.headers.get("sec-fetch-site"),
        csrf_cookie=request.cookies.get(CSRF_COOKIE),
        csrf_header=request.headers.get(CSRF_HEADER),
        expected_csrf_hash=auth.session.csrf_token_hash,
        allowed_origins=settings.allowed_origin_list,
    )
    return auth


AuthDep = Annotated[AuthContext, Depends(require_auth)]
MutationAuthDep = Annotated[AuthContext, Depends(require_state_change_auth)]


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _blank_to_none(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


class _OpportunityPayload(_StrictRequest):
    @field_validator(
        "organisation",
        "type",
        "notes",
        "source_url",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _normalise_optional_text(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("tags", mode="after", check_fields=False)
    @classmethod
    def _dedupe_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        seen: set[str] = set()
        deduped: list[str] = []
        for tag in value:
            if tag not in seen:
                seen.add(tag)
                deduped.append(tag)
        return deduped


TitleText = Annotated[str, Field(min_length=1, max_length=300)]
OrganisationText = Annotated[str, Field(max_length=300)]
TypeText = Annotated[str, Field(max_length=100)]
TagText = Annotated[str, Field(min_length=1, max_length=MAX_TAG_LENGTH)]
NotesText = Annotated[str, Field(max_length=10_000)]
SourceUrlText = Annotated[str, Field(max_length=2_048)]
TagList = Annotated[list[TagText], Field(max_length=MAX_TAGS)]


class _DeadlinePayload(_StrictRequest):
    time_disambiguation: TimeDisambiguation | None = None

    @field_validator("time_zone", "source_snippet", mode="before", check_fields=False)
    @classmethod
    def _normalise_optional_text(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("local_time", mode="after", check_fields=False)
    @classmethod
    def _reject_offset_local_time(cls, value: time | None) -> time | None:
        if value is not None and value.tzinfo is not None:
            raise ValueError("local_time must not include a UTC offset or time zone.")
        return value


TimeZoneText = Annotated[str, Field(max_length=64)]
SourceSnippetText = Annotated[str, Field(max_length=4_000)]
DocumentName = Annotated[str, Field(min_length=1, max_length=300)]
DocumentSortOrder = Annotated[int, Field(ge=0, le=MAX_DOCUMENT_SORT_ORDER)]


class DeadlineCreate(_DeadlinePayload):
    kind: DeadlineKind
    local_year: int | None = Field(default=None, ge=1, le=9999)
    local_month: int = Field(ge=1, le=12)
    local_day: int = Field(ge=1, le=31)
    local_time: time | None = None
    time_zone: TimeZoneText | None = None
    state: DeadlineState = "suggested"
    source_snippet: SourceSnippetText | None = None


class DeadlineUpdate(_DeadlinePayload):
    kind: DeadlineKind | None = None
    local_year: int | None = Field(default=None, ge=1, le=9999)
    local_month: int | None = Field(default=None, ge=1, le=12)
    local_day: int | None = Field(default=None, ge=1, le=31)
    local_time: time | None = None
    time_zone: TimeZoneText | None = None
    state: DeadlineState | None = None
    source_snippet: SourceSnippetText | None = None

    @model_validator(mode="after")
    def _reject_null_required_fields(self) -> DeadlineUpdate:
        for field_name in ("kind", "local_month", "local_day", "state"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class DocumentCreate(_StrictRequest):
    name: DocumentName
    required: bool = True
    is_complete: bool = False
    sort_order: DocumentSortOrder = 0
    deadline_id: UUID | None = None


class DocumentInlineCreate(_StrictRequest):
    name: DocumentName
    required: bool = True
    is_complete: bool = False
    sort_order: DocumentSortOrder = 0
    deadline_index: int | None = Field(default=None, ge=0, le=MAX_OPPORTUNITY_DEADLINES - 1)


class DocumentUpdate(_StrictRequest):
    name: DocumentName | None = None
    required: bool | None = None
    is_complete: bool | None = None
    sort_order: DocumentSortOrder | None = None
    deadline_id: UUID | None = None

    @model_validator(mode="after")
    def _reject_null_required_fields(self) -> DocumentUpdate:
        for field_name in ("name", "required", "is_complete", "sort_order"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class OpportunityCreate(_OpportunityPayload):
    title: TitleText
    organisation: OrganisationText | None = None
    type: TypeText | None = None
    status: OpportunityStatus = "interested"
    tags: TagList = Field(default_factory=list)
    notes: NotesText | None = None
    source_url: SourceUrlText | None = None
    deadlines: list[DeadlineCreate] = Field(
        default_factory=list, max_length=MAX_OPPORTUNITY_DEADLINES
    )
    documents: list[DocumentInlineCreate] = Field(
        default_factory=list, max_length=MAX_OPPORTUNITY_DOCUMENTS
    )


class OpportunityUpdate(_OpportunityPayload):
    title: TitleText | None = None
    organisation: OrganisationText | None = None
    type: TypeText | None = None
    status: OpportunityStatus | None = None
    tags: TagList | None = None
    notes: NotesText | None = None
    source_url: SourceUrlText | None = None

    @model_validator(mode="after")
    def _reject_null_required_fields(self) -> OpportunityUpdate:
        for field_name in ("title", "status", "tags"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class OpportunityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    organisation: str | None
    type: str | None
    status: OpportunityStatus
    tags: list[str]
    notes: str | None
    source_url: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OpportunityListResponse(BaseModel):
    items: list[OpportunityResponse]
    next_cursor: str | None = None


class DeadlineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    opportunity_id: UUID
    kind: DeadlineKind
    local_year: int | None
    local_month: int
    local_day: int
    local_time: time | None
    time_zone: str | None
    utc_instant: datetime | None
    state: DeadlineState
    source_snippet: str | None
    created_at: datetime
    updated_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def requires_time_zone_confirmation(self) -> bool:
        return time_zone_needs_confirmation(self.time_zone)


class DeadlineListResponse(BaseModel):
    items: list[DeadlineResponse]
    next_cursor: str | None = None


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    opportunity_id: UUID
    deadline_id: UUID | None
    name: str
    required: bool
    is_complete: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]


class DashboardItemResponse(OpportunityResponse):
    deadlines: list[DeadlineResponse]


class DashboardResponse(BaseModel):
    items: list[DashboardItemResponse]
    truncated: bool


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("/dashboard", response_model=DashboardResponse)
def dashboard_endpoint(
    response: Response,
    auth: AuthDep,
) -> DashboardResponse:
    _no_store(response)
    with _db_session() as db:
        rows, truncated = get_dashboard(db, user_id=auth.user.id)
        items = [
            DashboardItemResponse(
                **OpportunityResponse.model_validate(opportunity).model_dump(),
                deadlines=[DeadlineResponse.model_validate(deadline) for deadline in deadlines],
            )
            for opportunity, deadlines in rows
        ]
        return DashboardResponse(items=items, truncated=truncated)


@router.get("/opportunities", response_model=OpportunityListResponse)
def list_opportunities_endpoint(
    response: Response,
    auth: AuthDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    include_archived: bool = False,
) -> OpportunityListResponse:
    _no_store(response)
    with _db_session() as db:
        items, next_cursor = list_opportunities(
            db,
            user_id=auth.user.id,
            limit=limit,
            cursor=cursor,
            include_archived=include_archived,
        )
        return OpportunityListResponse(
            items=[OpportunityResponse.model_validate(item) for item in items],
            next_cursor=next_cursor,
        )


@router.post(
    "/opportunities",
    response_model=OpportunityResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_opportunity_endpoint(
    payload: OpportunityCreate,
    response: Response,
    auth: MutationAuthDep,
) -> OpportunityResponse:
    _no_store(response)
    with _db_session() as db:
        opportunity = create_opportunity(
            db,
            user_id=auth.user.id,
            title=payload.title,
            organisation=payload.organisation,
            type=payload.type,
            status=payload.status,
            tags=payload.tags,
            notes=payload.notes,
            source_url=payload.source_url,
            deadlines=[
                DeadlineInput(
                    kind=item.kind,
                    local_year=item.local_year,
                    local_month=item.local_month,
                    local_day=item.local_day,
                    local_time=item.local_time,
                    time_zone=item.time_zone,
                    state=item.state,
                    source_snippet=item.source_snippet,
                    time_disambiguation=item.time_disambiguation,
                )
                for item in payload.deadlines
            ],
            documents=[
                DocumentInput(
                    name=item.name,
                    required=item.required,
                    is_complete=item.is_complete,
                    sort_order=item.sort_order,
                    deadline_index=item.deadline_index,
                )
                for item in payload.documents
            ],
        )
        return OpportunityResponse.model_validate(opportunity)


@router.get("/opportunities/{opportunity_id}", response_model=OpportunityResponse)
def get_opportunity_endpoint(
    opportunity_id: UUID,
    response: Response,
    auth: AuthDep,
) -> OpportunityResponse:
    _no_store(response)
    with _db_session() as db:
        opportunity = get_opportunity(db, user_id=auth.user.id, opportunity_id=opportunity_id)
        return OpportunityResponse.model_validate(opportunity)


@router.patch("/opportunities/{opportunity_id}", response_model=OpportunityResponse)
def update_opportunity_endpoint(
    opportunity_id: UUID,
    payload: OpportunityUpdate,
    response: Response,
    auth: MutationAuthDep,
) -> OpportunityResponse:
    _no_store(response)
    changes: dict[str, Any] = payload.model_dump(exclude_unset=True)
    with _db_session() as db:
        opportunity = update_opportunity(
            db,
            user_id=auth.user.id,
            opportunity_id=opportunity_id,
            changes=changes,
        )
        return OpportunityResponse.model_validate(opportunity)


@router.delete("/opportunities/{opportunity_id}", response_model=OpportunityResponse)
def archive_opportunity_endpoint(
    opportunity_id: UUID,
    response: Response,
    auth: MutationAuthDep,
) -> OpportunityResponse:
    """Archive an opportunity by setting ``archived_at``; rows are not hard-deleted."""
    _no_store(response)
    with _db_session() as db:
        opportunity = archive_opportunity(db, user_id=auth.user.id, opportunity_id=opportunity_id)
        return OpportunityResponse.model_validate(opportunity)


@router.get(
    "/opportunities/{opportunity_id}/deadlines",
    response_model=DeadlineListResponse,
)
def list_deadlines_endpoint(
    opportunity_id: UUID,
    response: Response,
    auth: AuthDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> DeadlineListResponse:
    _no_store(response)
    with _db_session() as db:
        items, next_cursor = list_deadlines(
            db,
            user_id=auth.user.id,
            opportunity_id=opportunity_id,
            limit=limit,
            cursor=cursor,
        )
        return DeadlineListResponse(
            items=[DeadlineResponse.model_validate(item) for item in items],
            next_cursor=next_cursor,
        )


@router.post(
    "/opportunities/{opportunity_id}/deadlines",
    response_model=DeadlineResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_deadline_endpoint(
    opportunity_id: UUID,
    payload: DeadlineCreate,
    response: Response,
    auth: MutationAuthDep,
) -> DeadlineResponse:
    _no_store(response)
    with _db_session() as db:
        deadline = create_deadline(
            db,
            user_id=auth.user.id,
            opportunity_id=opportunity_id,
            kind=payload.kind,
            local_year=payload.local_year,
            local_month=payload.local_month,
            local_day=payload.local_day,
            local_time=payload.local_time,
            time_zone=payload.time_zone,
            state=payload.state,
            source_snippet=payload.source_snippet,
            time_disambiguation=payload.time_disambiguation,
        )
        return DeadlineResponse.model_validate(deadline)


@router.patch("/deadlines/{deadline_id}", response_model=DeadlineResponse)
def update_deadline_endpoint(
    deadline_id: UUID,
    payload: DeadlineUpdate,
    response: Response,
    auth: MutationAuthDep,
) -> DeadlineResponse:
    _no_store(response)
    changes: dict[str, Any] = payload.model_dump(
        exclude_unset=True, exclude={"time_disambiguation"}
    )
    with _db_session() as db:
        deadline = update_deadline(
            db,
            user_id=auth.user.id,
            deadline_id=deadline_id,
            changes=changes,
            time_disambiguation=payload.time_disambiguation,
        )
        return DeadlineResponse.model_validate(deadline)


@router.delete(
    "/deadlines/{deadline_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_deadline_endpoint(
    deadline_id: UUID,
    auth: MutationAuthDep,
) -> Response:
    with _db_session() as db:
        delete_deadline(db, user_id=auth.user.id, deadline_id=deadline_id)
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/opportunities/{opportunity_id}/documents",
    response_model=DocumentListResponse,
)
def list_documents_endpoint(
    opportunity_id: UUID,
    response: Response,
    auth: AuthDep,
) -> DocumentListResponse:
    _no_store(response)
    with _db_session() as db:
        items = list_documents(db, user_id=auth.user.id, opportunity_id=opportunity_id)
        return DocumentListResponse(items=[DocumentResponse.model_validate(item) for item in items])


@router.post(
    "/opportunities/{opportunity_id}/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_document_endpoint(
    opportunity_id: UUID,
    payload: DocumentCreate,
    response: Response,
    auth: MutationAuthDep,
) -> DocumentResponse:
    _no_store(response)
    with _db_session() as db:
        document = create_document(
            db,
            user_id=auth.user.id,
            opportunity_id=opportunity_id,
            name=payload.name,
            required=payload.required,
            is_complete=payload.is_complete,
            sort_order=payload.sort_order,
            deadline_id=payload.deadline_id,
        )
        return DocumentResponse.model_validate(document)


@router.patch("/documents/{document_id}", response_model=DocumentResponse)
def update_document_endpoint(
    document_id: UUID,
    payload: DocumentUpdate,
    response: Response,
    auth: MutationAuthDep,
) -> DocumentResponse:
    _no_store(response)
    changes: dict[str, Any] = payload.model_dump(exclude_unset=True)
    with _db_session() as db:
        document = update_document(
            db,
            user_id=auth.user.id,
            document_id=document_id,
            changes=changes,
        )
        return DocumentResponse.model_validate(document)


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_document_endpoint(
    document_id: UUID,
    auth: MutationAuthDep,
) -> Response:
    with _db_session() as db:
        delete_document(db, user_id=auth.user.id, document_id=document_id)
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers={"Cache-Control": "no-store"},
    )
