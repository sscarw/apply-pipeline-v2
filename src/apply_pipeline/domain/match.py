from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from apply_pipeline.domain.errors import (
    InvalidMatchError,
    InvalidTransitionError,
    InvalidVacancyError,
)
from apply_pipeline.domain.models import split_vacancy_key
from apply_pipeline.domain.scoring import MatchScore
from apply_pipeline.domain.transitions import MatchStatus, can_transition

# Statuses the system gives; every other status after `new` is the user's choice.
SYSTEM_SORTED_STATUSES = frozenset({MatchStatus.JUDGED, MatchStatus.FILTERED_OUT})
# Statuses whose score is worth paying for again when the vacancy changes.
REJUDGE_STATUSES = SYSTEM_SORTED_STATUSES | {MatchStatus.SHORTLISTED}


@dataclass(frozen=True, slots=True)
class StatusChange:
    from_status: MatchStatus
    to_status: MatchStatus
    changed_at: datetime
    reason: str | None = None


@dataclass(slots=True)
class Match:
    user_id: UUID
    vacancy_key: str
    created_at: datetime
    status: MatchStatus = MatchStatus.NEW
    history: list[StatusChange] = field(default_factory=list)
    score: MatchScore | None = None
    profile_version: int | None = None
    # Set when the vacancy text changed after the match was judged: the UI shows a
    # "vacancy changed" badge until the user has seen it.
    vacancy_changed_at: datetime | None = None
    # The score was given for an older text of the vacancy; the judge scores it again.
    score_stale: bool = False

    def __post_init__(self) -> None:
        try:
            split_vacancy_key(self.vacancy_key)
        except InvalidVacancyError as error:
            raise InvalidMatchError(f"Invalid vacancy key: {self.vacancy_key!r}.") from error

        if self.created_at.tzinfo is None or self.created_at.utcoffset() is None:
            raise InvalidMatchError("created_at must be timezone-aware.")

        if (self.score is None) != (self.profile_version is None):
            raise InvalidMatchError("Score and profile version must be set together.")

        if self.profile_version is not None and self.profile_version < 1:
            raise InvalidMatchError("Profile version must be at least 1.")

        if self.score_stale and self.score is None:
            raise InvalidMatchError("Only a scored match can have a stale score.")

        changed_at = self.vacancy_changed_at
        if changed_at is not None and (changed_at.tzinfo is None or changed_at.utcoffset() is None):
            raise InvalidMatchError("vacancy_changed_at must be timezone-aware.")

    def change_status(
        self,
        new_status: MatchStatus,
        *,
        now: datetime,
        reason: str | None = None,
    ) -> None:
        if not can_transition(self.status, new_status):
            raise InvalidTransitionError(
                self.status,
                new_status,
            )

        if now.tzinfo is None or now.utcoffset() is None:
            raise InvalidMatchError("now must be timezone-aware.")

        old_status = self.status
        self.status = new_status

        self.history.append(
            StatusChange(
                from_status=old_status,
                to_status=new_status,
                changed_at=now,
                reason=reason,
            )
        )

    def record_score(
        self,
        score: MatchScore,
        *,
        profile_version: int,
        now: datetime,
    ) -> None:
        if profile_version < 1:
            raise InvalidMatchError("Profile version must be at least 1.")

        if score.is_blocked:
            new_status = MatchStatus.FILTERED_OUT
            reason = f"blocked by: {', '.join(score.blocked_by)}"
        else:
            new_status = MatchStatus.JUDGED
            reason = f"score {score.value}"

        self.change_status(
            new_status,
            now=now,
            reason=reason,
        )

        self.score = score
        self.profile_version = profile_version

    def rescore(
        self,
        score: MatchScore,
        *,
        profile_version: int,
        now: datetime,
    ) -> None:
        """Replace a stale score after the vacancy changed.

        A match the system sorted (judged or filtered out) moves to whatever the new
        score says. A status the user chose (shortlisted, applied...) stays: the
        "vacancy changed" badge and the new score tell them what happened.
        """
        if not self.score_stale:
            raise InvalidMatchError("Only a stale score can be replaced.")

        if profile_version < 1:
            raise InvalidMatchError("Profile version must be at least 1.")

        if now.tzinfo is None or now.utcoffset() is None:
            raise InvalidMatchError("now must be timezone-aware.")

        if self.status in SYSTEM_SORTED_STATUSES:
            new_status = MatchStatus.FILTERED_OUT if score.is_blocked else MatchStatus.JUDGED
            if new_status is not self.status:
                # Not a user's move, so it is not checked against ALLOWED_TRANSITIONS.
                self.history.append(
                    StatusChange(
                        from_status=self.status,
                        to_status=new_status,
                        changed_at=now,
                        reason=f"re-judged after the vacancy changed: score {score.value}",
                    )
                )
                self.status = new_status

        self.score = score
        self.profile_version = profile_version
        self.score_stale = False
