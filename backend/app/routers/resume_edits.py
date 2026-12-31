"""Premium: ask Claude, in plain words, to change your baselines, review the result, and replace
them with it.

Asking only queues a request. The tailor worker does the work (app.tailoring.edit_worker), and
nothing is saved over a baseline until its owner applies the result here.
"""

import hashlib
import logging
import uuid
from datetime import UTC, date, datetime, time
from http import HTTPStatus

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.app_config import daily_limit
from app.deps import CurrentProfile, CurrentUser, Db
from app.models import TAILOR_ACTIVE, Profile, Resume, ResumeEdit, TailorStatus, User, utcnow
from app.resumes.edits import move_history, old_version
from app.routers.resumes import set_source
from app.schemas import (
    ResumeEditCreate,
    ResumeEditItem,
    ResumeEditItemOut,
    ResumeEditOut,
    ResumeEditStatusOut,
)
from app.scout.limits import Plan

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/resume-edits", tags=["resume edits"])


def _used_today(db: Session, user: User) -> int:
    """Requests made since midnight UTC, finished or not. Failed ones count too."""
    midnight = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
    query = select(func.count(ResumeEdit.id)).where(
        ResumeEdit.user_id == user.id, ResumeEdit.created_at >= midnight
    )
    return db.scalar(query) or 0


def _to_out(edit: ResumeEdit) -> ResumeEditOut:
    items = [ResumeEditItem.model_validate(item) for item in edit.items]
    return ResumeEditOut(
        id=edit.id,
        instruction=edit.instruction,
        status=edit.status,
        note=edit.note,
        items=[
            ResumeEditItemOut(**item.model_dump(exclude={"source_tex", "base_sha256"}))
            for item in items
        ],
        created_at=edit.created_at,
        finished_at=edit.finished_at,
        applied_at=edit.applied_at,
    )


def _status(db: Session, user: User, profile: Profile) -> ResumeEditStatusOut:
    edit = db.scalar(
        select(ResumeEdit)
        .where(ResumeEdit.user_id == user.id, ResumeEdit.profile_id == profile.id)
        .order_by(ResumeEdit.created_at.desc(), ResumeEdit.id.desc())
        .limit(1)
    )
    return ResumeEditStatusOut(
        edit=_to_out(edit) if edit else None,
        used_today=_used_today(db, user),
        daily_limit=daily_limit(db, user, "resume_edit_daily_limit"),
    )


@router.get("", response_model=ResumeEditStatusOut)
def edit_status(user: CurrentUser, profile: CurrentProfile, db: Db) -> ResumeEditStatusOut:
    """The active profile's latest request."""
    return _status(db, user, profile)


@router.post("", response_model=ResumeEditStatusOut, status_code=status.HTTP_202_ACCEPTED)
def request_edit(
    payload: ResumeEditCreate, user: CurrentUser, profile: CurrentProfile, db: Db
) -> ResumeEditStatusOut:
    if user.plan != Plan.PREMIUM:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Editing resumes with Claude is a premium feature"
        )
    wanted = list(dict.fromkeys(payload.resume_ids))
    found = {
        resume.id: resume
        for resume in db.scalars(
            select(Resume).where(Resume.id.in_(wanted), Resume.profile_id == profile.id)
        )
    }
    if len(found) != len(wanted):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resume not found")
    for resume in found.values():
        if not resume.is_variant or resume.source_format != "tex":
            raise HTTPException(
                HTTPStatus.UNPROCESSABLE_CONTENT,
                f"{resume.label} can't be edited here. Only .tex baselines can.",
            )
    active = db.scalar(
        select(ResumeEdit.id).where(
            ResumeEdit.profile_id == profile.id, ResumeEdit.status.in_(TAILOR_ACTIVE)
        )
    )
    if active is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Your last request is still being worked on")
    limit = daily_limit(db, user, "resume_edit_daily_limit")
    if limit is not None and _used_today(db, user) >= limit:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"You've used all {limit} resume edits for today. They reset at midnight UTC.",
        )
    edit = ResumeEdit(
        user_id=user.id,
        profile_id=profile.id,
        instruction=payload.instruction,
        status=TailorStatus.QUEUED.value,
        items=[
            ResumeEditItem(resume_id=resume_id, label=found[resume_id].label).model_dump(
                mode="json"
            )
            for resume_id in wanted
        ],
    )
    db.add(edit)
    db.commit()
    logger.info("Queued resume edit %s for %d baselines", edit.id, len(wanted))
    return _status(db, user, profile)


@router.post("/{edit_id}/apply", response_model=ResumeEditStatusOut)
def apply_edit(
    edit_id: uuid.UUID, user: CurrentUser, profile: CurrentProfile, db: Db
) -> ResumeEditStatusOut:
    """Replace every baseline the request changed, or none of them if any can't be.

    Each baseline keeps its id, name and rules. What it was stays as another version, which
    past applications move to, so they still show what was sent.
    """
    edit = db.scalar(
        select(ResumeEdit)
        .where(ResumeEdit.id == edit_id, ResumeEdit.user_id == user.id)
        # Locked, so a double click can't apply it twice.
        .with_for_update()
    )
    if edit is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")
    if edit.applied_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "These changes were already saved")
    items = [ResumeEditItem.model_validate(item) for item in edit.items]
    ready = [item for item in items if item.source_tex is not None]
    if edit.status != TailorStatus.DONE.value or not ready:
        raise HTTPException(status.HTTP_409_CONFLICT, "There are no changes to save")
    for item in ready:
        resume = db.scalar(
            select(Resume)
            .where(Resume.id == item.resume_id, Resume.user_id == user.id)
            .with_for_update()
        )
        if (
            resume is None
            or not resume.is_variant
            or resume.content_sha256 != item.base_sha256
            or item.source_tex is None
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{item.label} has changed since this request, so nothing was saved. Ask again.",
            )
        digest = hashlib.sha256(item.source_tex.encode("utf-8")).hexdigest()
        taken = db.scalar(
            select(Resume.label).where(
                Resume.profile_id == resume.profile_id, Resume.content_sha256 == digest
            )
        )
        if taken is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{taken} already has exactly the content {item.label} would get, so nothing "
                "was saved.",
            )
        old = old_version(resume, date.today())
        set_source(resume, item.source_tex, digest)
        # The baseline lets go of its old content before the copy takes it.
        db.flush()
        db.add(old)
        db.flush()
        move_history(db, resume, old)
    edit.applied_at = utcnow()
    db.commit()
    logger.info("Applied resume edit %s to %d baselines", edit.id, len(ready))
    return _status(db, user, profile)
