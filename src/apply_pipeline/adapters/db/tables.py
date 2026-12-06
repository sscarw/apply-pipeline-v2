from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class VacancyRow(Base):
    __tablename__ = "vacancies"

    __table_args__ = (
        UniqueConstraint(
            "source",
            "external_id",
        ),
        # Archiving looks for a source's vacancies not seen for a while.
        Index(
            "ix_vacancies_source_last_seen_at",
            "source",
            "last_seen_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
    )

    source: Mapped[str] = mapped_column(
        String(20),
    )

    external_id: Mapped[str] = mapped_column(
        String(64),
    )

    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)

    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    location: Mapped[str | None] = mapped_column(Text)
    salary_text: Mapped[str | None] = mapped_column(Text)

    # Vacancy.content_hash of the stored text. NULL only for rows stored before
    # ingest existed (block 8); the next sighting fills it without reporting a change.
    content_hash: Mapped[str | None] = mapped_column(String(64))

    # The last collection run that returned this vacancy; drives archiving.
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Set when the vacancy has not been seen for a while; cleared when it reappears.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # When the full details were last read. A source that needs a request per
    # vacancy skips the ones read recently; NULL for rows stored before that.
    content_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
    )

    email: Mapped[str] = mapped_column(
        String(320),
        unique=True,
        nullable=False,
    )

    language: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
    )

    monthly_budget_usd: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )


class CandidateProfileRow(Base):
    __tablename__ = "candidate_profiles"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "version",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )


class MatchRow(Base):
    __tablename__ = "matches"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "vacancy_id",
        ),
        Index(
            "ix_matches_user_id_status",
            "user_id",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    vacancy_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "vacancies.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    score_value: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    scored_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    unknown_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    profile_version: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    blocked_by: Mapped[list[str] | None] = mapped_column(
        ARRAY(Text),
        nullable=True,
    )

    vacancy_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    score_stale: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    vacancy: Mapped["VacancyRow"] = relationship(
        lazy="raise",
    )

    history: Mapped[list["MatchStatusChangeRow"]] = relationship(
        back_populates="match",
        cascade="all, delete-orphan",
        order_by=lambda: (
            MatchStatusChangeRow.changed_at,
            MatchStatusChangeRow.id,
        ),
    )


class JudgeDecisionRow(Base):
    __tablename__ = "judge_decisions"

    __table_args__ = (
        Index(
            "ix_judge_decisions_attempt",
            "match_id",
            "profile_version",
            "prompt_version",
            "vacancy_hash",
        ),
        Index(
            "uq_judge_decisions_success",
            "match_id",
            "profile_version",
            "prompt_version",
            "vacancy_hash",
            unique=True,
            postgresql_where=text("failure IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
    )

    match_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "matches.id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    profile_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    prompt_version: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    vacancy_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    failure: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    results: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
    )

    discarded: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    model_name: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    input_tokens: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    output_tokens: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    cache_read_tokens: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    cost_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6),
        nullable=True,
    )

    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )

    # The worker task or script call that paid for it; matches the `run_id` of its log lines.
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class MatchStatusChangeRow(Base):
    __tablename__ = "match_status_changes"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
    )

    match_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "matches.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    from_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    to_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    match: Mapped["MatchRow"] = relationship(
        back_populates="history",
    )


class SourceRunRow(Base):
    __tablename__ = "source_runs"

    __table_args__ = (
        Index(
            "ix_source_runs_source_started_at",
            "source",
            "started_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
    )

    source: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    inserted: Mapped[int] = mapped_column(Integer, nullable=False)
    updated: Mapped[int] = mapped_column(Integer, nullable=False)
    unchanged: Mapped[int] = mapped_column(Integer, nullable=False)
    seen_without_details: Mapped[int] = mapped_column(Integer, nullable=False)
    archived: Mapped[int] = mapped_column(Integer, nullable=False)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False)
    matches_created: Mapped[int] = mapped_column(Integer, nullable=False)
    matches_marked_changed: Mapped[int] = mapped_column(Integer, nullable=False)
    errors: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    blocked: Mapped[bool] = mapped_column(Boolean, nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
