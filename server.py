"""RugBuster remote MCP server: one read-only tool that checks a Solana token.

The verdict comes whole from the RugBuster Solana API (/score). This service
only reshapes it for AI agents and never scores anything itself, so the API
stays the single authority for every verdict.

Transport: streamable HTTP at /mcp (stateless, JSON responses), no auth.
Free and rate-limited; agents that can pay x402 get the paid URL in the answer.

Environment:
    SOLANA_API                 default https://rugbuster-solana-api-production.up.railway.app
    PORT                       default 8080
    ALLOWED_HOSTS              comma list for the Host header check (default: off)
    RATE_PER_MINUTE            per client IP, default 30
    RATE_PER_DAY               per client IP, default 300
    TOOL_CALLS_PER_DAY         all callers together, default 3000
    OPENAI_APPS_CHALLENGE      token served at /.well-known/openai-apps-challenge
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any

import httpx
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

SOLANA_API = os.getenv("SOLANA_API", "https://rugbuster-solana-api-production.up.railway.app").rstrip("/")
RATE_PER_MINUTE = int(os.getenv("RATE_PER_MINUTE", "30"))
RATE_PER_DAY = int(os.getenv("RATE_PER_DAY", "300"))
TOOL_CALLS_PER_DAY = int(os.getenv("TOOL_CALLS_PER_DAY", "3000"))
MINT = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
UA = "RugBuster-MCP/1.0 (+https://rugbuster.io)"

DISCLAIMER = (
    "Observations read from the Solana chain, not investment advice and not a safety guarantee. "
    "GOOD means no creator-side risk was found in what could be checked; see not_checked."
)

INSTRUCTIONS = (
    "RugBuster reads what a Solana token's creator did with their own supply, who bought in the "
    "first seconds after launch, the creator's earlier tokens, and contract controls. Use "
    "check_solana_token when a user asks whether a Solana token (mint address) shows rug-pull "
    "signs. Report the verdict and the findings as observations; never present GOOD as 'safe' "
    "and always mention what was not checked."
)

mcp = MCPServer(
    name="RugBuster",
    title="RugBuster Solana token check",
    instructions=INSTRUCTIONS,
    website_url="https://rugbuster.io",
    version="1.0.0",
)


# ---- usage limits -----------------------------------------------------------

_lock = threading.Lock()
_minute: dict[str, deque] = defaultdict(deque)
_day: dict[str, int] = defaultdict(int)
_day_key = [""]
_tool_calls = [0]


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _roll_day() -> None:
    if _day_key[0] != _today():
        _day_key[0] = _today()
        _day.clear()
        _tool_calls[0] = 0


def allow_request(client: str) -> bool:
    """Sliding one-minute window plus a daily count, per client IP."""
    now = time.monotonic()
    with _lock:
        _roll_day()
        window = _minute[client]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= RATE_PER_MINUTE or _day[client] >= RATE_PER_DAY:
            return False
        window.append(now)
        _day[client] += 1
        return True


def allow_tool_call() -> bool:
    with _lock:
        _roll_day()
        if _tool_calls[0] >= TOOL_CALLS_PER_DAY:
            return False
        _tool_calls[0] += 1
        return True


# ---- reshaping the API answer -------------------------------------------------

def _tx(signature: Any) -> str | None:
    return f"https://solscan.io/tx/{signature}" if isinstance(signature, str) and signature else None


def _creator(d: dict) -> dict:
    p = d.get("creator_position") if isinstance(d.get("creator_position"), dict) else {}
    h = d.get("deployer_history") if isinstance(d.get("deployer_history"), dict) else {}
    return {
        "wallet": p.get("creator") or h.get("creator"),
        "status": p.get("status"),
        "share_at_creation_pct": p.get("share_at_creation_pct"),
        "sold_pct_of_peak": p.get("sold_pct_of_peak"),
        "sold_after_seconds": p.get("sold_after_seconds"),
        "current_share_pct": p.get("current_share_pct"),
        "buy_tx": _tx(p.get("first_buy_signature")),
        "exit_tx": _tx(p.get("exit_signature")),
        "earlier_tokens_rugged": h.get("prior_rugs_on_record"),
        "rug_rate_pct": h.get("creator_rug_rate"),
    }


def _launch(d: dict) -> dict:
    s = d.get("launch_snipe") if isinstance(d.get("launch_snipe"), dict) else {}
    return {
        "status": s.get("status"),
        "window_seconds": s.get("window_seconds"),
        "buyers_in_window": s.get("buyers_within_window"),
        "bot_wallets_among_checked": s.get("bot_wallets_among_checked"),
        "early_bought_pct": s.get("early_bought_pct"),
        "early_still_held_pct": s.get("early_held_now_pct"),
        "creation_tx": _tx(s.get("creation_signature")),
    }


def _contract_and_holders(d: dict) -> tuple[dict, dict]:
    cc = d.get("chain_checks") if isinstance(d.get("chain_checks"), dict) else {}
    c = cc.get("contract") if isinstance(cc.get("contract"), dict) else {}
    h = cc.get("holders") if isinstance(cc.get("holders"), dict) else {}
    ext = c.get("extensions") if isinstance(c.get("extensions"), dict) else {}
    contract = {
        "token_program": c.get("token_program"),
        "mint_authority": c.get("mint_authority"),
        "freeze_authority": c.get("freeze_authority"),
        "metadata_mutable": c.get("metadata_mutable"),
        "permanent_delegate": ext.get("permanent_delegate"),
        "transfer_fee_bps": ext.get("transfer_fee_bps"),
        "transfer_hook_program": ext.get("transfer_hook_program"),
    }
    holders = {
        "top10_wallet_pct": h.get("top10_wallet_pct"),
        "largest_wallet_pct": h.get("largest_wallet_pct"),
        "program_held_pct": h.get("program_held_pct"),
        "note": h.get("note"),
    }
    return contract, holders


def reshape(address: str, d: dict) -> dict:
    contract, holders = _contract_and_holders(d)
    return {
        "address": address,
        "chain": "solana",
        "token": {"name": d.get("token_name"), "symbol": d.get("token_symbol")},
        "verdict": d.get("label"),
        "risk_score": d.get("risk_score"),
        "basis": d.get("verdict_basis"),
        "summary": d.get("verdict_summary") or d.get("note"),
        "risk_flags": d.get("risk_flags") or [],
        "creator": _creator(d),
        "launch": _launch(d),
        "contract": contract,
        "holders": holders,
        "not_checked": d.get("not_established") or [],
        "scoring_version": d.get("scoring_version"),
        "observed_at": d.get("observed_at") or d.get("scanned_at") or d.get("fetched_at"),
        "data_freshness": d.get("data_freshness"),
        "links": {
            "report": f"https://rugbuster.io/?mint={address}",
            "explorer": f"https://solscan.io/token/{address}",
            "paid_api_x402": f"{SOLANA_API}/x402/score?address={address}",
        },
        "disclaimer": DISCLAIMER,
    }


def fetch_score(address: str) -> dict | None:
    """One read of the API; a fresh token can take a while, so retry once."""
    for _ in range(2):
        try:
            r = httpx.get(f"{SOLANA_API}/score", params={"address": address},
                          headers={"User-Agent": UA, "Accept": "application/json"}, timeout=45)
            data = r.json()
            if r.status_code == 200 and isinstance(data, dict) and data.get("ok") is not False:
                return data
        except (httpx.HTTPError, ValueError):
            pass
    return None


@mcp.tool(
    name="check_solana_token",
    title="Check a Solana token for rug-pull signs",
    description=(
        "Check one Solana token (SPL / pump.fun mint address) for rug-pull signs before buying. "
        "Returns a verdict (DANGER, WARN, GOOD or UNKNOWN) with a 0-100 risk score and the on-chain "
        "findings behind it: what the creator did with their own supply (bought at creation, sold, "
        "when, with transaction links), how many wallets and bot wallets bought in the first seconds, "
        "the creator's earlier rugged tokens, mint/freeze authority and Token-2022 controls, holder "
        "concentration, and an explicit list of what could not be checked. Read-only; it never "
        "trades, signs or moves funds. Observations, not investment advice."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True),
)
def check_solana_token(address: str) -> dict:
    """address: the token's mint address on Solana (base58, 32-44 characters)."""
    address = (address or "").strip()
    started = time.monotonic()
    if not MINT.match(address):
        return {"error": "invalid_address", "message": "Pass a Solana mint address (base58, 32-44 characters)."}
    if not allow_tool_call():
        return {"error": "daily_limit", "message": "The free daily limit is used up. Try again tomorrow, or use links.paid_api_x402.",
                "links": {"paid_api_x402": f"{SOLANA_API}/x402/score?address={address}"}}
    data = fetch_score(address)
    if data is None:
        result = {"error": "unavailable", "message": "The token could not be read right now. Try again in a minute.",
                  "address": address, "disclaimer": DISCLAIMER}
    else:
        result = reshape(address, data)
    print(json.dumps({"event": "tool", "tool": "check_solana_token", "mint": address,
                      "verdict": result.get("verdict") or result.get("error"),
                      "ms": round((time.monotonic() - started) * 1000)}), flush=True)
    return result


