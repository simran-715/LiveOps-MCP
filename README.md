# Live Operations Console (MCP-Based Enterprise Operations Assistant)

A live dark-mode operations console backed by public Statuspage v2 feeds, three STDIO MCP servers, and an optional Groq-powered natural-language assistant.

## Architecture

```mermaid
flowchart LR
  UI[Ops console]
  API[FastAPI]
  Host[MCP host plus Groq]
  SH[service-health]
  TK[support-ticket]
  CH[change-management]
  SP[Statuspage client]
  Live[Public status pages]
  UI --> API
  API --> Host
  API --> SP
  Host --> SH
  Host --> TK
  Host --> CH
  SH --> SP
  TK --> SP
  CH --> SP
  SP --> Live
```

- **Live dashboard (`src/web/server.py` / `src/web/app.py` + `web/`)** reads `StatusPageClient` directly so the board stays live even when `GROQ_API_KEY` is unset.
- **Natural-language queries (`src/host.py`)** run through the MCP host and the three STDIO servers (`service-health`, `support-ticket`, `change-management`).
- **Shared provider (`src/providers/statuspage.py`)** fetches Statuspage v2 endpoints with a short timeout, one retry, 60-second in-memory cache, and last-good disk snapshot at `outputs/cache/statuspage.json`.

## Tech Stack

- **Backend & API**: Python 3.12+, FastAPI, Uvicorn (or built-in `http.server` via `src.web.server`), `httpx`, `python-dotenv`
- **MCP & AI**: `fastmcp` (3 STDIO MCP servers), `mcp-use`, `langchain-groq` (Groq LLM)
- **Frontend**: Vanilla HTML, CSS, and JavaScript (`web/`, no Node build step)
- **Testing**: `pytest`, `pytest-asyncio`, recorded Statuspage v2 JSON fixtures

## How It Works

1. **Data Ingestion & Caching (`src/providers/statuspage.py`)**
   - `StatusPageClient` polls 8 public Statuspage v2 hosts (configured in `src/settings.py`) in parallel using a bounded `ThreadPoolExecutor` (`max_workers=4`).
   - For each host, it fetches `/api/v2/summary.json`, `/api/v2/incidents.json`, and `/api/v2/scheduled-maintenances.json` with a 12-second timeout and 1 retry. If a host fails, it is skipped and recorded in `meta.failures` while the remaining hosts still load.
   - Results are cached in memory for `STATUS_CACHE_TTL` seconds (default `60`) and persisted to `outputs/cache/statuspage.json` as a last-good fallback if all live fetches fail.

2. **Normalization**
   - **Services**: Each Statuspage component is mapped to `HEALTHY` (`operational`), `DEGRADED` (`degraded_performance` / `partial_outage`), `UNHEALTHY` (`major_outage`), or `MAINTENANCE` (`under_maintenance`).
   - **Incidents & Tickets**: Unresolved incidents (`investigating`, `identified`, `monitoring`) are marked `active: true`. Incidents are also mapped to customer-impact ticket records with priority `P1` (`critical` / `major`), `P2` (`minor`), or `P3` (`none` / `maintenance`).
   - **Changes**: Scheduled and recently completed maintenance windows are sorted newest first with affected components, start time, status, and impact.

3. **Three STDIO MCP Servers (`servers/`)**
   - `service_health_server.py`: `list_services`, `get_service_health`, `get_active_incidents`
   - `support_ticket_server.py`: `search_ticket`, `get_ticket_details`, `get_high_priority_tickets`
   - `change_management_server.py`: `list_recent_changes`, `get_change_details`, `get_changes_for_service`
   - All three servers call `get_provider()` from `src/providers/statuspage.py` and are spawned automatically as STDIO subprocesses by `src/host.py` via `src/config.py`.

4. **Web Console & Ask Flow (`src/web/server.py`, `web/`, `src/host.py`)**
   - `web/index.html`, `web/styles.css`, and `web/app.js` render a dark operations console with 5 views (Command center, Services, Incidents & tickets, Changes, Ask) and auto-refresh every 60 seconds.
   - `/api/overview`, `/api/services`, `/api/incidents`, `/api/changes`, and `/health` read directly from `StatusPageClient`.
   - `/api/ask` delegates to `ask_operations()` in `src/host.py`, which runs `MCPAgent` with Groq (`llama-3.3-70b-versatile`) over the 3 STDIO MCP servers and safely parses the JSON response (or returns a structured error payload if `GROQ_API_KEY` is missing or the LLM returns invalid JSON).

## Live Sources (no API key required)

GitHub, Cloudflare, OpenAI, Stripe, Discord, Datadog, Dropbox, and Zoom.

Endpoints polled per host:
- `/api/v2/summary.json`
- `/api/v2/incidents.json`
- `/api/v2/scheduled-maintenances.json`

## Setup

1. Copy the example environment file:

   ```bash
   cp .env.example .env
   ```

2. Install dependencies:

   ```bash
   uv sync
   ```

Environment variables (all optional for the live board):
- `GROQ_API_KEY` — required only for natural-language Ask queries (`src/host.py` and `/api/ask`)
- `GROQ_MODEL` — defaults to `llama-3.3-70b-versatile`
- `STATUS_CACHE_TTL` — cache TTL in seconds (default `60`)
- `STATUS_PAGES` — optional `Name|https://status.example.com,...` override

## How to Run

### 1. Live Operations Console (Web UI)

Start the built-in Python server :

```bash
python -m src.web.server
```

*(If you prefer FastAPI + Uvicorn: `uv run python -m uvicorn src.web.app:app --reload`)*

Then open `http://127.0.0.1:8000` in your browser:
- **Command center**: live counts, status mix, active incidents, upcoming maintenance, and source health
- **Services**: filterable component grid by platform and status
- **Incidents & tickets**: incident list and public update thread
- **Changes**: maintenance timeline tied to affected services
- **Ask**: natural-language query box (requires `GROQ_API_KEY`; the rest of the console works without it)
- **Health endpoint**: `http://127.0.0.1:8000/health`

### 2. Terminal MCP Host (Optional CLI)

To run natural-language queries directly in the terminal (requires `GROQ_API_KEY` in `.env`):

```bash
uv run python -m src.host
```

## Tests

Unit tests use recorded fixtures under `tests/fixtures/` with no live network calls:

```bash
uv run python -m pytest tests/test_service_health_tools.py tests/test_ticket_tools.py tests/test_change_tools.py
```

## Limitations

This project visualizes **public status page data**, not an internal ITSM, ticketing, or telemetry/metrics system. It does not invent error rates, latency, or rollback availability.
