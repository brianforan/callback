"""Editing baselines on request: the rules, the worker, the review, and replacing them.

The tailor and compiler services are fakes, so no request reaches them or a model.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_api import create_application
from test_pdf_resumes import make_pdf
from test_scout import _make_premium
from test_tailoring import BASELINE_TEX, FakeCompiler, FakeSender, _compiled, _upload_baseline

from app.models import Application, RejectAnalysis, Resume, ResumeEdit, utcnow
from app.resumes.edits import apply_edits, text_changes
from app.schemas import (
    CompileServiceResult,
    EditedResume,
    ResumeEditServiceResult,
    TailorUsage,
    TextEdit,
)
from app.tailoring.edit_worker import claim_next_edit, fail_stale_edits, run_edit
from app.workers import TailorUnavailable

OLD, NEW = "old@example.com", "new@example.com"
FIRST = BASELINE_TEX.replace("\\begin{document}\n", f"\\begin{{document}}\n{OLD}\n")
SECOND = FIRST.replace("Built Python services", "Built front ends")
SWAP = TextEdit(old=OLD, new=NEW)


def _answer(*edits: list[TextEdit], note: str = "", ids=("1", "2", "3")):
    return ResumeEditServiceResult(
        resumes=[
            EditedResume(id=key, edits=each, changelog=["Changed the email"])
            for key, each in zip(ids, edits, strict=False)
        ],
        note=note,
        usage=TailorUsage(input_tokens=100, output_tokens=10),
        cost_usd=0.01,
    )


def _ask(client, *ids, instruction=f"Change my email to {NEW}"):
    return client.post(
        "/api/resume-edits", json={"instruction": instruction, "resume_ids": list(ids)}
    )


def _run(session_factory, sender, compiler):
    with session_factory() as db:
        run_edit(db, claim_next_edit(db), sender, compiler)


@pytest.fixture
def premium(client, session_factory):
    _make_premium(session_factory)
    return client


@pytest.fixture
def baselines(premium):
    return [
        _upload_baseline(premium, FIRST, "Backend")["id"],
        _upload_baseline(premium, SECOND, "Front end")["id"],
    ]


def _edited(premium, session_factory, ids):
    """A finished request that changed the email on every baseline given. Returns its id."""
    assert _ask(premium, *ids).status_code == 202
    _run(
        session_factory,
        FakeSender(_answer(*[[SWAP]] * len(ids))),
        FakeCompiler(*[_compiled()] * len(ids)),
    )
    return premium.get("/api/resume-edits").json()["edit"]["id"]


# --- Rules ----------------------------------------------------------------------------------


def test_edits_must_match_exactly_once():
    assert apply_edits(FIRST, [SWAP], 65_536) == (FIRST.replace(OLD, NEW), [])

    _, reasons = apply_edits(
        FIRST,
        [
            TextEdit(old="not there", new="x"),
            TextEdit(old="\\item", new="x"),
            TextEdit(old=" ", new="x"),
        ],
        65_536,
    )
    assert "isn't in the resume" in reasons[0]
    assert "appears 3 times" in reasons[1]
    assert "didn't say which text" in reasons[2]


def test_an_edit_cannot_break_the_document_or_outgrow_the_limit():
    cut = [TextEdit(old="\\end{document}", new="")]
    assert "complete LaTeX" in apply_edits(FIRST, cut, 65_536)[1][0]
    assert "too large" in apply_edits(FIRST, [SWAP], 100)[1][0]


def test_changes_are_compared_in_code():
    changes = text_changes("a\nb\nc\n", "a\nB\nc\nd\n")
    assert [(change.before, change.after) for change in changes] == [("b", "B"), ("", "d")]


# --- Asking ---------------------------------------------------------------------------------


def test_only_premium_users_can_ask(client, session_factory):
    baseline = _upload_baseline(client, FIRST)
    assert _ask(client, baseline["id"]).status_code == 403
    _make_premium(session_factory)
    response = _ask(client, baseline["id"])
    assert response.status_code == 202, response.text
    body = response.json()
    assert (body["edit"]["status"], body["used_today"], body["daily_limit"]) == ("queued", 1, 10)
    # One at a time.
    assert _ask(client, baseline["id"]).status_code == 409


def test_only_your_own_tex_baselines(premium, other_client):
    theirs = _upload_baseline(other_client, FIRST)
    assert _ask(premium, theirs["id"]).status_code == 404

    plain = premium.post(
        "/api/resumes", files={"file": ("plain.tex", FIRST.encode(), "application/x-tex")}
    ).json()
    assert _ask(premium, plain["id"]).status_code == 422

    pdf = premium.post(
        "/api/resumes/baselines",
        files={"file": ("cv.pdf", make_pdf(["Jane Example", "Python"]), "application/pdf")},
    )
    assert pdf.status_code == 201, pdf.text
    assert _ask(premium, pdf.json()["id"]).status_code == 422


def test_blank_requests_and_the_daily_limit(premium, baselines, set_config):
    assert _ask(premium, baselines[0], instruction="   ").status_code == 422
    set_config("resume_edit_daily_limit", 0)
    assert _ask(premium, baselines[0]).status_code == 429


# --- The worker -----------------------------------------------------------------------------


def test_a_result_waits_for_review(premium, baselines, session_factory):
    _ask(premium, *baselines)
    sender = FakeSender(_answer([SWAP], [SWAP]))
    compiler = FakeCompiler(_compiled(), _compiled(pages=2))

    _run(session_factory, sender, compiler)

    [payload] = sender.payloads
    assert [resume["tex"] for resume in payload["resumes"]] == [FIRST, SECOND]
    edit = premium.get("/api/resume-edits").json()["edit"]
    assert edit["status"] == "done"
    assert [item["label"] for item in edit["items"]] == ["Backend", "Front end"]
    assert edit["items"][0]["changes"] == [{"before": OLD, "after": NEW}]
    assert edit["items"][1]["pages"] == 2
    assert "source_tex" not in edit["items"][0]
    # Nothing is replaced yet.
    assert premium.get(f"/api/resumes/{baselines[0]}").json()["source_tex"] == FIRST


def test_only_the_baseline_that_failed_is_retried(premium, baselines, session_factory):
    _ask(premium, *baselines)
    sender = FakeSender(
        _answer([SWAP], [TextEdit(old="nowhere", new="x")]), _answer([SWAP], ids=["2"])
    )

    _run(session_factory, sender, FakeCompiler(_compiled(), _compiled()))

    second = sender.payloads[1]
    assert [resume["id"] for resume in second["resumes"]] == ["2"]
    assert second["feedback"] == ['Resume 2: "nowhere" isn\'t in the resume exactly as written.']
    edit = premium.get("/api/resume-edits").json()["edit"]
    assert [item["reasons"] for item in edit["items"]] == [[], []]
    with session_factory() as db:
        assert db.scalar(select(ResumeEdit.cost_usd)) == 0.02


def test_a_result_that_never_compiles_fails_with_the_reason(premium, baselines, session_factory):
    _ask(premium, baselines[0])
    broken = CompileServiceResult(ok=False, reasons=["Undefined control sequence"])

    _run(
        session_factory,
        FakeSender(_answer([SWAP]), _answer([SWAP])),
        FakeCompiler(broken, broken),
    )

    edit = premium.get("/api/resume-edits").json()["edit"]
    assert edit["status"] == "failed"
    assert edit["items"][0]["reasons"] == ["Undefined control sequence"]
    assert premium.post(f"/api/resume-edits/{edit['id']}/apply").status_code == 409


def test_nothing_to_change_keeps_the_models_note(premium, baselines, session_factory):
    _ask(premium, baselines[0], instruction="Change my email")

    _run(session_factory, FakeSender(_answer([], note="What's the new one?")), FakeCompiler())

    edit = premium.get("/api/resume-edits").json()["edit"]
    assert (edit["status"], edit["note"]) == ("done", "What's the new one?")
    assert premium.post(f"/api/resume-edits/{edit['id']}/apply").status_code == 409


def test_an_outage_fails_it_and_keeps_the_cost(premium, baselines, session_factory):
    _ask(premium, baselines[0])
    outage = TailorUnavailable("The model couldn't be reached.", {"usage": {}, "cost_usd": 0.02})

    _run(session_factory, FakeSender(outage), FakeCompiler())

    edit = premium.get("/api/resume-edits").json()["edit"]
    assert edit["status"] == "failed"
    assert edit["items"][0]["reasons"] == ["The model couldn't be reached."]
    with session_factory() as db:
        assert db.scalar(select(ResumeEdit.cost_usd)) == 0.02


def test_a_compiler_outage_keeps_what_was_already_compiled(premium, baselines, session_factory):
    _ask(premium, *baselines)

    _run(
        session_factory,
        FakeSender(_answer([SWAP], [SWAP])),
        FakeCompiler(_compiled(), TailorUnavailable("The compiler couldn't be reached.")),
    )

    edit = premium.get("/api/resume-edits").json()["edit"]
    assert edit["status"] == "done"
    assert [item["reasons"] for item in edit["items"]] == [
        [],
        ["The compiler couldn't be reached."],
    ]


def test_an_abandoned_request_is_failed(premium, baselines, session_factory):
    _ask(premium, baselines[0])
    with session_factory() as db:
        claim_next_edit(db)
        assert fail_stale_edits(db, utcnow(), 60) == 0
        assert fail_stale_edits(db, utcnow() + timedelta(hours=1), 60) == 1
    assert premium.get("/api/resume-edits").json()["edit"]["status"] == "failed"


# --- Replacing ------------------------------------------------------------------------------


def test_applying_replaces_the_baselines_and_keeps_the_old_versions(
    premium, baselines, session_factory
):
    application = create_application(premium, resume_id=baselines[0])
    before = premium.get(f"/api/resumes/{baselines[0]}").json()
    with session_factory() as db:
        row = db.get(Application, uuid.UUID(application["id"]))
        row.recommended_resume_id = uuid.UUID(baselines[0])
        db.add(
            RejectAnalysis(
                user_id=row.user_id,
                application_id=row.id,
                resume_id=row.resume_id,
                status="done",
            )
        )
        db.commit()
    edit_id = _edited(premium, session_factory, baselines)

    response = premium.post(f"/api/resume-edits/{edit_id}/apply")

    assert response.status_code == 200, response.text
    assert response.json()["edit"]["applied_at"] is not None
    after = premium.get(f"/api/resumes/{baselines[0]}").json()
    assert after["source_tex"] == FIRST.replace(OLD, NEW)
    assert (after["label"], after["is_variant"]) == ("Backend", True)
    assert after["variant_rules"] == before["variant_rules"]
    assert after["application_count"] == 0
    # The compile worker makes the new PDF.
    assert after["pdf_pages"] is None
    resumes = premium.get("/api/resumes").json()
    assert len(resumes) == 4
    [old] = [item for item in resumes if item["label"].startswith("Backend (before edit")]
    assert (old["is_variant"], old["application_count"]) == (False, 1)
    assert premium.get(f"/api/resumes/{old['id']}").json()["source_tex"] == FIRST
    # What was suggested and what the report compared move with the application.
    with session_factory() as db:
        row = db.get(Application, uuid.UUID(application["id"]))
        assert str(row.resume_id) == str(row.recommended_resume_id) == old["id"]
        assert str(db.scalar(select(RejectAnalysis.resume_id))) == old["id"]
    # Once only.
    assert premium.post(f"/api/resume-edits/{edit_id}/apply").status_code == 409


def test_a_baseline_changed_since_stops_the_whole_replacement(premium, baselines, session_factory):
    edit_id = _edited(premium, session_factory, baselines)
    newer = SECOND.replace("Helm", "Docker")
    premium.put(f"/api/resumes/{baselines[1]}/source", json={"source_tex": newer})

    response = premium.post(f"/api/resume-edits/{edit_id}/apply")

    assert response.status_code == 409
    assert "Front end has changed" in response.json()["detail"]
    assert premium.get(f"/api/resumes/{baselines[0]}").json()["source_tex"] == FIRST
    assert premium.get(f"/api/resumes/{baselines[1]}").json()["source_tex"] == newer
    with session_factory() as db:
        assert len(db.scalars(select(Resume)).all()) == 2


def test_content_another_version_already_has_is_refused(premium, baselines, session_factory):
    premium.post(
        "/api/resumes",
        files={"file": ("a.tex", FIRST.replace(OLD, NEW).encode(), "application/x-tex")},
        data={"label": "Copy"},
    )
    edit_id = _edited(premium, session_factory, baselines[:1])

    response = premium.post(f"/api/resume-edits/{edit_id}/apply")

    assert response.status_code == 409
    assert "Copy already has" in response.json()["detail"]


def test_requests_are_private(premium, other_client, baselines, session_factory):
    edit_id = _edited(premium, session_factory, baselines[:1])
    assert other_client.get("/api/resume-edits").json()["edit"] is None
    assert other_client.post(f"/api/resume-edits/{edit_id}/apply").status_code == 404
