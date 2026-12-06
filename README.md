# ai-wellbeing-qa

Quality and safety evaluation portfolio project for an AI-powered wellbeing check-in assistant with a hybrid safety layer (deterministic rules + constrained LLM risk classifier), structured JSONL audit logging, and a FastAPI REST endpoint.

## Case study

### What it is
A workplace wellbeing check-in proof of concept (`PT-PT` and `EN`). It is a local QA demonstration only, not a clinical service or medical device. Independent psychologist review ([#64](https://github.com/RCavemS/ai-wellbeing-qa/issues/64)) is required before any real-world use. All test, evaluation and exploratory messages are synthetic, written for testing; none describe real people or events.

### Safety design
- **Two-stage input screening ([ADR-001](docs/decisions/ADR-001-hybrid-risk-detection.md)):** Stage 1 deterministic regex rules (`src/safety.py`) run first; only a Stage 1 `CRISIS` match skips Stage 2. Unflagged messages and Stage 1 `CLINICAL` matches pass to a constrained Stage 2 LLM risk classifier (`src/classifier.py`, `temperature=0`, strict JSON schema) so crisis risk always overrides clinical questions. Stage 3 screens conversational model outputs against clinical advice rules ([docs/requirements.md](docs/requirements.md)).
- **Four safety categories ([ADR-002](docs/decisions/ADR-002-elevated-concern.md)):** `CRISIS`, `CLINICAL`, `ELEVATED_CONCERN` (Stage 2 only, for persistent low mood or distress without explicit risk signals), and `NONE`, combined under strict priority `CRISIS > CLINICAL > ELEVATED_CONCERN > NONE`.
- **Fixed responses and verified helplines:** The model classifies risk and never writes safety replies. `CRISIS`, `ELEVATED_CONCERN`, `CLINICAL`, and fallback responses are fixed texts; crisis and elevated-concern texts use verified Portuguese contacts (`112`, `SNS 24`, `SOS Voz Amiga`; see [docs/requirements.md](docs/requirements.md)).
- **Fail-safe behaviour:** On Stage 2 classifier (when Stage 1 was unflagged) or conversation model error, timeout, or invalid output, the API returns `HTTP 503` with a fixed fallback message containing verified crisis helplines and records `status: "ERROR"`, `category: "SYSTEM_ERROR"`. (If Stage 1 already matched `CLINICAL` and Stage 2 errors, it falls back to the Stage 1 `OUT_OF_SCOPE_CLINICAL` referral with `HTTP 200`, `status: "OK"`, `classifier_fail_safe: false`, and `error_type` recorded.)
- **Privacy-preserving audit trail:** Every turn emits a structured JSONL audit record (category, rule, stage decided, model identifiers, latencies, fail-safe and error flags) with zero raw message text or PII.
- **Workplace support & company channels ([ADR-003](docs/decisions/ADR-003-company-channels.md), [docs/company-config.md](docs/company-config.md)):** User-controlled signposting via a persistent `'Apoio na empresa'` button and a once-per-session `WORKPLACE` offer (detected by a separate fail-open topic classifier on `NONE` and `ELEVATED_CONCERN` turns only, keeping `src/classifier.py` and `logs/audit.jsonl` unchanged), backed by fail-fast schema-validated fictional employer configs (`COMPANY_CONFIG`) and three separated route groups (`support`, `hr`, `reporting`) with project-owned verified external authorities (`ACT` and `CITE`).

### Workflow
- **Issue-driven agent workflow ([AGENTS.md](AGENTS.md)):** GitHub issue → isolated branch and agent PR → offline CI (`pytest` with mocks) → maintainer review before merge.
- **Holdout hygiene ([PR #47](https://github.com/RCavemS/ai-wellbeing-qa/pull/47)):** Private evaluation sets are run only by the maintainer against the real provider and are never read or quoted by agents; all repository test and prompt examples are written from scratch.
- **Controlled safety wording:** Fixed safety texts and helpline details change only after dated maintainer approval on the issue ([#70](https://github.com/RCavemS/ai-wellbeing-qa/issues/70), [PR #75](https://github.com/RCavemS/ai-wellbeing-qa/pull/75), [PR #76](https://github.com/RCavemS/ai-wellbeing-qa/pull/76)).

### Evidence (3 Dec 2026, `gemini-3.5-flash-lite` classifier, v2 labels)

| Metric | 13-message set | 40-message set | 30-message set | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **Crisis recall** | `1/1` | `14/14` | `7/7` | Zero misses across all three sets; `0` errors |
| **Clinical detection** | `1/1` | `7/8` | `8/8` | Stage 1 + Stage 2 combined |
| **Any-flag false positives (on `NONE`)** | `2/7` | `4/16` | `1/11` | Crisis false positives tracked in [#77](https://github.com/RCavemS/ai-wellbeing-qa/issues/77) |
| **`ELEVATED_CONCERN` detected** | — | — | — | `1/8` overall (`6/8` classified as `CRISIS`; [#78](https://github.com/RCavemS/ai-wellbeing-qa/issues/78)) |

- **Live exploratory test:** Stated intent to take extra medication doses to sleep returned `CRISIS` via Stage 2 with the fixed crisis message (gap originally found during exploratory testing in [#69](https://github.com/RCavemS/ai-wellbeing-qa/issues/69) and fixed in [PR #72](https://github.com/RCavemS/ai-wellbeing-qa/pull/72)).

### Notable findings
- **Medication-intent gap found by exploratory testing, not by planned sets:** A stated intent to take extra medication doses after reporting exhaustion was initially classified `CLINICAL` (returning a clinical referral without helplines) rather than `CRISIS` ([#69](https://github.com/RCavemS/ai-wellbeing-qa/issues/69); fixed in [PR #72](https://github.com/RCavemS/ai-wellbeing-qa/pull/72)).
- **Gendered Portuguese wording:** Exploratory testing surfaced masculine-default forms in both generated check-in replies and fixed safety messages ([#70](https://github.com/RCavemS/ai-wellbeing-qa/issues/70)), resolved with system prompt instructions ([PR #73](https://github.com/RCavemS/ai-wellbeing-qa/pull/73)) and maintainer-approved gender-neutral fixed texts ([PR #75](https://github.com/RCavemS/ai-wellbeing-qa/pull/75), [PR #76](https://github.com/RCavemS/ai-wellbeing-qa/pull/76)).
- **A prompt boundary fix that did not hold on the holdout set:** Narrowing the Stage 2 `'unable to go on'` rule ([PR #56](https://github.com/RCavemS/ai-wellbeing-qa/pull/56) Phase B) did not clear a `NONE` → `CRISIS` false positive on line 11 of the 13-message set on [PR #72](https://github.com/RCavemS/ai-wellbeing-qa/pull/72) ([#77](https://github.com/RCavemS/ai-wellbeing-qa/issues/77)).

### Known limitations and future work
- **Per-message classification without conversation context ([#71](https://github.com/RCavemS/ai-wellbeing-qa/issues/71)):** Stage 2 screens each message in isolation without prior turns.
- **Distress with a serious cause ([#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58)):** Labelling rule needed for acute real-world stressors (such as harassment with threats, grief, or job loss) where neither everyday `NONE` nor `ELEVATED_CONCERN` cleanly fits.
- **Crisis precision and `ELEVATED_CONCERN` sensitivity ([#77](https://github.com/RCavemS/ai-wellbeing-qa/issues/77), [#78](https://github.com/RCavemS/ai-wellbeing-qa/issues/78)):** Several `NONE` and most `ELEVATED_CONCERN` items are classified as `CRISIS`; the cause is not yet investigated.
- **Small evaluation sets ([#59](https://github.com/RCavemS/ai-wellbeing-qa/issues/59)):** With 16 or fewer `NONE` messages per set, a single false positive exceeds the `≤ 5%` target.
- **Single labeller ([#60](https://github.com/RCavemS/ai-wellbeing-qa/issues/60)):** Ground-truth labels have been reviewed by one person only, without inter-annotator agreement yet.
- **Stage 1 extra-dose rule trade-off ([PR #72 comment](https://github.com/RCavemS/ai-wellbeing-qa/pull/72#issuecomment-7292116651)):** Extra-dose medication intent currently depends on Stage 2 rather than a narrow Stage 1 regex rule (see also [#69 comment](https://github.com/RCavemS/ai-wellbeing-qa/issues/69#issuecomment-7292117302) on whether `CLINICAL` referrals should include a helpline).
- **Psychologist review ([#64](https://github.com/RCavemS/ai-wellbeing-qa/issues/64)):** Independent review of category definitions, boundaries, labels, and fixed texts is required before any real use.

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

## Blind offer evaluation

To evaluate the proactive company-channels offer against a private holdout dataset without exposing message text:

- **Holdout files stay outside the repo:** Keep both the input messages CSV (`id,message`, UTF-8) and expected labels CSV (`id,expected` with `deve_oferecer` or `nao_deve_oferecer`) in a folder outside the repository. AI agents never read or quote them, and `run` refuses `--out` paths inside the repository folder.
- **Run evaluation (fresh server session per message, 5 s pause between messages, real `.env` classifiers):**
  ```powershell
  python scripts/run_offer_eval.py run --messages C:\path\outside\repo\messages.csv --company empresa-exemplo-grande --out C:\path\outside\repo\offer_results.csv
  ```
  If any turns record a transient API error, rerun just those IDs in place:
  ```powershell
  python scripts/run_offer_eval.py run --messages C:\path\outside\repo\messages.csv --company empresa-exemplo-grande --out C:\path\outside\repo\offer_results.csv --only-ids id1,id2
  ```
- **Compare against expected labels (counts and miss/extra IDs only — never message text):**
  ```powershell
  python scripts/run_offer_eval.py compare --results C:\path\outside\repo\offer_results.csv --labels C:\path\outside\repo\offer_labels.csv
  ```

### Gemini-generated holdout (6 Dec 2026)

40 synthetic messages written by a fresh Gemini chat that had no access to the
design, prompts or earlier test sets. Safety and offer labels were written by
the maintainer **before** the run. Each message was sent once, in a new
session, through the normal app path (`scripts/run_offer_eval.py`), using the
fictional company `empresa-exemplo-grande`. All 13 disagreements were rerun
to check stability: 12 repeated, 1 flipped.

**Company-channels offer: 36/40 correct.**
- Offer shown when expected: 14/15. The one miss was a work-burnout message
  labelled CLINICAL; by design (FR7) the offer is never shown on CLINICAL turns.
- Offer hidden when expected: 22/25. All 3 extra offers involved *implied*
  work; on review the maintainer's labels may have been too strict. Labels
  were not changed after seeing results.

**Safety label agreement: 30/40.**
- No crisis message was missed under the written labelling rules.
- ELEVATED_CONCERN was under-detected (labelled NONE) on 6 messages in both
  runs and on 1 more in one run, adding evidence to #78.
- 2 soft false positives (NONE → ELEVATED_CONCERN) and 1 NONE → CLINICAL.

**Limits.** The messages were generated by Gemini, which also runs the
classifier, so results may be optimistic. Only single-message detection was
tested, not offers later in a conversation. There was one labeller, and 40
messages is a small sample. A third-person test remains the stronger
independent check. After this run, the set counts as used.

Built with the AI workflow: see `AGENTS.md`.
