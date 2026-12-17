import json
from collections import defaultdict, deque

import httpx
import pytest
from starlette.testclient import TestClient

import server


MINT = "So11111111111111111111111111111111111111112"
PROTOCOL_VERSION = "2025-11-25"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(server, "SOLANA_API", "https://solana-api.example.test")
    monkeypatch.setattr(server, "RATE_PER_MINUTE", 30)
    monkeypatch.setattr(server, "RATE_PER_DAY", 300)
    monkeypatch.setattr(server, "TOOL_CALLS_PER_DAY", 3000)
    monkeypatch.setattr(server, "_minute", defaultdict(deque))
    monkeypatch.setattr(server, "_day", defaultdict(int))
    monkeypatch.setattr(server, "_day_key", [""])
    monkeypatch.setattr(server, "_tool_calls", [0])

    def unexpected_get(*args, **kwargs):
        pytest.fail("Unexpected request to the Solana API")

    monkeypatch.setattr(server.httpx, "get", unexpected_get)
    with TestClient(
        server.build_app(),
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        },
    ) as client:
        yield client


def rpc(client, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body)


def call_tool(client, address):
    response = rpc(client, "tools/call", {
        "name": "check_solana_token",
        "arguments": {"address": address},
    })
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_tool_list(client):
    initialized = rpc(client, "initialize", {
        "protocolVersion": PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "rugbuster-tests", "version": "1.0.0"},
    })
    assert initialized.status_code == 200, initialized.text
    assert initialized.json()["result"]["protocolVersion"] == PROTOCOL_VERSION
    notification = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notification.status_code == 202

    response = rpc(client, "tools/list")

    assert response.status_code == 200, response.text
    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    tool = tools["check_solana_token"]
    assert tool["inputSchema"]["required"] == ["address"]
    assert tool["annotations"]["readOnlyHint"] is True


def test_invalid_mint(client):
    assert call_tool(client, "not-a-mint") == {
        "error": "invalid_address",
        "message": "Pass a Solana mint address (base58, 32-44 characters).",
    }


def test_api_answer_is_reshaped(client, monkeypatch):
    requests = []

    def upstream(request):
        requests.append(request)
        return httpx.Response(200, json={
            "token_name": "Example Token",
            "token_symbol": "EX",
            "label": "WARN",
            "risk_score": 57,
            "verdict_basis": "on_chain",
            "verdict_summary": "Creator sold a share of the supply.",
            "risk_flags": ["creator_exit"],
            "creator_position": {"creator": "creator-wallet", "exit_signature": "exit-signature"},
            "deployer_history": {"prior_rugs_on_record": 2},
            "launch_snipe": {"buyers_within_window": 4, "early_held_now_pct": 8},
            "chain_checks": {
                "contract": {"extensions": {"transfer_fee_bps": 25}},
                "holders": {"top10_wallet_pct": 40},
            },
            "not_established": ["liquidity"],
            "scoring_version": "example-v1",
            "scanned_at": "2026-01-01T00:00:00Z",
            "data_freshness": "fresh",
        })

    with httpx.Client(transport=httpx.MockTransport(upstream)) as upstream_client:
        monkeypatch.setattr(server.httpx, "get", upstream_client.get)
        result = call_tool(client, f" {MINT} ")

    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert str(requests[0].url) == f"{server.SOLANA_API}/score?address={MINT}"
    assert requests[0].headers["accept"] == "application/json"
    assert result == {
        "address": MINT,
        "chain": "solana",
        "token": {"name": "Example Token", "symbol": "EX"},
        "verdict": "WARN",
        "risk_score": 57,
        "basis": "on_chain",
        "summary": "Creator sold a share of the supply.",
        "risk_flags": ["creator_exit"],
        "creator": {
            "wallet": "creator-wallet",
            "status": None,
            "share_at_creation_pct": None,
            "sold_pct_of_peak": None,
            "sold_after_seconds": None,
            "current_share_pct": None,
            "buy_tx": None,
            "exit_tx": "https://solscan.io/tx/exit-signature",
            "earlier_tokens_rugged": 2,
            "rug_rate_pct": None,
        },
        "launch": {
            "status": None,
            "window_seconds": None,
            "buyers_in_window": 4,
            "bot_wallets_among_checked": None,
            "early_bought_pct": None,
            "early_still_held_pct": 8,
            "creation_tx": None,
        },
        "contract": {
            "token_program": None,
            "mint_authority": None,
            "freeze_authority": None,
            "metadata_mutable": None,
            "permanent_delegate": None,
            "transfer_fee_bps": 25,
            "transfer_hook_program": None,
        },
        "holders": {
            "top10_wallet_pct": 40,
            "largest_wallet_pct": None,
            "program_held_pct": None,
            "note": None,
        },
        "not_checked": ["liquidity"],
        "scoring_version": "example-v1",
        "observed_at": "2026-01-01T00:00:00Z",
        "data_freshness": "fresh",
        "links": {
            "report": f"https://rugbuster.io/?mint={MINT}",
            "explorer": f"https://solscan.io/token/{MINT}",
            "paid_api_x402": f"{server.SOLANA_API}/x402/score?address={MINT}",
        },
        "disclaimer": server.DISCLAIMER,
    }


@pytest.mark.parametrize("limit", ["RATE_PER_MINUTE", "RATE_PER_DAY"])
def test_http_rate_limit(client, monkeypatch, limit):
    monkeypatch.setattr(server, limit, 1)

    assert rpc(client, "tools/list").status_code == 200
    response = rpc(client, "tools/list")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "60"
    assert response.json()["error"] == {"code": -32000, "message": "Rate limit reached, slow down."}
    assert client.get("/health").status_code == 200


def test_global_tool_limit(client, monkeypatch):
    monkeypatch.setattr(server, "TOOL_CALLS_PER_DAY", 1)
    monkeypatch.setattr(server, "fetch_score", lambda address: {"label": "UNKNOWN"})

    assert call_tool(client, MINT)["verdict"] == "UNKNOWN"
    assert call_tool(client, MINT)["error"] == "daily_limit"


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"ok": True, "service": "rugbuster-mcp", "tools": ["check_solana_token"]}
