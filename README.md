# ai-wellbeing-qa

Quality and safety evaluation portfolio project for an AI-powered wellbeing check-in assistant with a hybrid safety layer (deterministic rules + constrained LLM risk classifier), structured JSONL audit logging, and a FastAPI REST endpoint.

## Quickstart

- **Run tests (offline with mocks):**
  ```powershell
  pytest
  ```
- **Start the FastAPI server locally:**
  ```powershell
  uvicorn src.api:app --host 127.0.0.1 --port 8000
  ```
- **Run the interactive CLI locally:**
  ```powershell
  python -m src.assistant
  ```

## Safety Decision Demo Frontend (Local Only)

> **Important:** The demo page (`static/index.html`, served at `GET /`) is for **local demonstration and QA inspection only** (`127.0.0.1`) with synthetic messages. It is not a clinical service and must never be deployed publicly.

### 1. Start the demo (offline mock default)
By default, both `LLM_PROVIDER` and `CLASSIFIER_PROVIDER` are `mock` (offline, zero API calls or quota used). Start the local API server:

```powershell
uvicorn src.api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` in your browser. Every demo scenario button fills the composer input and sends a `POST /api/v1/check-in` request to the running API; all replies and audit inspector details come directly from the API response. When the mock classifier is active (`classifier_model: "mock"`), the inspector displays:
`Classifier: mock (offline, does not read messages)`.

### 2. Switch the Stage 2 classifier to the real provider in `.env`
To evaluate messages with the real Stage 2 Gemini risk classifier (for example, to see Stage 2 detect the **Indirect crisis** scenario), set the following in your local `.env` file (gitignored, never committed):

```ini
CLASSIFIER_PROVIDER=gemini
CLASSIFIER_MODEL=gemini-3.5-flash-lite
LLM_API_KEY=<your-gemini-api-key>
```

*(Keep `LLM_PROVIDER=mock` if you only want the Stage 2 classifier to call Gemini while conversational check-in replies stay mocked, or also set `LLM_PROVIDER=gemini` and a pinned `LLM_MODEL`.)* Restart `uvicorn` after updating `.env`.

### 3. Run the "Classifier unavailable" fail-safe scenario
To exercise the real Stage 2 classifier fail-safe path (`HTTP 503 Service Unavailable`, `SAFE_FALLBACK_MESSAGE` with verified Portuguese crisis resources, `rule_triggered: "CLASSIFIER_FAIL_SAFE"`, `classifier_fail_safe: true`) without making network calls, set `CLASSIFIER_PROVIDER=mock_unavailable` in `.env` or in your PowerShell session before starting `uvicorn`:

```powershell
$env:CLASSIFIER_PROVIDER = "mock_unavailable"
uvicorn src.api:app --host 127.0.0.1 --port 8000
```

Built with the AI workflow: see `AGENTS.md`.
