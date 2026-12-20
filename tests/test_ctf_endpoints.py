"""Regression tests for issue #312: CTF endpoints returned HTTP 500
because CTFChallenge had no `target` field / `to_dict()` method."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import hexstrike_server as hs

PAYLOAD = {
    "name": "t1",
    "category": "web",
    "difficulty": "easy",
    "points": 100,
    "description": "d",
    "target": "http://example.com",
}


def _client():
    return hs.app.test_client()


def test_ctf_challenge_target_and_to_dict():
    challenge = hs.CTFChallenge(
        name="t1", category="web", description="d", target="http://example.com"
    )
    data = challenge.to_dict()
    assert data["target"] == "http://example.com"
    assert data["name"] == "t1"


def test_create_challenge_workflow_returns_200():
    resp = _client().post("/api/ctf/create-challenge-workflow", json=PAYLOAD)
    assert resp.status_code == 200
    assert resp.get_json()["challenge"]["target"] == PAYLOAD["target"]


def test_auto_solve_challenge_returns_200():
    resp = _client().post("/api/ctf/auto-solve-challenge", json=PAYLOAD)
    assert resp.status_code == 200
    assert resp.get_json()["challenge"]["target"] == PAYLOAD["target"]


def test_team_strategy_returns_200():
    resp = _client().post(
        "/api/ctf/team-strategy",
        json={"challenges": [PAYLOAD], "team_skills": {"a": ["web"]}},
    )
    assert resp.status_code == 200
    assert resp.get_json()["challenges_count"] == 1
