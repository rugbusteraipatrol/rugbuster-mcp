# RugBuster MCP

[![rugbusteraipatrol/rugbuster-mcp MCP server](https://glama.ai/mcp/servers/rugbusteraipatrol/rugbuster-mcp/badges/score.svg)](https://glama.ai/mcp/servers/rugbusteraipatrol/rugbuster-mcp)

RugBuster MCP is a free, read-only server that checks Solana tokens for signs of a rug pull. It calls the RugBuster Solana API and returns the API's verdict, risk score, and on-chain findings in a format MCP clients can use. It uses stateless Streamable HTTP with JSON responses and requires no authentication.

Public endpoint: `https://mcp.rugbuster.io/mcp` (free, no sign-in, rate-limited).

## Try it on Glama

RugBuster is listed on [Glama](https://glama.ai/mcp/servers/rugbusteraipatrol/rugbuster-mcp). There you can browse the server's tools, check its quality score, and test it online with the [MCP Inspector](https://glama.ai/mcp/inspector) before connecting it to your own client.

## Connect an MCP client

### Claude Desktop

Open **Connectors**, choose **Add custom connector**, and enter `https://mcp.rugbuster.io/mcp` as the remote server URL. Select **No sign-in** if prompted, then enable the connector for the conversation. Claude's remote connector requires a publicly reachable HTTPS URL. [Claude custom connector documentation](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)

### Cursor

Add the following to `.cursor/mcp.json` in your project or `~/.cursor/mcp.json` for all projects. [Cursor MCP configuration guide](https://cursor.com/guides/coding-agent-mcp)

```json
{
  "mcpServers": {
    "rugbuster": {
      "url": "https://mcp.rugbuster.io/mcp"
    }
  }
}
```

### Other MCP clients

Choose **Streamable HTTP** and set the URL to `https://mcp.rugbuster.io/mcp`. Leave credentials and custom headers empty. The following example shows the workspace `.mcp.json` format for VS Code with Copilot. [VS Code MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)

```json
{
  "mcpServers": {
    "rugbuster": {
      "type": "http",
      "url": "https://mcp.rugbuster.io/mcp",
      "tools": ["*"]
    }
  }
}
```

## Tool and results

`check_solana_token` takes one required string, `address`, containing a Solana token mint. The tool accepts 32 to 44 base58 characters after trimming whitespace.

```json
{"address": "So11111111111111111111111111111111111111112"}
```

| Field | Meaning |
| --- | --- |
| `address`, `chain` | Submitted mint address and `solana`. |
| `token` | Token `name` and `symbol`. |
| `verdict`, `risk_score` | Upstream verdict (`DANGER`, `WARN`, `GOOD`, or `UNKNOWN`) and numeric score on a 0 to 100 scale. |
| `basis`, `summary`, `risk_flags` | Basis for the verdict, summary, and reported risk flags. |
| `creator` | Creator wallet, position status, supply share, sale timing and size, transaction links, and prior rug history when available. |
| `launch` | Early-buy window, buyer counts and shares, and the creation transaction when available. |
| `contract` | Token program, mint and freeze authorities, metadata mutability, and supported Token-2022 controls. |
| `holders` | Wallet concentration, program-held supply, and an upstream note. |
| `not_checked` | Checks the upstream API could not establish. |
| `scoring_version`, `observed_at`, `data_freshness` | Scoring version, observation timestamp, and freshness reported by the upstream API. |
| `links` | RugBuster report, Solscan token page, and paid x402 score URL. |
| `disclaimer` | How to interpret the on-chain observations. |

Unavailable values can be `null`. Tool errors include `invalid_address`, `unavailable` when the upstream read fails, and `daily_limit` when the shared quota is exhausted.

## Run locally

Use Python 3.12. On macOS or Linux:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py
```

On Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe server.py
```

Connect a local Streamable HTTP client to `http://127.0.0.1:8080/mcp`. `GET http://127.0.0.1:8080/health` returns JSON with the service and tool names.

Railway Railpack reads `.python-version` and uses the `web` process in `Procfile`. The process binds to `0.0.0.0` on Railway's `PORT`. Set the Railway health check path to `/health`. [Railway build configuration](https://docs.railway.com/builds/build-configuration)

## Environment variables and limits

| Variable | Default | Purpose |
| --- | --- | --- |
| `SOLANA_API` | `https://rugbuster-solana-api-production.up.railway.app` | Base URL for `/score` and generated paid score links. |
| `PORT` | `8080` locally | HTTP listen port. Railway supplies its own value. |
| `ALLOWED_HOSTS` | Empty | Optional comma-separated MCP Host allowlist. Setting it enables the SDK's Host and Origin checks. |
| `RATE_PER_MINUTE` | `30` | MCP POST requests per client IP in a rolling 60-second window. |
| `RATE_PER_DAY` | `300` | MCP POST requests per client IP per UTC day. |
| `TOOL_CALLS_PER_DAY` | `3000` | Shared quota per UTC day for calls with a valid-format mint. |
| `OPENAI_APPS_CHALLENGE` | Empty | Optional token served at `/.well-known/openai-apps-challenge`. |

The HTTP limits return `429` with `Retry-After: 60`. Counters live in memory per process and reset on restart. Behind a reverse proxy, client limits depend on the proxy supplying the client IP as the first `X-Forwarded-For` value.

## Tests

In the virtual environment, run:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The suite sends requests to the ASGI app in-process and mocks the Solana API.

## Disclaimer and license

RugBuster reports on-chain observations. This is not financial advice. A `GOOD` verdict means the checks that ran found no creator-side risk. It does not establish that a token is safe. Review `not_checked` for gaps in coverage.

[RugBuster](https://rugbuster.io) · [Paid x402 API specification](https://x402.rugbuster.io/openapi.json) · [MIT License](LICENSE)
