"""Scout's code gate: what a brief asks of a job, read with no model call, and the plain
filters every run shares (docs/scout_spec.md)."""

import re
from datetime import date

from app.models import PostingLevel, Requirement
from app.postings.parser import technology_requirement
from app.scout.filters import board_location, board_queries, marked_remote, surely_in_us
from app.scout.match import (
    LevelFit,
    MatchSpec,
    StackPlace,
    brief_lines,
    derived_must_have,
    derived_rule_out,
    level_fit,
    parsed_level,
    ruled_out,
    search_titles,
    search_words,
    spec_from_payload,
    stack_passes,
    stack_place,
    title_likes,
    title_names_stack,
    title_words,
)

LARAVEL_SPEC = MatchSpec(("Laravel",), (), frozenset())

POSTING = """About us
We run payments for small shops.

Requirements
- 5+ years of PHP
- Laravel and MySQL

Nice to have
- Kubernetes
- Python is a plus
"""


def _spec(**changes):
    return spec_from_payload({"description": "", **changes})


def test_the_description_names_the_stack_unless_it_rules_it_out():
    assert derived_must_have("Laravel stacks, emphasis on internal tooling.") == ["Laravel"]
    # Most mentioned first, then in the order written.
    assert derived_must_have("Vue or Laravel. Laravel above all, then Vue, then React.") == [
        "Vue",
        "Laravel",
        "React",
    ]
    assert derived_must_have("Laravel work, not Java") == ["Laravel"]
    assert derived_rule_out("Laravel work, not Java and no Kubernetes") == ["Java", "Kubernetes"]
    assert derived_must_have("internal tools for ops teams") == []


def test_saved_lists_win_over_the_description():
    spec = _spec(description="Laravel", must_have=["django", "Django"], levels=["senior", "x"])
    assert spec.must_have == ("Django",)
    assert spec.levels == frozenset({PostingLevel.SENIOR})
    assert _spec(description="Laravel", must_have=[]).strict is False
    # A technology can't be both required and ruled out.
    both = _spec(must_have=["Laravel"], rule_out=["Laravel", "Java"])
    assert both.rule_out == ("Java",)


def test_frameworks_count_their_own_tools():
    assert "Livewire" in LARAVEL_SPEC.stack_terms
    place = stack_place(LARAVEL_SPEC, "Full-stack developer", "We build with Livewire and Alpine.")
    assert place is StackPlace.MENTIONED


def test_the_stack_must_be_named_outside_a_nice_to_have():
    assert stack_place(LARAVEL_SPEC, "Senior Laravel Engineer", "") is StackPlace.TITLE
    assert stack_place(LARAVEL_SPEC, "Backend Engineer", POSTING) is StackPlace.REQUIRED
    nice = POSTING.replace("- Laravel and MySQL", "- MySQL").replace("- Kubernetes", "- Laravel")
    assert stack_place(LARAVEL_SPEC, "Backend Engineer", nice) is StackPlace.NICE_ONLY
    assert not stack_passes(LARAVEL_SPEC, StackPlace.NICE_ONLY)
    assert not stack_passes(LARAVEL_SPEC, StackPlace.NONE)
    assert stack_passes(_spec(must_have=[]), StackPlace.NONE)
    # Named only under "Nice to have", or not at all.
    assert technology_requirement(["Python"], POSTING) is Requirement.NICE_TO_HAVE
    assert technology_requirement(["Go"], POSTING) is None


def test_rule_out_needs_the_job_to_require_it():
    spec = MatchSpec(("Laravel",), ("Kubernetes", "MySQL"), frozenset())
    # Kubernetes is only nice to have, MySQL is required.
    assert ruled_out(spec, "Backend Engineer", POSTING) == "MySQL"
    assert ruled_out(MatchSpec((), ("Kubernetes",), frozenset()), "Engineer", POSTING) is None
    assert ruled_out(MatchSpec((), ("Java",), frozenset()), "Java Engineer", "") == "Java"