# ---- plain HTTP routes ----------------------------------------------------------

@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request):
    return JSONResponse({"ok": True, "service": "rugbuster-mcp", "tools": ["check_solana_token"]})


@mcp.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_challenge(_: Request):
    token = os.getenv("OPENAI_APPS_CHALLENGE", "").strip()
    return PlainTextResponse(token) if token else PlainTextResponse("not configured", status_code=404)


def client_ip(scope: dict) -> str:
    for name, value in scope.get("headers") or []:
        if name == b"x-forwarded-for":
            return value.decode("latin-1").split(",")[0].strip()
    client = scope.get("client")
    return client[0] if client else "unknown"


class RateLimit:
    """Per-IP limit on the MCP endpoint; health and the challenge stay open."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "").startswith("/mcp") and scope.get("method") == "POST":
            if not allow_request(client_ip(scope)):
                response = JSONResponse({"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32000, "message": "Rate limit reached, slow down."}},
                                        status_code=429, headers={"Retry-After": "60"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_app():
    hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()]
    security = TransportSecuritySettings(enable_dns_rebinding_protection=bool(hosts),
                                         allowed_hosts=hosts, allowed_origins=[])
    app = mcp.streamable_http_app(stateless_http=True, json_response=True,
                                  transport_security=security, host="0.0.0.0")
    return RateLimit(app)


app = build_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")),
                proxy_headers=True, forwarded_allow_ips="*")
