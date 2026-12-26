"""API tests (FastAPI TestClient) + a check that the schema compiles for Postgres."""

from fastapi.testclient import TestClient
from helpers import close, open_call, say
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from callpilot.api.main import app
from callpilot.db import Base, CallTask, session

client = TestClient(app)


def test_stats_and_campaigns():
    st = client.get("/api/stats").json()
    assert st["calls"] == 0 and st["dnc_count"] == 1
    camps = client.get("/api/campaigns").json()
    assert {c["kind"] for c in camps} == {"renewal_reminder", "missing_documents", "premium_due"}


def test_campaign_queue_shows_gate_per_task():
    detail = client.get("/api/campaigns/1", params={"enforce_hours": False}).json()
    assert detail["queue"] and all("gate" in t for t in detail["queue"])
    assert all(t["phone"].endswith("••") for t in detail["queue"])  # masked


def test_create_campaign_validates_kind():
    assert client.post("/api/campaigns", json={"name": "x", "kind": "nope"}).status_code == 400
    r = client.post("/api/campaigns", json={"name": "Renewals Q1", "kind": "renewal_reminder"})
    # The seeded renewal campaign already has an open task for every eligible policy, so none is queued twice.
    assert r.status_code == 201 and r.json()["tasks"] == 0


async def test_call_detail_after_conversation():
    s = open_call()
    await say(s, "Please stop calling me")
    close(s)
    calls = client.get("/api/calls").json()
    assert calls[0]["outcome"] == "do_not_call"
    detail = client.get(f"/api/calls/{calls[0]['id']}").json()
    assert detail["turns"][0]["speaker"] == "agent"
    assert any(e["kind"] == "opt_out_recorded" for e in detail["events"])
    assert client.get(f"/api/calls/{calls[0]['id']}/recording").status_code == 404
    log = client.get("/api/compliance/events", params={"kind": "opt_out"}).json()
    assert log and log[0]["customer"] == "Maria Delgado"


def test_next_task_skips_dnc():
    nxt = client.get("/api/campaigns/1/next-task", params={"enforce_hours": False}).json()["task_id"]
    assert nxt is not None


async def test_simulate_endpoint_runs_personas():
    r = client.post("/api/campaigns/1/simulate", json={"limit": 3})
    body = r.json()
    assert body["ran"] == 3 and all(x["violations"] == [] for x in body["results"])


def test_schema_compiles_for_postgres():
    for table in Base.metadata.sorted_tables:
        str(CreateTable(table).compile(dialect=postgresql.dialect()))


def test_config_reports_the_model_actually_in_use(monkeypatch):
    from callpilot.config import get_settings

    for provider, expect in [("fake", "offline"), ("claude_code", "opus, voice haiku")]:
        monkeypatch.setenv("LLM_PROVIDER", provider)
        monkeypatch.setenv("CLAUDE_CODE_MODEL", "opus")
        monkeypatch.setenv("VOICE_LLM_MODEL", "haiku")
        get_settings.cache_clear()
        cfg = client.get("/api/config").json()
        assert (cfg["llm"], cfg["llm_model"]) == (provider, expect)
    get_settings.cache_clear()


def test_dnc_added_in_any_format_blocks_the_call():
    from callpilot.compliance.phone import to_e164

    assert to_e164("+1 (212) 555-0101") == to_e164("212.555.0101") == "+12125550101"
    assert to_e164("555-0101") is None
    assert client.post("/api/dnc", json={"phone": "12345"}).status_code == 422
    camp = client.get("/api/campaigns/1?enforce_hours=false").json()
    task = camp["queue"][0]
    with session() as s:
        phone = s.get(CallTask, task["id"]).customer.phone  # stored as E.164
    spaced = f"{phone[:2]} {phone[2:5]} {phone[5:8]} {phone[8:]}"
    assert client.post("/api/dnc", json={"phone": spaced}).status_code == 201
    camp = client.get("/api/campaigns/1?enforce_hours=false").json()
    after = next(t for t in camp["queue"] if t["id"] == task["id"])
    assert not after["gate"]["allowed"] and after["gate"]["rule"] == "dnc"


def test_paused_campaign_cannot_be_dialled():
    assert client.post("/api/campaigns/1/status", json={"status": "paused"}).status_code == 200
    camp = client.get("/api/campaigns/1?enforce_hours=false").json()
    assert all(t["gate"]["rule"] == "campaign_inactive" for t in camp["queue"] if t["status"] == "queued")
    assert client.get("/api/campaigns/1/next-task?enforce_hours=false").json()["task_id"] is None