def test_levels_allow_one_rung_either_side():
    senior = MatchSpec((), (), frozenset({PostingLevel.SENIOR}))
    assert level_fit(senior, PostingLevel.SENIOR) is LevelFit.EXACT
    assert level_fit(senior, PostingLevel.MID) is LevelFit.NEAR
    assert level_fit(senior, PostingLevel.STAFF) is LevelFit.NEAR
    assert level_fit(senior, PostingLevel.JUNIOR) is LevelFit.OUT
    assert level_fit(senior, PostingLevel.PRINCIPAL) is LevelFit.OUT
    assert level_fit(senior, PostingLevel.MANAGER) is LevelFit.OUT
    assert level_fit(senior, None) is LevelFit.UNKNOWN
    # Nothing picked: any level but intern and manager.
    anything = MatchSpec((), (), frozenset())
    assert level_fit(anything, PostingLevel.PRINCIPAL) is LevelFit.EXACT
    assert level_fit(anything, PostingLevel.INTERN) is LevelFit.OUT
    assert level_fit(anything, PostingLevel.MANAGER) is LevelFit.OUT
    # Learned from "Wrong level", unless asked for outright.
    learned = frozenset({PostingLevel.STAFF})
    assert level_fit(senior, PostingLevel.STAFF, learned) is LevelFit.OUT
    staff = MatchSpec((), (), frozenset({PostingLevel.STAFF}))
    assert level_fit(staff, PostingLevel.STAFF, learned) is LevelFit.EXACT


def test_levels_come_from_the_title_then_the_years_asked():
    assert parsed_level("Senior Laravel Engineer", "") is PostingLevel.SENIOR
    assert parsed_level("Laravel Developer", "Requirements\n- 6+ years of experience") is (
        PostingLevel.SENIOR
    )
    assert parsed_level("Laravel Developer", "Build things.") is None


def test_board_queries_come_from_the_stack_or_the_title_phrases():
    payload = {
        "description": "Laravel and PHP work. Laravel first, Vue is fine.",
        "title_families": ["internal tools", "Clinical Systems"],
    }
    assert board_queries(payload) == ["Laravel", "PHP", "Vue"]
    phrases = {**payload, "must_have": []}
    assert board_queries(phrases) == ['"internal tools"', '"Clinical Systems"']
    assert board_queries({"description": "Anything at all", "title_families": []}) == []
    boundary = {"description": "Anything at all", "boundary_titles": ["brand manager"]}
    assert board_queries(boundary) == ['"brand manager"']


def test_a_wide_net_prefers_the_stack_instead_of_requiring_it():
    wide = _spec(must_have=["Laravel", "Python"], rule_out=["Java"], fit_mode="wide")
    assert (wide.strict, wide.must_have, wide.prefers) == (False, (), ("Laravel", "Python"))
    assert wide.rule_out == ("Java",)
    assert stack_passes(wide, StackPlace.NONE)
    # Still looked for, so a job naming one ranks higher.
    assert stack_place(wide, "Backend Engineer", POSTING) is StackPlace.REQUIRED
    assert (brief_lines(wide)["must_have"], brief_lines(wide)["prefers"]) == (
        [],
        ["Laravel", "Python"],
    )
    for fit_mode in ("balanced", "close"):
        strict = _spec(must_have=["Laravel"], fit_mode=fit_mode)
        assert (strict.strict, strict.prefers) == (True, ())
        assert brief_lines(strict)["must_have"][0] == "Laravel"
        assert brief_lines(strict)["prefers"] == []


def test_a_wide_net_searches_the_boards_for_one_technology_and_two_titles():
    payload = {
        "description": "",
        "must_have": ["Ruby on Rails", "Python"],
        "boundary_titles": ["software engineer", "senior software engineer", "web developer"],
    }
    assert board_queries({**payload, "fit_mode": "wide"}) == [
        "Rails",
        '"software engineer"',
        '"web developer"',
    ]
    assert board_queries({**payload, "fit_mode": "balanced"}) == ["Rails", "Python"]
    untitled = {**payload, "fit_mode": "wide", "boundary_titles": []}
    assert board_queries(untitled) == ["Rails", "Python"]


def _like(patterns, title):
    """Whether SQL's ILIKE would match one of the patterns."""
    return any(
        re.search(".*".join(re.escape(part) for part in pattern.split("%")), title, re.I)
        for pattern in patterns
    )


def test_a_title_holds_every_word_of_a_search_title_in_any_order():
    fits = [
        ("full stack engineer", "Senior Full-Stack Developer (Remote)"),
        ("full stack engineer", "Fullstack Engineer II"),
        ("backend engineer", "Software Engineer, Back End"),
        ("senior software engineer", "Software Developer"),
        ("web developer", "Web Applications Programmer"),
        ("internal tools engineer", "Engineer, Internal Tools"),
    ]
    for phrase, title in fits:
        assert search_words(phrase) <= title_words(title), (phrase, title)
        # The SQL that narrows the catalog must never lose a title the rule would keep.
        assert all(_like(patterns, title) for patterns in title_likes(phrase)), (phrase, title)
    for phrase, title in (
        ("software engineer", "Battery Engineer"),
        ("clinical systems", "Clinical Systemsx Lead"),
        ("api engineer", "Capital Engineer"),
        ("full stack engineer", "Stack Engineer"),
    ):
        assert not search_words(phrase) <= title_words(title), (phrase, title)
    # A search title of nothing but a level still means something.
    assert search_words("Senior") == {"senior"}


