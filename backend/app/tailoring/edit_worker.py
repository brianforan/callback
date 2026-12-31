"""Works through requests to edit baselines, one at a time, from the tailor worker's loop.

For each: send the baselines and the request to the tailor service, apply the edits it answers
with, and compile each result. A baseline whose edits don't apply or compile is tried once more
with the reasons. Nothing is saved over a baseline here: the result waits for its owner's review
(app.routers.resume_edits).
"""

import logging
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Resume, ResumeEdit, TailorStatus, utcnow
from app.resumes.edits import apply_edits, text_changes
from app.schemas import CompileServiceResult, ResumeEditItem, ResumeEditServiceResult
from app.workers import TailorUnavailable, claim_oldest, post_json, run_safely

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
_MAX_REASON = 1_000
# The tailor service takes at most this many lines of feedback.
_MAX_FEEDBACK_LINES = 20
# Extra minutes beyond the model calls' timeouts, for compiling up to three resumes twice.
_STALE_MARGIN = timedelta(minutes=15)

EditRequest = Callable[[dict[str, Any]], ResumeEditServiceResult]
CompileTex = Callable[[str], CompileServiceResult]


def http_editor(client: httpx.Client) -> EditRequest:
    def edit(payload: dict[str, Any]) -> ResumeEditServiceResult:
        return post_json(client, "/resume-edit", payload, ResumeEditServiceResult)

    return edit


def claim_next_edit(db: Session) -> ResumeEdit | None:
    return claim_oldest(db, ResumeEdit)


def _finish(edit: ResumeEdit, status: TailorStatus, note: str) -> None:
    edit.status = status.value
    edit.note = note
    edit.finished_at = utcnow()


def fail_stale_edits(db: Session, now: datetime, timeout_seconds: float) -> int:
    """Fail requests left running by a worker that stopped, so they don't hang forever."""
    cutoff = now - timedelta(seconds=timeout_seconds * MAX_ATTEMPTS) - _STALE_MARGIN
    stale = db.scalars(
        select(ResumeEdit).where(
            ResumeEdit.status == TailorStatus.RUNNING.value, ResumeEdit.started_at < cutoff
        )
    ).all()
    for edit in stale:
        logger.warning("Resume edit %s was abandoned while running", edit.id)
        _finish(edit, TailorStatus.FAILED, "Editing stopped before it finished. Try again.")
    db.commit()
    return len(stale)


def _add_cost(edit: ResumeEdit, usage: dict[str, Any], cost_usd: float) -> None:
    total: Counter[str] = Counter(edit.usage or {})
    total.update({name: int(count or 0) for name, count in usage.items()})
    edit.usage = dict(total)
    edit.cost_usd = round((edit.cost_usd or 0.0) + cost_usd, 6)


def _gather(db: Session, edit: ResumeEdit) -> tuple[list[ResumeEditItem], dict[str, str]]:
    """The request's items as they stand now, and the source of each that can be edited, by
    the short id the model sees."""
    items = [ResumeEditItem.model_validate(item) for item in edit.items]
    sources = {}
    for number, item in enumerate(items, start=1):
        resume = db.get(Resume, item.resume_id)
        if (
            resume is None
            or resume.user_id != edit.user_id
            or not resume.is_variant
            or resume.source_format != "tex"
        ):
            item.reasons = ["It's no longer a .tex baseline."]
            continue
        item.label = resume.label
        item.base_sha256 = resume.content_sha256
        item.previous_pages = resume.pdf_pages
        sources[str(number)] = resume.source_tex
    return items, sources


def _try_item(
    item: ResumeEditItem,
    source: str,
    result: ResumeEditServiceResult,
    key: str,
    compile_tex: CompileTex,
) -> None:
    """Fill the item from the model's answer: the new source, or why it can't be used. Raises
    TailorUnavailable when the compiler can't be reached."""
    answer = next((resume for resume in result.resumes if resume.id == key), None)
    if answer is None:
        item.reasons = ["The model left this resume out of its answer."]
        return
    text, reasons = apply_edits(source, answer.edits, get_settings().max_resume_bytes)
    if not reasons and text != source:
        compiled = compile_tex(text)
        if compiled.ok and compiled.pages:
            item.source_tex = text
            item.pages = compiled.pages
            item.changes = text_changes(source, text)
            item.changelog = answer.changelog
        else:
            reasons = compiled.reasons or ["It didn't compile."]
    item.reasons = [reason[:_MAX_REASON] for reason in reasons]


def run_edit(db: Session, edit: ResumeEdit, send: EditRequest, compile_tex: CompileTex) -> None:
    items, sources = _gather(db, edit)
    # End the read transaction, so nothing is held open during the slow calls.
    db.commit()
    note = ""
    for _ in range(MAX_ATTEMPTS):
        waiting = {
            str(number): item
            for number, item in enumerate(items, start=1)
            if str(number) in sources
        }
        if not waiting:
            break
        feedback = [
            f"Resume {key}: {reason}" for key, item in waiting.items() for reason in item.reasons
        ]
        try:
            result = send(
                {
                    "instruction": edit.instruction,
                    "resumes": [{"id": key, "tex": sources[key]} for key in waiting],
                    "feedback": feedback[:_MAX_FEEDBACK_LINES],
                }
            )
            _add_cost(edit, result.usage.model_dump(), result.cost_usd)
            db.commit()
            note = result.note
            for key, item in waiting.items():
                _try_item(item, sources[key], result, key, compile_tex)
                if not item.reasons:
                    # Done: changed and compiled, or nothing to change.
                    del sources[key]
        except TailorUnavailable as exc:
            if exc.spent:
                # Model calls are billed even when their answer can't be used.
                _add_cost(edit, exc.spent.get("usage") or {}, float(exc.spent.get("cost_usd") or 0))
            for key in sources:
                waiting[key].reasons = [str(exc)]
            break
    edit.items = [item.model_dump(mode="json") for item in items]
    failed = all(item.reasons for item in items)
    _finish(edit, TailorStatus.FAILED if failed else TailorStatus.DONE, note)
    db.commit()
    logger.info("Resume edit %s finished as %s", edit.id, edit.status)


def run_edit_safely(
    db: Session, edit: ResumeEdit, send: EditRequest, compile_tex: CompileTex
) -> None:
    run_safely(
        db,
        f"Resume edit {edit.id}",
        lambda: run_edit(db, edit, send, compile_tex),
        lambda: _finish(
            edit, TailorStatus.FAILED, "Something went wrong while editing. Try again."
        ),
    )
