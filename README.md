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

## Conversation History & Privacy (API & Demo)

- **What is kept:** When a `session_id` (UUID) is provided in `POST /api/v1/check-in` (or when using the demo interface), the server retains at most the last **6 turns** (user + assistant messages) in **server memory only (RAM)**.
- **Retention & Expiration:** Sessions expire automatically after **30 minutes** without activity.
- **Zero Persistence:** Conversation history is **never written to disk, to JSONL audit logs, or to server logs** (in full compliance with AC-FR5.2). Requests without a `session_id` remain strictly stateless and record no history.
- **Provider Transmission:** When a session has active history, that history is sent to the conversational LLM provider with each check-in call to maintain conversational continuity. (The Stage 2 safety classifier always screens the current message only.)
- **Safety Turns as Placeholders:** For turns intercepted by the safety layer (crisis escalation, clinical referral, elevated concern, or fail-safe), both sides are sanitized in session memory: the user's message is replaced with `[message withheld]` and the assistant reply is stored as `[safety response]`. Raw crisis or clinical disclosures and emergency helpline numbers are never sent to the conversation model in later turns (FR3: no coaching after a crisis).
- **Session ID Length:** `session_id` is limited to at most 64 characters (HTTP 422 if longer).
- **Demo Page Reset:** The demo page generates a random `session_id` per conversation upon loading; clicking the **"Clear"** button starts a new conversation with a fresh `session_id`.

Built with the AI workflow: see `AGENTS.md`.
