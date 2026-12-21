"""Regression test for #302: the scope gate must fail closed.

Run: python -m pytest test_scope_gate.py -q
"""
import urllib.parse

import pytest

from hexstrike_server import HTTPTestingFramework


def make_framework(host="localhost", include_subdomains=True):
    fw = HTTPTestingFramework()
    fw.set_scope(host, include_subdomains)
    return fw


def test_in_scope_host_allowed():
    fw = make_framework()
    assert fw._in_scope("http://localhost:18081/probe") is True


def test_subdomain_allowed_when_enabled():
    fw = make_framework()
    assert fw._in_scope("http://api.localhost/probe") is True


def test_out_of_scope_host_denied():
    fw = make_framework()
    assert fw._in_scope("http://127.0.0.1:18082/probe") is False


def test_subdomain_denied_when_disabled():
    fw = make_framework(include_subdomains=False)
    assert fw._in_scope("http://api.localhost/probe") is False


def test_unparsable_netloc_fails_closed():
    """urlsplit raises on this netloc; the gate must deny, not allow."""
    url = "http://\u2100@127.0.0.1:18082/probe"
    with pytest.raises(ValueError):
        urllib.parse.urlparse(url)
    fw = make_framework()
    assert fw._in_scope(url) is False


def test_userinfo_rejected_even_if_host_matches():
    fw = make_framework()
    assert fw._in_scope("http://user:pass@localhost/probe") is False
    assert fw._in_scope("http://localhost@127.0.0.1:18082/probe") is False


def test_empty_scope_target_fails_closed():
    fw = make_framework(host="")
    assert fw._in_scope("http://localhost/probe") is False


def test_no_scope_configured_allows():
    fw = HTTPTestingFramework()
    assert fw._in_scope("http://anything.example/probe") is True


def test_rewrite_to_out_of_scope_is_discarded():
    fw = make_framework()
    fw.set_match_replace_rules([
        {"where": "url", "pattern": "localhost:18081", "replacement": "127.0.0.1:18082"}
    ])
    url, _, _ = fw._apply_match_replace("http://localhost:18081/probe", None, {})
    assert url == "http://localhost:18081/probe"


def test_rewrite_with_unparsable_userinfo_is_discarded():
    fw = make_framework()
    fw.set_match_replace_rules([
        {"where": "url", "pattern": "localhost:18081", "replacement": "\u2100@127.0.0.1:18082"}
    ])
    url, _, _ = fw._apply_match_replace("http://localhost:18081/probe", None, {})
    assert url == "http://localhost:18081/probe"