def test_a_title_can_name_the_stack_or_its_language_instead():
    assert title_names_stack(LARAVEL_SPEC, "PHP Developer")
    assert title_names_stack(LARAVEL_SPEC, "Livewire Specialist")
    assert not title_names_stack(LARAVEL_SPEC, "Python Developer")
    assert title_names_stack(_spec(must_have=["Laravel"], fit_mode="wide"), "PHP Developer")
    assert not title_names_stack(_spec(must_have=[]), "PHP Developer")


def test_a_posting_marked_remote_is_told_from_one_that_says_nothing():
    assert marked_remote("remote", "Denver, CO")
    assert marked_remote(None, "Remote, US")
    assert not marked_remote(None, "Denver, CO")
    assert not marked_remote("hybrid", "Denver, CO")


def test_a_place_is_surely_in_the_us_only_when_it_names_nowhere_else():
    for place in ("Frisco, TX", "Ada, OK", "Indianapolis, IN", "Portland, OR", "United States"):
        assert surely_in_us(place), place
    # State codes that are country codes, a place in both, and one that says nothing.
    for place in (
        "Toronto, ON, CA",
        "Berlin, DE",
        "Bengaluru, KA, IN",
        "London or New York",
        "Engineer in or near HQ",
        "",
        None,
    ):
        assert not surely_in_us(place), place


def test_titles_picked_win_and_the_boundary_fills_in_with_or_without_a_stack():
    boundary = {"description": "Anything", "boundary_titles": ["brand manager"]}
    assert search_titles(boundary) == ["brand manager"]
    assert search_titles({**boundary, "title_families": ["medical science liaison"]}) == [
        "medical science liaison"
    ]
    assert search_titles({**boundary, "must_have": ["Veeva CRM"]}) == ["brand manager"]
    assert search_titles({"description": "Laravel work"}) == []


def test_a_us_location_narrows_the_job_boards_to_the_us():
    for location in (
        "east coast timezone (anywhere)",
        "Philadelphia, PA",
        "Philadelphia PA",
        "Remote in the U.S.",
        "Texas",
        "Remote (EST)",
        "us",
    ):
        assert board_location(location) == "us", location
    for location in (
        "",
        "Berlin, Germany",
        "London",
        "Toronto, ON",
        "Latin America",
        "Australia east coast",
        "CET timezone",
        "Asia Pacific",
    ):
        assert board_location(location) == "", location


def test_board_stage_turns_listings_into_pages(monkeypatch):
    from app.listings.search import Listing, SearchResults, SourceStatus
    from app.scout import worker as scout_worker

    listing = Listing(
        id="1",
        source="LaraBench",
        company="Acme",
        title="Senior Laravel Engineer",
        url="https://larabench.com/jobs/1",
        location="Remote, US",
        description="Remote. Full-time. $140,000 - $170,000 a year. Build internal tools.",
        published_on=date(2026, 11, 1),
    )
    calls = []

    def search(settings, keywords, location, store, recorder=None, **options):
        calls.append((keywords, location, options))
        return SearchResults(
            [listing],
            [
                SourceStatus("larabench", "LaraBench", "https://larabench.com", "ok", listings=1),
                SourceStatus("jooble", "Jooble", "https://jooble.org", "failed"),
                SourceStatus("findwork", "Findwork", "https://findwork.dev", "needs_setup"),
            ],
        )

    monkeypatch.setattr(scout_worker, "search_listings", search)
    stage = scout_worker.board_stage(object(), object())
    answer = stage({"queries": ["Laravel", '"internal tools"']})

    # Every query at once, deeply. Without a location none is sent, and a listing found by two
    # searches is kept once.
    deep = {"deep": True, "deadline_seconds": scout_worker.BOARD_DEADLINE_SECONDS}
    assert sorted(calls, key=lambda call: call[0]) == [
        ('"internal tools"', "", deep),
        ("Laravel", "", deep),
    ]
    stage({"queries": ["Laravel"], "location": "us"})
    assert calls[-1] == ("Laravel", "us", deep)
    assert answer["failed"] == ["Jooble"]
    [page] = answer["pages"]
    assert page["url"] == listing.url
    assert (page["ok"], page["source"], page["company"]) == (True, "LaraBench", "Acme")
    assert page["posted_at"] == "2026-11-01"
    assert page["text"] == listing.description
