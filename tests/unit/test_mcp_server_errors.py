"""P4-3 (MCP servers): error replies carry no exception class or message.

Each test makes a dependency raise an exception whose message holds a
distinctive secret (as a real requests error would hold the request URL,
including openFDA's api_key or a health search term). The reply must not
contain it, and the server log line must name the failure without it.
No network or database is used: the failures happen before either.
"""

import json
import logging

import pytest
import requests

import hospital_db_mcp
import medlineplus_mcp_server
import openfda_mcp_server
import rxnorm_mcp_server
import who_icd_mcp_server

SECRET = "SECRET-api_key=abc123&term=chest+pain"


def assert_clean(reply):
    text = reply if isinstance(reply, str) else json.dumps(reply)
    for leaked in ("SECRET", "abc123", "chest", "Error", "isoformat",
                   "Traceback"):
        assert leaked not in text, (leaked, text)
    return json.loads(text) if isinstance(reply, str) else reply


def raising(exc):
    def fail(*args, **kwargs):
        raise exc
    return fail


# ---------------------------------------------------------
# hospital_db_mcp: input parsing errors
# ---------------------------------------------------------

def test_hospital_bad_date():
    reply = assert_clean(hospital_db_mcp.find_available_slots(1, "x-SECRET"))
    assert reply["error"] == "appointment_date must use YYYY-MM-DD."


def test_hospital_bad_appointment_time():
    reply = assert_clean(
        hospital_db_mcp.book_appointment(
            1, "Test Patient", "x-SECRET", "9876543210"
        )
    )
    assert "ISO 8601" in reply["error"]


@pytest.mark.parametrize("call", [
    lambda: hospital_db_mcp.find_available_slots(1, "2030-01-07", "SECRET/Zone"),
    lambda: hospital_db_mcp.get_appointment(
        "K7MZQ2PX4D", "9876543210", "SECRET/Zone"
    ),
])
def test_hospital_bad_timezone(call):
    reply = assert_clean(call())
    assert reply["error"] == "Unknown timezone."


# ---------------------------------------------------------
# HTTP servers: requests failures
# ---------------------------------------------------------

def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(SECRET, response=response)


@pytest.mark.parametrize("exc, fragment", [
    (requests.ConnectionError(SECRET), "could not be reached"),
    (http_error(503), "HTTP 503"),
])
def test_rxnorm(monkeypatch, caplog, exc, fragment):
    monkeypatch.setattr(rxnorm_mcp_server.requests, "get", raising(exc))

    with caplog.at_level(logging.WARNING):
        reply = assert_clean(rxnorm_mcp_server.get_request("drugs.json", {}))

    assert fragment in reply["error"]
    assert "SECRET" not in caplog.text
    assert type(exc).__name__ in caplog.text


def test_openfda_does_not_leak_api_key(monkeypatch, caplog):
    monkeypatch.setattr(openfda_mcp_server.requests, "get",
                        raising(http_error(403)))

    with caplog.at_level(logging.WARNING):
        reply = assert_clean(openfda_mcp_server.search_fda_drug_labels("x"))

    assert "HTTP 403" in reply["error"]
    assert "abc123" not in caplog.text


def test_medlineplus_page_failure(monkeypatch, caplog):
    monkeypatch.setattr(
        medlineplus_mcp_server,
        "get_medlineplus_drug_information",
        raising(RuntimeError(SECRET)),
    )

    with caplog.at_level(logging.WARNING):
        reply = assert_clean(
            medlineplus_mcp_server.get_medlineplus_drug_details("x")
        )

    assert reply["error"] == "MedlinePlus page retrieval failed."
    assert "SECRET" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_who_auth_failure(monkeypatch, caplog):
    monkeypatch.setattr(who_icd_mcp_server, "CLIENT_ID", "id")
    monkeypatch.setattr(who_icd_mcp_server, "CLIENT_SECRET", "secret")
    monkeypatch.setattr(who_icd_mcp_server.requests, "post",
                        raising(http_error(401)))

    with caplog.at_level(logging.WARNING):
        token, error = who_icd_mcp_server.get_access_token()

    assert token is None
    assert "HTTP 401" in assert_clean(error)["error"]
    assert "SECRET" not in caplog.text


def test_who_request_failure(monkeypatch):
    monkeypatch.setattr(who_icd_mcp_server, "get_access_token",
                        lambda: ("token", None))
    monkeypatch.setattr(who_icd_mcp_server.requests, "get",
                        raising(requests.ConnectionError(SECRET)))

    reply = assert_clean(who_icd_mcp_server.who_get("https://id.who.int/x"))
    assert "could not be reached" in reply["error"]


# ---------------------------------------------------------
# P5-6: drug interaction entries carry their own source
# ---------------------------------------------------------

import drug_safety_mcp  # noqa: E402


def test_every_interaction_has_a_source():
    for item in drug_safety_mcp.load_interactions():
        assert isinstance(item["source"], str) and item["source"].strip()


def test_loader_rejects_entry_without_source(tmp_path, monkeypatch):
    data = tmp_path / "interactions.json"
    data.write_text(json.dumps({"interactions": [{
        "drug_a": "a", "drug_b": "b", "severity": "high",
        "description": "d", "recommendation": "r",
    }]}), encoding="utf-8")
    monkeypatch.setattr(drug_safety_mcp, "DATA_FILE", data)

    with pytest.raises(ValueError, match="source"):
        drug_safety_mcp.load_interactions()


def test_reply_uses_the_entry_source():
    unverified = json.loads(
        drug_safety_mcp.check_drug_interaction("warfarin", "ibuprofen")
    )
    labelled = json.loads(
        drug_safety_mcp.check_drug_interaction("aspirin", "ibuprofen")
    )

    assert unverified["source"] == "UNVERIFIED - demo only"
    assert labelled["source"].startswith("FDA drug labeling")

    listed = json.loads(drug_safety_mcp.list_known_interactions())
    assert all(item["source"] for item in listed["interactions"])


def test_hospital_db_connection_has_a_timeout(monkeypatch):
    seen = {}
    monkeypatch.setattr(hospital_db_mcp, "DATABASE_URL", "postgresql://x/y")
    monkeypatch.setattr(hospital_db_mcp.psycopg, "connect",
                        lambda url, **kwargs: seen.update(kwargs))

    hospital_db_mcp.get_connection()

    assert seen == {"connect_timeout": 5}


def test_icd_entity_accepts_a_release_uri_on_id_who_int_only(monkeypatch):
    seen = []
    monkeypatch.setattr(who_icd_mcp_server, "who_get",
                        lambda url, params=None: seen.append(url) or {"code": "5A11"})

    ok = json.loads(who_icd_mcp_server.get_icd11_entity(
        "http://id.who.int/icd/release/11/2025-01/mms/119724091"))
    bad = json.loads(who_icd_mcp_server.get_icd11_entity(
        "http://evil.example/icd/release/11/2025-01/mms/119724091"))

    assert ok["entity"]["code"] == "5A11"
    assert seen == ["https://id.who.int/icd/release/11/2025-01/mms/119724091"]
    assert "error" in bad


def test_icd_code_info_checks_the_code_shape(monkeypatch):
    seen = []
    monkeypatch.setattr(who_icd_mcp_server, "who_get",
                        lambda url, params=None: seen.append(url) or {})

    who_icd_mcp_server.get_icd11_code_info("5a11")
    reply = json.loads(who_icd_mcp_server.get_icd11_code_info("../x"))

    assert seen == [f"https://id.who.int/icd/release/11/"
                    f"{who_icd_mcp_server.RELEASE}/mms/codeinfo/5A11"]
    assert "error" in reply
