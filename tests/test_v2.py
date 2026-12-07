"""Version 2 validation suite. Run:  .venv/bin/python -m pytest -q"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
import os
import re

import pytest
from fastapi.testclient import TestClient

from app import ai, config, db, imports, scoring, security, workflow
from app.seed import ANSWERS, UNSAFE, cv_bytes


@pytest.fixture(scope="module", autouse=True)
def fresh(tmp_path_factory):
    d = tmp_path_factory.mktemp("cdp2")
    os.environ.update(CDP_DB=str(d / "t.sqlite3"), CDP_UPLOAD_DIR=str(d / "up"), CDP_AI_MODE="demo")
    os.environ.pop("CDP_LEAD_PASSWORD", None)
    os.environ.pop("CDP_ENV", None)
    config.reload_settings()
    from app import seed
    asyncio.run(seed.seed())
    yield


@pytest.fixture
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


def login(c):
    r = c.post("/login", data={"password": "demo", "next": "/"}, follow_redirects=False)
    assert r.status_code == 303


def csrf(c):
    basis = c.cookies.get(security.LEAD_COOKIE) or c.cookies.get(security.CAND_COOKIE) or ""
    return hmac.new(config.settings.secret_key.encode(), ("csrf:" + basis).encode(), hashlib.sha256).hexdigest()


def reach_step(iid, n):
    """Bring an initiative to step n: the steps before it complete, step n open."""
    for no in range(1, n):
        workflow.set_step(iid, no, True)
    workflow.set_step(iid, n, False)


def by_name(name, iid=1):
    return workflow.cand(db.q1("SELECT id FROM candidates WHERE name=? AND initiative_id=?", (name, iid))["id"])


def fresh_candidate(name, tier="high", answers=None):
    iid = workflow.create_initiative(f"Test {name}")
    workflow.import_records(iid, [dict(name=name, entity="Test Entity", email=f"{name.split()[0].lower()}@t.gov", consent=True,
                                       row_number=2, platform="ERP", workflow="Requisitions")])
    c = by_name(name, iid)
    workflow.upload_cv(c, f"{name}.docx", cv_bytes(name, tier, "ERP"))
    asyncio.run(workflow.screen(c["id"]))
    return workflow.cand(c["id"])


# ---------------------------------------------------------------- scoring rules (unchanged from v1)
def test_weights_and_points():
    assert sum(c["weight"] for c in scoring.CRITERIA) == 100
    assert scoring.weighted_points(4, 20) == 16
    bad = copy.deepcopy(scoring.DEFAULT_CONFIG); bad["weights"]["judgment"] = 9
    assert scoring.validate_config(bad)


@pytest.mark.parametrize("crit", ["empathy", "reliability", "judgment"])
def test_minimums(crit):
    final = {k: {"rating": 5} for k in scoring.CRITERION_KEYS}
    final[crit] = {"rating": 2}
    r = scoring.score(final, scoring.DEFAULT_CONFIG)
    assert r["overall_score"] >= 70 and r["outcome"] == scoring.OUTCOME_NOT_YET


def test_partial_scores_not_fabricated():
    final = {k: {"rating": 4} for k in scoring.CRITERION_KEYS}
    final["curiosity"] = {"rating": None}
    r = scoring.score(final, scoring.DEFAULT_CONFIG)
    assert r["overall_score"] is None and "85 assessed points" in r["score_text"]


# ---------------------------------------------------------------- survey import
def test_import_mapping_for_microsoft_forms_export():
    header = ["ID", "Email", "Name", "Nominee name", "Nominee work email", "Entity", "Line manager name", "Line manager email",
              "Has the nominee agreed to AI screening of their CV?"]
    m = imports.guess_mapping(header)
    assert m["name"] == "Nominee name" and m["email"] == "Nominee work email"
    assert m["nominator_name"] == "Name" and m["nominator_email"] == "Email"
    assert m["manager_email"] == "Line manager email" and m["manager_name"] == "Line manager name"


def test_import_requires_name_and_entity_and_flags_consent():
    header, rows = ["Nominee name", "Entity", "Consent"], [["A Person", "X", "Yes"], ["", "X", "Yes"], ["B Person", "X", "No"]]
    recs, problems = imports.apply_mapping(header, rows, {"name": "Nominee name", "entity": "Entity", "consent": "Consent"})
    assert [r["consent"] for r in recs] == [True, False] and any("no nominee name" in p for p in problems)
    with pytest.raises(imports.ImportErrorMsg):
        imports.apply_mapping(header, rows, {"name": "Nominee name"})


def test_duplicates_skipped_and_no_consent_not_screened():
    assert db.q1("SELECT COUNT(*) n FROM candidates WHERE initiative_id=1 AND name='Aisha Rahman'")["n"] == 1
    fadi = by_name("Fadi Tawil")
    assert fadi["status"] == "No Consent" and fadi["fit_final"] is None
    workflow.upload_cv(fadi, "Fadi.docx", cv_bytes("Fadi Tawil", "high", "ERP"))
    assert asyncio.run(workflow.screen(fadi["id"])) is None          # never screened without consent


def test_cv_files_match_by_name():
    m = workflow.match_files(1, ["Aisha_Rahman_CV.pdf", "cv-omar-haddad.docx", "random.pdf"])
    assert m["Aisha_Rahman_CV.pdf"] == by_name("Aisha Rahman")["id"]
    assert m["cv-omar-haddad.docx"] == by_name("Omar Haddad")["id"]
    assert m["random.pdf"] is None


# ---------------------------------------------------------------- CV fit
def test_fit_categories_and_shortlist():
    cats = {r["fit_final"] for r in db.q("SELECT fit_final FROM candidates WHERE initiative_id=1 AND fit_final IS NOT NULL")}
    assert cats == set(scoring.FIT_CATEGORIES)
    for r in db.q("SELECT status, fit_final FROM candidates WHERE initiative_id=1 AND fit_final IS NOT NULL"):
        if r["status"] in ("Shortlisted", "Not Shortlisted"):
            assert (r["status"] == "Shortlisted") == (r["fit_final"] in scoring.FIT_PROGRESS)
    assert workflow.latest_screen(by_name("Aisha Rahman")["id"])["mode"] == "demo"


def test_override_needs_reason_and_is_blocked_after_invite():
    c = fresh_candidate("Over Ride", tier="low")
    assert c["status"] == "Not Shortlisted"
    with pytest.raises(workflow.WorkflowError):
        workflow.override_fit(c, "High Fit", "")
    workflow.override_fit(c, "Moderate Fit", "Strong nomination evidence")
    c = workflow.cand(c["id"])
    assert c["status"] == "Shortlisted" and c["fit_ai"] == "Low Fit" and c["fit_final"] == "Moderate Fit"
    workflow.invite(c)
    with pytest.raises(workflow.WorkflowError):
        workflow.override_fit(workflow.cand(c["id"]), "Low Fit", "changed mind")


def test_not_shortlisted_cannot_get_link():
    with pytest.raises(workflow.WorkflowError):
        workflow.invite(by_name("Dana Khoury"))


# ---------------------------------------------------------------- access control
def test_lead_pages_require_sign_in(client):
    for path in ("/", "/initiatives", "/i/1", f"/c/{by_name('Aisha Rahman')['id']}", "/settings", "/audit", "/export.csv"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert client.post("/login", data={"password": "wrong"}).status_code == 401


def test_candidate_link_scoped_expiring_and_revocable(client):
    c = fresh_candidate("Link Person")
    first = workflow.invite(c).rsplit("/", 1)[1]
    second = workflow.invite(workflow.cand(c["id"])).rsplit("/", 1)[1]
    assert client.get(f"/a/{first}").status_code == 401            # replaced
    r = client.get(f"/a/{second}")
    assert r.status_code == 200 and "Link Person" in r.text and "Aisha" not in r.text
    assert client.get("/", follow_redirects=False).status_code == 303   # candidate cannot open lead pages
    raw = security.issue_link(c["id"], days=-1)
    assert client.get(f"/a/{raw}").status_code == 401              # expired


def test_csrf_required(client):
    login(client)
    c = by_name("Mariam Saleh")
    assert client.post(f"/c/{c['id']}/decide", data={"csrf": "x", "decision": "approved", "rationale": "r"}).status_code == 403
    assert workflow.cand(c["id"])["status"] == "Assessed"


# ---------------------------------------------------------------- assessment
def test_blinded_passes(monkeypatch):
    calls = []

    async def fake(system, prompt, schema):
        calls.append(prompt)
        if schema is ai.PASS_SCHEMA:
            return {"criteria": {k: {"rating": 4, "reasoning": f"SECRET-{len(calls)}"} for k in scoring.CRITERION_KEYS}}
        return {"criteria": {k: {"final_rating": 4, "resolution": "agreed", "justification": "j"} for k in scoring.CRITERION_KEYS}, "summary": ""}
    monkeypatch.setattr(config.settings, "ai_mode", "live")
    monkeypatch.setattr(ai, "_call_claude", fake)
    snap = {"platform": "", "workflow": "", "sources": [{"id": "Q", "label": "l", "criterion": "empathy", "text": "EVIDENCE"}]}
    a = asyncio.run(ai.assessment_pass(snap, "A")); b = asyncio.run(ai.assessment_pass(snap, "B"))
    assert calls[0] == calls[1] and "SECRET-1" not in calls[1]
    asyncio.run(ai.moderate(snap, a, b))
    assert "SECRET-1" in calls[2] and "SECRET-2" in calls[2]


def test_seeded_outcomes():
    assert by_name("Aisha Rahman")["outcome"] == scoring.OUTCOME_MEETS
    assert by_name("Layla Nasser")["outcome"] == scoring.OUTCOME_NOT_YET
    assert by_name("Yousef Karim")["status"] == "Follow-up Requested"
    assert workflow.open_clarifications(by_name("Yousef Karim")["id"])[0]["kind"] == "remediation"
    assert by_name("Khalid Mansour")["outcome"] == scoring.OUTCOME_EVIDENCE


def test_follow_up_then_reassessment():
    c = by_name("Yousef Karim")
    cl = workflow.open_clarifications(c["id"])
    workflow.respond_clarifications(c, {q["id"]: ANSWERS["judgment"] for q in cl})
    asyncio.run(workflow.run_assessment(c["id"]))
    assert workflow.cand(c["id"])["outcome"] == scoring.OUTCOME_MEETS


def test_ai_failure_keeps_answers(monkeypatch):
    c = fresh_candidate("Fail Case")
    workflow.invite(c); workflow.confirm_consent(workflow.cand(c["id"]))
    workflow.save_answers(workflow.cand(c["id"]), ANSWERS, "text")
    workflow.submit_answers(workflow.cand(c["id"]))

    async def boom(*a, **k):
        raise ai.AIError("timeout")
    monkeypatch.setattr(ai, "assessment_pass", boom)
    asyncio.run(workflow.run_assessment(c["id"]))
    c = workflow.cand(c["id"])
    assert c["status"] == "Assessing" and "saved" in c["last_error"] and json.loads(c["answers_json"])["judgment"]
    monkeypatch.undo()
    asyncio.run(workflow.run_jobs())
    assert workflow.cand(c["id"])["status"] == "Assessed"


def test_offline_answers_assessed(client):
    login(client)
    c = fresh_candidate("Offline Person")
    data = {"csrf": csrf(client), **{f"a_{k}": v for k, v in ANSWERS.items()}}
    client.post(f"/c/{c['id']}/offline", data=data)
    c = workflow.cand(c["id"])
    assert c["assessment_mode"] == "offline" and c["outcome"] == scoring.OUTCOME_MEETS


def test_candidate_journey_over_http(client):
    c = fresh_candidate("Web Person")
    raw = workflow.invite(c).rsplit("/", 1)[1]
    client.get(f"/a/{raw}")
    client.post("/assess/consent", data={"csrf": csrf(client), "consent": "yes"})
    client.post("/assess/save", data={"csrf": csrf(client), "action": "submit", **{f"a_{k}": v for k, v in ANSWERS.items()}})
    assert workflow.cand(c["id"])["status"] == "Assessed"
    assert "Thank you" in client.get("/assess").text


# ---------------------------------------------------------------- decisions, dashboard, steps
def test_decision_rules():
    with pytest.raises(workflow.WorkflowError):
        workflow.decide(by_name("Sara Ibrahim"), "approved", "r")        # not assessed
    with pytest.raises(workflow.WorkflowError):
        workflow.decide(by_name("Huda Saeed"), "approved", "")          # rationale required
    workflow.decide(by_name("Huda Saeed"), "approved", "Strong evidence.")
    assert by_name("Huda Saeed")["status"] == "Approved"


def test_dashboard_counts_and_filters():
    d = workflow.dashboard(1)
    assert d["champions"] == db.q1("SELECT COUNT(*) n FROM candidates WHERE initiative_id=1 AND status!='Withdrawn'")["n"]
    assert d["approved"] == db.q1("SELECT COUNT(*) n FROM candidates WHERE initiative_id=1 AND status='Approved'")["n"]
    assert sum(d["by_cat"].values()) == d["champions"]
    hi = workflow.dashboard(1, category="High Fit")
    assert all(r["fit_final"] == "High Fit" for r in hi["rows"])
    ent = db.q1("SELECT entity_id FROM candidates WHERE name='Aisha Rahman'")["entity_id"]
    assert all(r["entity_id"] == ent for r in workflow.dashboard(entity=ent)["rows"])


def test_step_tracker():
    iid = workflow.create_initiative("Step Test")
    steps = workflow.step_progress(iid)
    assert len(steps) == 9 and steps[0]["current"] and not steps[0]["completed_at"]
    workflow.set_step(iid, 1, True)
    steps = workflow.step_progress(iid)
    assert steps[0]["completed_at"] and steps[1]["current"]
    workflow.set_step(iid, 1, False)
    assert workflow.step_progress(iid)[0]["current"]


def test_production_lock(client, monkeypatch):
    from app import production
    monkeypatch.setenv("CDP_ENV", "production")
    assert client.get("/login").status_code == 503
    assert security.lead_password() == ""                             # no demo password in production
    monkeypatch.setenv("CDP_SECRET_KEY", "x" * 40)
    monkeypatch.setattr(config.settings, "ai_mode", "live")
    monkeypatch.setattr(config.settings, "lead_password", "a-long-password")
    monkeypatch.setattr(config.settings, "base_url", "https://cdp.example.gov")
    assert production.setup_problems() == []


def test_unsafe_answer_triggers_remediation_not_score():
    c = fresh_candidate("Unsafe Person")
    workflow.invite(c); workflow.confirm_consent(workflow.cand(c["id"]))
    workflow.save_answers(workflow.cand(c["id"]), UNSAFE, "text")
    workflow.submit_answers(workflow.cand(c["id"]))
    r = asyncio.run(workflow.run_assessment(c["id"]))
    assert r["outcome"] == scoring.OUTCOME_REMEDIATION and workflow.cand(c["id"])["status"] == "Follow-up Requested"


def test_clear_initiative_data(client):
    login(client)
    iid = workflow.create_initiative("Clear Me")
    workflow.import_records(iid, [dict(name="Gone Person", entity="Temp Entity Z", email="gone@t.gov", consent=True, row_number=2)])
    c = by_name("Gone Person", iid)
    workflow.upload_cv(c, "Gone.docx", cv_bytes("Gone Person", "high", "ERP"))
    path = db.q1("SELECT stored_path FROM documents WHERE candidate_id=?", (c["id"],))["stored_path"]
    workflow.set_step(iid, 1, True)
    r = client.post(f"/i/{iid}/clear", data={"csrf": csrf(client), "confirm_name": "wrong", "scope": "data"})
    assert "Nothing was deleted" in r.text and workflow.cand(c["id"])
    client.post(f"/i/{iid}/clear", data={"csrf": csrf(client), "confirm_name": "Clear Me", "scope": "data"})
    assert workflow.cand(c["id"]) is None and not os.path.exists(path)
    assert not db.q("SELECT 1 FROM audit WHERE candidate_id=?", (c["id"],))
    assert not db.q1("SELECT 1 FROM entities WHERE name='Temp Entity Z'")
    assert db.q1("SELECT 1 FROM initiatives WHERE id=?", (iid,)) and not workflow.step_progress(iid)[0]["completed_at"]
    assert by_name("Aisha Rahman")                                      # other initiatives untouched
    client.post(f"/i/{iid}/clear", data={"csrf": csrf(client), "confirm_name": "Clear Me", "scope": "initiative"})
    assert not db.q1("SELECT 1 FROM initiatives WHERE id=?", (iid,))


# ---------------------------------------------------------------- LAUNCH WINDOW game
from pathlib import Path  # noqa: E402

from app import game, launch_content  # noqa: E402
from app.seed import GOOD_PLAY  # noqa: E402

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "launch"


def game_candidate(name, extra=1.0):
    c = fresh_candidate(name)
    workflow.invite(c)
    workflow.confirm_consent(workflow.cand(c["id"]))
    if extra != 1.0:
        workflow.set_extra_time(workflow.cand(c["id"]), extra)
    workflow.game_start(workflow.cand(c["id"]))
    return workflow.cand(c["id"])


def play(c, moves, lang="en"):
    v = None
    for a, p in moves:
        v = workflow.game_action(workflow.cand(c["id"]), a, p, lang)
        assert not v.get("error"), (a, v.get("error"))
    return v


def upto(action, choice=None):
    """GOOD_PLAY up to (not including) the first move with this action (and choice)."""
    for i, (a, p) in enumerate(GOOD_PLAY):
        if a == action and (choice is None or p.get("choice") == choice):
            return GOOD_PLAY[:i]
    raise AssertionError(action)


def test_full_game_assessed_with_event_evidence():
    c = game_candidate("Game Good")
    v = play(c, GOOD_PLAY)
    assert v["finished"] and v["phase"] == "done" and v["result"]["ending"]
    assert workflow.cand(c["id"])["status"] == "Assessing"
    state, events = workflow.game_load(c["id"])
    assert sum(1 for e in events if e["type"] == "peer_payoff") == 2         # Khalid and Noor helped without the player
    r = asyncio.run(workflow.run_assessment(c["id"]))
    assert r["outcome"] == scoring.OUTCOME_MEETS
    snap = json.loads(db.q1("SELECT snapshot_json FROM evidence_versions WHERE candidate_id=? ORDER BY version DESC", (c["id"],))["snapshot_json"])
    ids = {s["id"] for s in snap["sources"]}
    assert {"GAME-credibility", "GAME-judgment", "GAME-handover", "REAL-1", "REAL-2"} <= ids
    text = "\n".join(s["text"] for s in snap["sources"])
    assert re.search(r"\bE\d+\b", text)                                  # evidence cites game events
    assert "Launch Lead" not in text and "trust" not in text.lower()     # game outcome kept out of the evidence
    out = json.loads(db.q1("SELECT outcome_json FROM game_sessions WHERE candidate_id=?", (c["id"],))["outcome_json"])
    assert out["ending"] == "held" and out["rank"]


def test_overriding_safety_lock_needs_remediation():
    c = game_candidate("Game Unsafe")
    moves = [("director", {"choice": "override"}) if a == "director" else (a, p) for a, p in GOOD_PLAY]
    v = play(c, moves)
    assert v["result"]["ending"] and json.loads(db.q1("SELECT outcome_json FROM game_sessions WHERE candidate_id=?", (c["id"],))["outcome_json"])["ending"] == "override"
    r = asyncio.run(workflow.run_assessment(c["id"]))
    assert r["outcome"] == scoring.OUTCOME_REMEDIATION
    assert workflow.open_clarifications(c["id"])[0]["kind"] == "remediation"


def test_own_words_and_earned_hints():
    c = game_candidate("Game Words")
    moves = [m for m in upto("noor") if not (m[0] == "open_file" and m[1]["id"] == "F6")]
    v = play(c, moves)
    assert v["phase"] == "act2" and v["noor"]["step"] == "n1"
    v = play(c, [("noor", {"text": "Let's do it together, I'll guide you step by step."})])
    assert v["noor"]["step"] == "n2" and v["noor"]["hint"] is None          # the valve guide was not read, so no hint
    state, events = workflow.game_load(c["id"])
    assert state["noor"]["path"] == ["coach"] and state["free_text"]["n1"].startswith("Let's do it")
    src, _ = game.snapshot_sources(state, events)
    assert any(s["id"] == "GAME-words-n1" for s in src)


def test_wave_timer_enforced_on_server():
    c = game_candidate("Game Timer", extra=1.5)
    play(c, upto("alert"))
    state, events = workflow.game_load(c["id"])
    assert state["phase"] == "act3" and state["stage"] == "w1" and state["stage_seconds"] == 112   # 75s x 1.5
    state["deadline"] = "2000-01-01T00:00:00+00:00"                     # time has run out
    workflow.game_save(c["id"], state, events)
    v = workflow.game_action(workflow.cand(c["id"]), "poll", {})
    _, events = workflow.game_load(c["id"])
    assert v["stage"] == "director" and sum(1 for e in events if e["type"] == "alert_missed") == 3
    v = workflow.game_action(workflow.cand(c["id"]), "alert", {"id": "A1", "choice": "handle"})
    assert v.get("error")                                               # a late answer is not accepted


def test_overall_clock_ends_game():
    c = game_candidate("Game Clock")
    play(c, GOOD_PLAY[:3])
    state, events = workflow.game_load(c["id"])
    state["ends_at"] = "2000-01-01T00:00:00+00:00"
    workflow.game_save(c["id"], state, events)
    v = workflow.game_action(workflow.cand(c["id"]), "poll", {})
    assert v["finished"] and v["end_reason"] == "time"
    assert workflow.cand(c["id"])["status"] == "Assessing"


def test_arabic_view_and_every_asset_exists():
    state = game.new_state()
    v = game.view(state, "ar")
    assert "السماعات" in v["objective"] and "ستون دقيقة" in v["lines"]["N01"]["text"]
    for lid in launch_content.LINES:
        for lang in ("en", "ar"):
            assert (STATIC / "vo" / lang / f"{lid}.mp3").stat().st_size > 2000, (lang, lid)
    for img in ("map", "pad", "briefing", "control", "maryam", "noor", "saeed", "hamad", "yousef",
                "av_maryam", "av_noor", "av_saeed", "av_hamad", "av_yousef"):
        assert (STATIC / "img" / f"{img}.webp").exists(), img
    for name in ("explore", "alert", "launch"):
        assert (STATIC / "music" / f"{name}.mp3").exists()
    js = (STATIC / "launch.js").read_text()
    for sfx in set(re.findall(r'sfx\("(\w+)"\)', js)) | {"lights", "radio", "alarm", "heartbeat", "beep", "success", "ignition", "file", "ui", "rankup"}:
        assert (STATIC / "sfx" / f"{sfx}.mp3").exists(), sfx


def test_unfinished_old_game_restarts_in_launch_window():
    c = game_candidate("Game Old")
    db.ex("UPDATE game_sessions SET state_json=?, events_json='[]' WHERE candidate_id=?", (json.dumps({"version": 1, "phase": "playing"}), c["id"]))
    v = workflow.game_action(workflow.cand(c["id"]), "poll", {})
    assert v["phase"] == "intro"


def test_cannot_switch_to_written_after_starting_game(client):
    c = game_candidate("Game Switch")
    raw = workflow.invite(workflow.cand(c["id"])).rsplit("/", 1)[1]
    client.get(f"/a/{raw}")
    r = client.post("/assess/mode", data={"csrf": csrf(client), "mode": "text"})
    assert "already started the game" in r.text
    assert client.post("/play/api", json={"action": "poll"}, headers={"x-csrf": "bad"}).status_code == 403
    r = client.post("/play/api", json={"action": "poll", "lang": "ar"}, headers={"x-csrf": csrf(client)})
    assert r.status_code == 200 and r.json()["phase"] == "intro" and r.json()["lang"] == "ar"
    assert "LAUNCH WINDOW" in client.get("/play").text
    workflow.game_reset(workflow.cand(c["id"]))
    assert workflow.game_load(c["id"])[0] is None


def test_cv_matching_handles_real_file_names():
    iid = workflow.create_initiative("Match Test")
    workflow.import_records(iid, [
        dict(name="Ahmed Mohamed Al Mansoori", entity="E", email="ahmed.mansoori@x.gov", consent=True, row_number=2),
        dict(name="Fatima Hassan Al Zaabi", entity="E", email="f.alzaabi@x.gov", consent=True, row_number=3),
        dict(name="Ahmed Saeed", entity="E", email="ahmed.saeed@x.gov", consent=True, row_number=4)])
    r = workflow.match_scores(iid, ["Ahmed_Mansoori_CV_final.pdf", "CV - Fatima Al Zaabi.docx", "Ahmed CV.pdf", "resume.pdf"])
    ids = {c["name"]: c["id"] for c in db.q("SELECT id, name FROM candidates WHERE initiative_id=?", (iid,))}
    assert r["Ahmed_Mansoori_CV_final.pdf"]["match"] == ids["Ahmed Mohamed Al Mansoori"]
    assert r["CV - Fatima Al Zaabi.docx"]["match"] == ids["Fatima Hassan Al Zaabi"]
    assert r["Ahmed CV.pdf"]["match"] is None and r["Ahmed CV.pdf"]["suggest"] is None   # two Ahmeds: ask the Change Lead
    assert r["resume.pdf"]["match"] is None


def test_bulk_consent_and_screening_blockers(client):
    login(client)
    iid = workflow.create_initiative("Consent Test")
    reach_step(iid, 4)
    workflow.import_records(iid, [dict(name="No Consent One", entity="E", consent=False, row_number=2),
                                  dict(name="No Consent Two", entity="E", consent=False, row_number=3)])
    assert workflow.screening_blockers(iid)["no_consent"] == 2
    assert "Why nothing is ready" in client.get(f"/i/{iid}").text
    r = client.post(f"/i/{iid}/consent-all", data={"csrf": csrf(client)})
    assert "Tick the box" in r.text and workflow.screening_blockers(iid)["no_consent"] == 2
    client.post(f"/i/{iid}/consent-all", data={"csrf": csrf(client), "confirm": "yes"})
    b = workflow.screening_blockers(iid)
    assert b["no_consent"] == 0 and b["awaiting_cv"] == 2


def test_live_call_uses_structured_outputs(monkeypatch):
    """Live AI calls go to the Messages API in-process with structured outputs (no forced tool use)."""
    seen = {}

    class Block:
        type = "text"
        text = '{"fit_category": "High Fit"}'

    class Resp:
        content = [Block()]
        stop_reason = "end_turn"

    class Messages:
        async def create(self, **kw):
            seen.update(kw)
            return Resp()

    class Client:
        messages = Messages()
    monkeypatch.setattr(ai, "_anthropic", lambda: Client())
    out = asyncio.run(ai._call_claude("sys", "prompt", ai.PASS_SCHEMA))
    assert out == {"fit_category": "High Fit"}
    assert "tool_choice" not in seen and "tools" not in seen
    fmt = seen["output_config"]["format"]
    assert fmt["type"] == "json_schema"

    def walk(node):  # every object forbids extra keys and requires all its properties; no type lists remain
        if isinstance(node, dict):
            assert not isinstance(node.get("type"), list)
            if node.get("type") == "object":
                assert node["additionalProperties"] is False and set(node["required"]) == set(node.get("properties", {}))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(fmt["schema"])


def test_completed_steps_lock_their_actions(client):
    login(client)
    iid = workflow.create_initiative("Lock Test")
    csv_file = {"file": ("n.csv", b"Nominee name,Entity\nA B,E\n")}
    # a new initiative: step 1 is current, everything after it is greyed out and closed
    page = client.get(f"/i/{iid}").text
    assert page.count('<li class="upcoming"') == 8 and page.count('<li class="current"') == 1
    assert 'class="card upcoming"' in page and "this step opens when step 1 is complete" in page
    r = client.post(f"/i/{iid}/import", data={"csrf": csrf(client)}, files=csv_file)
    assert "Step 2 isn&#39;t open yet. Complete step 1 first." in r.text
    r = client.post(f"/i/{iid}/step/3", data={"csrf": csrf(client), "complete": "1"})
    assert "Complete step 1 first." in r.text and not workflow.step_states(iid)[0]
    # step 1 done: step 2 opens
    client.post(f"/i/{iid}/step/1", data={"csrf": csrf(client), "complete": "1"})
    r = client.post(f"/i/{iid}/import", data={"csrf": csrf(client)}, files=csv_file)
    assert "Check the survey columns" in r.text
    # step 2 done: its card locks (green) until reopened
    client.post(f"/i/{iid}/step/2", data={"csrf": csrf(client), "complete": "1"})
    page = client.get(f"/i/{iid}").text
    assert 'class="card locked"' in page and "Step 2 completed" in page
    r = client.post(f"/i/{iid}/import", data={"csrf": csrf(client)}, files=csv_file)
    assert "Step 2 is marked complete" in r.text
    client.post(f"/i/{iid}/step/2", data={"csrf": csrf(client), "complete": "0"})
    r = client.post(f"/i/{iid}/import", data={"csrf": csrf(client)}, files=csv_file)
    assert "Check the survey columns" in r.text


def test_lead_screens_fully_in_arabic(client):
    """With Arabic chosen, every Change Lead page shows Arabic labels, not just a right-to-left layout."""
    login(client)
    client.cookies.set("lang", "ar")
    c = db.q1("SELECT id, initiative_id FROM candidates WHERE status IN ('Assessed','Approved','Not Approved') LIMIT 1")
    pages = {"/": ["لوحة المتابعة", "الأبطال المرشحون", "ملاءمة عالية", "حسب الجهة"],
             f"/i/{c['initiative_id']}": ["الخطوات", "استيراد نتائج الاستبيان", "مسح البيانات المحفوظة لهذه المبادرة"],
             f"/c/{c['id']}": ["تقييم ملاءمة السيرة الذاتية بالذكاء الاصطناعي", "رابط تقييم المرحلة الثانية", "السجلات والتاريخ"],
             f"/c/{c['id']}/report": ["تقرير التقييم", "المرحلة الأولى: ملاءمة السيرة الذاتية", "المعيار"],
             "/initiatives": ["المبادرات", "إنشاء مبادرة", "النشطة"],
             "/settings": ["بطاقة التقييم", "فئات الملاءمة (فرز السير الذاتية)"],
             "/audit": ["سجل التدقيق", "الإجراء"]}
    leftovers = ["Dashboard", "Champions nominated", "Mark complete", "Run AI fit rating", "Phase 2 assessment link",
                 "Criterion", "Assessment scorecard", "Skip to content", "Not yet rated", "Sign out"]
    for url, wanted in pages.items():
        html = client.get(url).text
        assert 'dir="rtl"' in html, url
        for w in wanted:
            assert w in html, (url, w)
        visible = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S))
        for e in leftovers:
            assert not re.search(rf"(?<![\w-]){re.escape(e)}(?![\w-])", visible), (url, e)
    # flash messages built at run time are translated too
    r = client.get(f"/i/{c['initiative_id']}?msg=" + "Imported 3 nominee(s); 1 duplicate(s) skipped.")
    assert "تم استيراد 3 من المرشحين" in r.text
    client.cookies.set("lang", "en")
    assert "Champions nominated" in client.get("/").text


# ------------------------------------------------------------------ Invite button (Outlook draft)
from urllib.parse import parse_qs, unquote, urlparse  # noqa: E402

from app import invite_email  # noqa: E402

JSON = {"Accept": "application/json"}


def press_invite(client, c, headers=JSON):
    return client.post(f"/c/{c['id']}/invite", data={"csrf": csrf(client), "next": "initiative"}, headers=headers,
                       follow_redirects=False)


def token_in(text):
    return re.search(r"/a/([A-Za-z0-9_-]{20,})", text).group(1)


def test_invite_opens_an_outlook_message_with_name_and_private_link(client):
    login(client)
    c = fresh_candidate("Lina Draft", "high")
    reach_step(c["initiative_id"], 6)
    assert c["status"] == "Shortlisted"
    page = client.get(f"/i/{c['initiative_id']}").text
    assert 'action="/c/%d/invite"' % c["id"] in page and 'id="invite-dialog"' in page and "/static/invite.js" in page
    d = press_invite(client, c).json()
    assert d["name"] == "Lina Draft" and d["to"] == "lina@t.gov" and d["first"] == "en"
    for lang in ("en", "ar"):
        x = d["drafts"][lang]
        mail = urlparse(x["mailto"])
        assert mail.scheme == "mailto" and mail.path == "lina@t.gov"
        q = parse_qs(mail.query)
        assert q["subject"][0] == x["subject"] and q["body"][0].replace("\r\n", "\n") == x["body"]
        assert "Lina Draft" in x["body"] and len(x["mailto"]) <= invite_email.MAILTO_LIMIT
        assert x["web"].startswith("https://outlook.office.com/mail/deeplink/compose?to=lina@t.gov")
    assert "LAUNCH WINDOW" in d["drafts"]["en"]["body"] and "نافذة الإطلاق" in d["drafts"]["ar"]["body"]
    token = token_in(d["drafts"]["en"]["body"])
    assert token == token_in(d["drafts"]["ar"]["body"]) and security.resolve(token)
    assert workflow.cand(c["id"])["status"] == "Invited"
    e = workflow.last_invite(c["id"])
    assert e["status"] == "draft" and token not in e["body_text"]  # the working link is never stored
    assert "Outlook message opened" in client.get(f"/i/{c['initiative_id']}").text
    # resend in Arabic: a new link, the old one stops working
    client.cookies.set("lang", "ar")
    d2 = press_invite(client, workflow.cand(c["id"])).json()
    client.cookies.set("lang", "en")
    assert d2["first"] == "ar"
    new = token_in(d2["drafts"]["ar"]["body"])
    assert security.resolve(new)
    with pytest.raises(security.LinkError):
        security.resolve(token)


def test_invite_without_javascript_shows_the_draft_page(client):
    login(client)
    c = fresh_candidate("Ivy Page", "high")
    reach_step(c["initiative_id"], 6)
    r = press_invite(client, c, headers={})
    assert r.status_code == 200 and "Invitation ready" in r.text
    links = re.findall(r'href="(mailto:[^"]+)"', r.text)
    assert len(links) == 2 and security.resolve(token_in(unquote(links[0].replace("&amp;", "&"))))
    workflow.clear_initiative(c["initiative_id"], True)  # invitation records go with the nominee
    assert not db.q1("SELECT 1 FROM emails WHERE candidate_id=?", (c["id"],))


def test_invite_rules_and_long_names(client):
    login(client)
    c = fresh_candidate("Nora Rules", "high")
    r = press_invite(client, c)
    assert r.status_code == 409 and "isn't open yet" in r.json()["error"]  # invitations wait for step 6
    reach_step(c["initiative_id"], 6)
    db.ex("UPDATE candidates SET email=NULL WHERE id=?", (c["id"],))
    d = press_invite(client, workflow.cand(c["id"])).json()
    assert d["to"] == "" and urlparse(d["drafts"]["en"]["mailto"]).path == ""  # type the address in Outlook
    workflow.set_step(c["initiative_id"], 6, True)
    r = press_invite(client, workflow.cand(c["id"]))
    assert r.status_code == 409 and "Step 6 is marked complete" in r.json()["error"]
    client.cookies.set("lang", "ar")
    assert "الخطوة 6" in press_invite(client, workflow.cand(c["id"])).json()["error"]
    client.cookies.set("lang", "en")
    workflow.set_step(c["initiative_id"], 6, False)
    low = fresh_candidate("Omar Low", "low")
    reach_step(low["initiative_id"], 6)
    r = press_invite(client, low)
    assert r.status_code == 409 and "shortlisted" in r.json()["error"]
    # Arabic names and titles are long once put in a link: the draft still fits
    link = "https://cdp-champion-selection.onrender.com/a/" + "x" * 32
    for lang in ("en", "ar"):
        subj, body = invite_email.draft("محمد عبدالرحمن عبدالله الهاشمي", "الإصدار الثالث من نظام تخطيط موارد المؤسسة للمالية والمشتريات",
                                        link, "2026-12-16", lang, "mohammed.alhashimi@department-of-finance.gov.ae")
        assert len(invite_email.mailto("mohammed.alhashimi@department-of-finance.gov.ae", subj, body)) <= invite_email.MAILTO_LIMIT
        assert link in body and "الهاشمي" in body


def test_initiatives_have_their_own_page(client):
    login(client)
    home = client.get("/").text
    assert 'href="/initiatives"' in home and 'action="/initiatives"' not in home  # no create form on the dashboard
    page = client.get("/initiatives").text
    assert 'action="/initiatives"' in page and "ERP Release 3" in page and "HR Self-Service Rollout" in page
    assert 'aria-current="page">Initiatives' in page
    assert 'aria-current="page">Initiatives' in client.get("/i/1").text  # an initiative's page sits under Initiatives
    r = client.post("/initiatives", data={"csrf": csrf(client), "name": ""}, follow_redirects=False)
    assert r.headers["location"].startswith("/initiatives?err=")
    r = client.post("/initiatives", data={"csrf": csrf(client), "name": "Page Test"}, follow_redirects=False)
    iid = int(r.headers["location"].split("/")[2].split("?")[0])
    assert "Page Test" in client.get("/initiatives").text
    r = client.post(f"/i/{iid}/clear", data={"csrf": csrf(client), "scope": "initiative", "confirm_name": "Page Test"},
                    follow_redirects=False)
    assert r.headers["location"].startswith("/initiatives?msg=")


def test_report_says_game_choices_are_scored(client):
    """The report must not read as if the game is unscored: choices are scored, the in-game scoreboard is not."""
    login(client)
    c = by_name("Hassan Ali")  # seeded with a finished game
    html = client.get(f"/c/{c['id']}/report").text
    assert "Scored from the nominee&#39;s choices in the LAUNCH WINDOW game" in html
    assert "In-game results (not scored)" in html
    assert "not part of the assessment score" not in html
    assert html.index("Phase 2: behavioural assessment") < html.index("In-game results (not scored)")


# ------------------------------------------------------------------ configurable AI provider
import httpx  # noqa: E402

AI_ENV = ("CDP_AI_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY",
          "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_API_VERSION", "CDP_AI_BASE_URL",
          "CDP_AI_API_KEY", "CDP_MODEL", "CDP_AI_JSON_MODE", "CDP_AI_TEMPERATURE", "CDP_AI_MAX_TOKENS")


def use_provider(monkeypatch, **env):
    for k in AI_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CDP_AI_MODE", "live")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    s = config.Settings()
    monkeypatch.setattr(config, "settings", s)
    return s


def fake_ai(monkeypatch, *replies):
    """Stands in for the provider's server: answers each request with the next (status, body)."""
    seen, queue = [], list(replies)

    def handler(request):
        seen.append(request)
        status, body = queue.pop(0) if len(queue) > 1 else queue[0]
        return httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body)
    monkeypatch.setattr(ai, "_http_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(ai, "_RETRY_DELAYS", (0, 0, 0))
    return seen


def chat(content, finish="stop", **message):
    return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": content, **message}}]}


FIT = {"fit_category": "High Fit", "summary": "Trains colleagues on the ERP.", "gaps": [], "phase2_focus": [],
       "extracted": {"current_role": "Officer", "experience_summary": "", "platforms": ["ERP"], "workflows": []},
       "evidence": [{"area": "peer support", "excerpt": "Trained new staff"}]}


def test_openai_provider_sends_a_strict_schema_request(monkeypatch):
    use_provider(monkeypatch, CDP_AI_PROVIDER="openai", OPENAI_API_KEY="sk-test", CDP_MODEL="gpt-test")
    seen = fake_ai(monkeypatch, (200, chat(json.dumps(FIT))))
    mode, result = asyncio.run(ai.cv_screen("CV text", "ERP", "Requisitions"))
    assert mode == "live" and result["fit_category"] == "High Fit"
    req = seen[0]
    body = json.loads(req.content)
    assert str(req.url) == "https://api.openai.com/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test"
    assert body["model"] == "gpt-test" and [m["role"] for m in body["messages"]] == ["system", "user"]
    fmt = body["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"]["additionalProperties"] is False
    assert "max_completion_tokens" in body and "temperature" not in body
    assert "<candidate_evidence>" in body["messages"][1]["content"]   # same guarded prompt as with Claude


def test_azure_openai_uses_the_deployment_and_api_key(monkeypatch):
    use_provider(monkeypatch, CDP_AI_PROVIDER="azure", AZURE_OPENAI_ENDPOINT="https://contoso.openai.azure.com/",
                 AZURE_OPENAI_API_KEY="az-key", AZURE_OPENAI_DEPLOYMENT="gpt-prod")
    seen = fake_ai(monkeypatch, (200, chat(json.dumps(FIT))))
    asyncio.run(ai.cv_screen("CV text", "ERP", ""))
    req = seen[0]
    assert req.url.path == "/openai/deployments/gpt-prod/chat/completions"
    assert req.url.params["api-version"] == "2024-10-21"
    assert req.headers["api-key"] == "az-key" and "authorization" not in req.headers
    # Azure's newer v1 API: the deployment goes in the body as the model
    use_provider(monkeypatch, CDP_AI_PROVIDER="azure_openai", AZURE_OPENAI_ENDPOINT="https://contoso.openai.azure.com",
                 AZURE_OPENAI_API_KEY="az-key", AZURE_OPENAI_DEPLOYMENT="gpt-prod", AZURE_OPENAI_API_VERSION="v1")
    seen = fake_ai(monkeypatch, (200, chat(json.dumps(FIT))))
    asyncio.run(ai.cv_screen("CV text", "ERP", ""))
    assert seen[0].url.path == "/openai/v1/chat/completions" and json.loads(seen[0].content)["model"] == "gpt-prod"


def test_on_premises_model_with_prompted_json(monkeypatch):
    use_provider(monkeypatch, CDP_AI_PROVIDER="ollama", CDP_AI_BASE_URL="http://llm.internal:11434/v1",
                 CDP_MODEL="llama3.3", CDP_AI_JSON_MODE="prompt", CDP_AI_TEMPERATURE="0.1")
    reply = {"criteria": {"empathy": {"rating": 4, "reasoning": "Reassured Noor.", "evidence_strength": "strong",
                                      "excerpts": [{"text": "It's fine to ask", "source": "GAME-empathy"}]}}}
    seen = fake_ai(monkeypatch, (200, chat("<think>weighing the evidence</think>\n```json\n" + json.dumps(reply) + "\n```")))
    snap = {"platform": "ERP", "workflow": "", "sources": [{"id": "Q-empathy", "label": "Answer", "text": "..."}]}
    out = asyncio.run(ai.assessment_pass(snap, "A"))
    assert out["criteria"]["empathy"]["rating"] == 4 and out["criteria"]["judgment"]["rating"] is None
    req = seen[0]
    body = json.loads(req.content)
    assert str(req.url) == "http://llm.internal:11434/v1/chat/completions" and "authorization" not in req.headers
    assert "response_format" not in body and body["max_tokens"] == 8192 and body["temperature"] == 0.1
    assert "JSON Schema" in body["messages"][0]["content"]
    assert config.settings.ai_provider_label() == "model llama3.3 on llm.internal:11434"


def test_provider_errors_and_retries(monkeypatch):
    use_provider(monkeypatch, CDP_AI_PROVIDER="openai", OPENAI_API_KEY="sk-test", CDP_MODEL="gpt-test")
    call = lambda: asyncio.run(ai._call_model("sys", "prompt", ai.CV_SCHEMA))
    fake_ai(monkeypatch, (401, {"error": {"message": "bad key"}}))
    with pytest.raises(ai.AIError, match="OPENAI_API_KEY"):
        call()
    seen = fake_ai(monkeypatch, (429, {"error": "slow down"}), (200, chat('{"fit_category": "Low Fit"}')))
    assert call() == {"fit_category": "Low Fit"} and len(seen) == 2          # retried after the rate limit
    fake_ai(monkeypatch, (400, {"error": {"message": "response_format json_schema is not supported"}}))
    with pytest.raises(ai.AIError, match="CDP_AI_JSON_MODE"):
        call()
    fake_ai(monkeypatch, (200, chat('{"fit_cat', finish="length")))
    with pytest.raises(ai.AIError, match="cut off"):
        call()
    fake_ai(monkeypatch, (200, chat(None, refusal="I can't help with that.")))
    with pytest.raises(ai.AIError, match="declined"):
        call()


def test_provider_shown_in_settings_and_setup_checks(client, monkeypatch):
    from app import production
    s = use_provider(monkeypatch, CDP_AI_PROVIDER="azure_openai", AZURE_OPENAI_ENDPOINT="https://contoso.openai.azure.com",
                     AZURE_OPENAI_API_KEY="az-key")
    assert s.ai_mode == "demo" and "AZURE_OPENAI_DEPLOYMENT" in s.ai_mode_reason
    monkeypatch.setenv("CDP_ENV", "production")
    assert any("AZURE_OPENAI_DEPLOYMENT" in p for p in production.setup_problems())
    monkeypatch.delenv("CDP_ENV")
    use_provider(monkeypatch, CDP_AI_PROVIDER="azure_openai", AZURE_OPENAI_ENDPOINT="https://contoso.openai.azure.com",
                 AZURE_OPENAI_API_KEY="az-key", AZURE_OPENAI_DEPLOYMENT="gpt-prod")
    login(client)
    page = client.get("/settings").text
    assert "Azure OpenAI at contoso.openai.azure.com, deployment gpt-prod" in page
    assert "sent to your organisation&#39;s Azure OpenAI resource" in page and "az-key" not in page


# ------------------------------------------------------------------ on-premises hosting
def test_health_check_answers_even_before_setup(client, monkeypatch):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok", "setup_complete": True}
    monkeypatch.setenv("CDP_ENV", "production")           # setup incomplete: pages locked, health still answers
    assert client.get("/login").status_code == 503
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["setup_complete"] is False and "problems" not in r.text


def test_no_page_loads_anything_from_the_internet(client):
    login(client)
    for url in ("/", "/initiatives", "/static/style.css", "/static/fonts.css"):
        assert not re.search(r"https?://(?!cdp\.example|www\.w3\.org)", client.get(url).text), url
    assert client.get("/static/fonts/NotoKufiArabic-VariableFont_wght.ttf").status_code == 200


def test_backup_and_restore_round_trip(tmp_path):
    from app import backup
    before = db.q1("SELECT COUNT(*) n FROM entities")["n"]
    archive = backup.create(tmp_path / "backups", keep=2)
    assert archive.exists() and oct(archive.stat().st_mode)[-3:] == "600"
    db.ex("INSERT INTO entities(name) VALUES ('Added after the backup')")
    with pytest.raises(SystemExit, match="--yes"):
        backup.restore(archive)                            # a restore needs explicit confirmation
    backup.restore(archive, yes=True)
    assert db.q1("SELECT COUNT(*) n FROM entities")["n"] == before
    assert list(Path(config.settings.db_path).parent.glob("*.before-restore-*"))   # replaced data kept aside
    for _ in range(3):
        backup.create(tmp_path / "backups", keep=2)
    assert len(list((tmp_path / "backups").glob("cdp-backup-*.tar.gz"))) <= 2
