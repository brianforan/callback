"""Changing baselines the way their owner asked: applying the model's find-and-replace edits,
showing what really changed, and replacing a baseline while keeping the version it had.

Plain rules, no model calls. app.tailoring.edit_worker gets the edits, app.routers.resume_edits
saves them once the owner has reviewed them.
"""

import logging
from collections.abc import Sequence
from datetime import date
from difflib import SequenceMatcher

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Application, RejectAnalysis, Resume
from app.schemas import TextChange, TextEdit

logger = logging.getLogger(__name__)

_MARKERS = ("\\documentclass", "\\begin{document}", "\\end{document}")
_QUOTED = 80
_MAX_LABEL = 120


def _quote(text: str) -> str:
    line = " ".join(text.split())
    return f'"{line[:_QUOTED]}…"' if len(line) > _QUOTED else f'"{line}"'


def apply_edits(source: str, edits: Sequence[TextEdit], max_bytes: int) -> tuple[str, list[str]]:
    """The source with every edit made, in order, and why it can't be used (empty when it can)."""
    text = source
    reasons = []
    for edit in edits:
        found = text.count(edit.old) if edit.old.strip() else 0
        if found == 1:
            text = text.replace(edit.old, edit.new)
        elif not edit.old.strip():
            reasons.append("An edit didn't say which text to replace.")
        elif found == 0:
            reasons.append(f"{_quote(edit.old)} isn't in the resume exactly as written.")
        else:
            reasons.append(
                f"{_quote(edit.old)} appears {found} times. Include more of the text around it."
            )
    if reasons:
        return text, reasons
    if "\x00" in text or not all(marker in text for marker in _MARKERS if marker in source):
        reasons.append("The edited resume is no longer a complete LaTeX document.")
    if len(text.encode("utf-8")) > max_bytes:
        reasons.append("The edited resume is too large to save.")
    return text, reasons


def text_changes(before: str, after: str) -> list[TextChange]:
    """The lines that differ, compared in code, so a review never relies on the model's word."""
    old, new = before.splitlines(), after.splitlines()
    matcher = SequenceMatcher(a=old, b=new, autojunk=False)
    return [
        TextChange(before="\n".join(old[a:b]), after="\n".join(new[c:d]))
        for tag, a, b, c, d in matcher.get_opcodes()
        if tag != "equal"
    ]


def old_version(resume: Resume, today: date) -> Resume:
    """A copy of the baseline as it is now, for All versions. The caller adds it once the
    baseline has its new content, since a profile holds each content once."""
    suffix = f" (before edit {today.isoformat()})"
    return Resume(
        user_id=resume.user_id,
        profile_id=resume.profile_id,
        label=resume.label[: _MAX_LABEL - len(suffix)] + suffix,
        filename=resume.filename,
        source_format=resume.source_format,
        source_tex=resume.source_tex,
        plain_text=resume.plain_text,
        word_count=resume.word_count,
        content_sha256=resume.content_sha256,
        is_variant=False,
        variant_rules={},
        pdf=resume.pdf,
        pdf_pages=resume.pdf_pages,
        pdf_error=resume.pdf_error,
        created_at=resume.created_at,
    )


def move_history(db: Session, resume: Resume, old: Resume) -> None:
    """Point what was sent, or suggested, before the edit at the version it really was.

    Staged postings stay with the baseline, since they haven't been sent yet.
    """
    sent = select(Application.id).where(Application.resume_id == resume.id)
    # The reports first, since they're found through the applications about to move.
    db.execute(
        update(RejectAnalysis)
        .where(RejectAnalysis.resume_id == resume.id, RejectAnalysis.application_id.in_(sent))
        .values(resume_id=old.id)
        .execution_options(synchronize_session=False)
    )
    for column in (Application.resume_id, Application.recommended_resume_id):
        db.execute(
            update(Application)
            .where(column == resume.id)
            .values({column: old.id})
            .execution_options(synchronize_session=False)
        )
