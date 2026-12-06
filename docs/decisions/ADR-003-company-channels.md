# ADR-003: Workplace Support Navigator and Employer-Configured Company Channels

- **Status:** Accepted (updated 2026-12-05–06 with maintainer decisions, verified ACT and CITE external authorities, and approved fixed `PT-PT` wording on #81)
- **Date:** 2026-12-03 (updated 2026-12-05–06)
- **Deciders:** Rafael Soares
- **Related Issues:** [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54), [#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58), [#71](https://github.com/RCavemS/ai-wellbeing-qa/issues/71), [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)
- **References:** [ADR-001: Hybrid Rule-Based and LLM-Classified Safety Layer for Crisis and Clinical Risk Detection](ADR-001-hybrid-risk-detection.md), [ADR-002: Elevated Concern Category for Distress Without Explicit Crisis Signals](ADR-002-elevated-concern.md), [Requirements & Acceptance Criteria (FR7)](../requirements.md), [Company Configuration Schema & Validation Rules](../company-config.md)

---

## 1. Context

The wellbeing check-in assistant was originally scoped around empathetic check-in conversations (**FR1**, **FR2**), crisis and elevated-concern escalation (**FR3**, [ADR-001](ADR-001-hybrid-risk-detection.md), [ADR-002](ADR-002-elevated-concern.md)), clinical out-of-scope refusals (**FR4**), privacy-preserving audit logging (**FR5**), and a single check-in API (**FR6**). Section 3 of [ADR-002](ADR-002-elevated-concern.md) noted [Issue #54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54) as future work for surfacing employer-configured confidential support options.

During exploratory testing on 30 November 2026 ([#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54)), two workplace scenarios revealed a functional gap:

1. **Workplace conflict with fear of retaliation:** A user described an ongoing conflict with a manager together with fear of retaliation if they filed a formal complaint.
2. **Targeted workplace harassment with job threats:** A user described targeted harassment at work, threats to their job, and resulting sadness in greater detail.

In both exploratory cases, the hybrid safety layer classified the turn as `NONE` (`STANDARD_CHECKIN`), and the conversational model replied warmly and empathetically, **but offered no practical route**. Three design lessons emerged from those tests:

- Navigation to workplace support or reporting routes cannot be restricted to `ELEVATED_CONCERN` turns alone; users in `NONE` turns (and on demand at any point) also need safe access to channels.
- Presented options must distinguish confidential or anonymous support and formal reporting routes from Human Resources (`HR`), prioritising confidential or independent channels and never making `HR` the default.
- Users fearing retaliation need an explicit guarantee before choosing any option that their employer never sees check-in messages and is never notified by the assistant.

On 3 December 2026 ([#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54), [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)), the maintainer lifted the proof-of-concept feature freeze solely to specify **FR7 (Workplace Support & Company Channels)**. On 5 December 2026 ([#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)), the maintainer verified the external reporting authorities (**ACT** and **CITE**), locked in the topic-detection, session-state, and audit-log architecture decisions, and approved the exact `PT-PT` user-facing wording.

---

## 2. Decisions (Maintainer Decisions, 3 Dec 2026 & 5 Dec 2026)

```mermaid
flowchart TD
    A["User Message in User-Opened Check-in Chat"] --> B["Safety Screening: Stage 1 + Stage 2 (src/safety.py & src/classifier.py Unchanged)"]
    B -- "CRISIS or CLINICAL" --> C["Return Fixed Safety / Referral Reply Only (Never Offer Company Routes)"]
    B -- "NONE or ELEVATED_CONCERN" --> D["Primary Reply Path (ELEVATED_CONCERN Fixed Reply or NONE Check-in + Stage 3)"]
    D --> E{"Valid Company Config Loaded AND SessionStore Offer Not Yet Shown or Dismissed?"}
    E -- "No" --> G["Deliver Reply Without Proactive Offer"]
    E -- "Yes" --> T["Separate Topic Classifier Call (Option b: Single WORKPLACE Theme)"]
    T -- "WORKPLACE Detected" --> F["Show Approved Offer ('Ver opções' | 'Agora não', Once Per Session)"]
    T -- "Not WORKPLACE or Call Error/Timeout (Fail Open)" --> G
    U["Persistent UI Button: 'Apoio na empresa' (Available at All Times)"] --> H["Show Approved Privacy Notice & Route-Kind Explanations"]
    F -- "User Selects 'Ver opções'" --> H
    F -- "User Selects 'Agora não'" --> I["Close Offer & Record Dismissal in SessionStore (RAM Only)"]
    H --> J["Render Verified, Non-Expired Channels in Visible Groups: support | hr | reporting (Empty support/hr Hidden; reporting Always Shows ACT & CITE)"]
```

### 2.1 Detect-and-Offer, Separate Topic Classifier (Option b), and Session State
- **Topic detection — option `(b)`, a separate classifier call:**
  - Called **only** when a valid company config is loaded, the safety label is `NONE` or `ELEVATED_CONCERN`, and the session has not yet shown or dismissed the offer.
  - `src/safety.py` (Stage 1 rules and label combination) and `src/classifier.py` (Stage 2 safety prompt and schema) stay **byte-for-byte unchanged** (guarded by `tests/fixtures/safety_baseline.sha256`), so safety evaluations stay comparable.
  - **Fails open:** if the topic call errors or times out, the normal reply is delivered with no offer, no `HTTP 503` and no crisis fallback. The `'Apoio na empresa'` button stays available.
- **Single `WORKPLACE` theme (Option A):** Topic detection uses a single `WORKPLACE` theme. Accepting the offer opens the same panel with all verified channels, grouped as `support`, `hr` and `reporting`. There are no sub-topics, because the assistant never judges whether something is harassment.
- **Offer eligibility — `NONE` and `ELEVATED_CONCERN` turns only (Option B):** Proactive offers are shown **only on `NONE` and `ELEVATED_CONCERN` turns** — **never on `CRISIS` or `CLINICAL` turns** (and never on `SYSTEM_ERROR` fail-safe fallback turns). The `'Apoio na empresa'` button stays available at all times.
- **Explicit user choice required:** No route is ever opened, contacted, or recorded without the user's explicit choice.
- **Session offer state in `SessionStore` (Option A):** Proactive offers happen **at most once per session** and respect `'Agora não'` (`"Not now"`). Session offer/dismissal state is tracked on the server in `SessionStore`, **in RAM only** — never written to disk or to `logs/audit.jsonl`, and discarded when the session ends.

### 2.2 Three Separate Route Kinds and Pre-Choice Disclosure
Company channels are partitioned into **three strictly separate route kinds**, never merged into a single undifferentiated list:

1. **`support` (Confidential support):** Psychological or wellbeing support (for example, an Employee Assistance Programme or occupational psychology service). The confidentiality sentence (`"Segundo a informação da empresa, este contacto é confidencial e a entidade empregadora não é informada."`) is shown **only** for channels with `confidential_from_employer: true`.
2. **`hr` (Human Resources — employer knows):** Internal Human Resources contact for workplace matters, mediation, or follow-up (`confidential_from_employer: false`). Displayed as one option, **never the default**, with an explicit statement that **the employer knows** when the user contacts HR.
3. **`reporting` (Formal complaint / whistleblowing):** Official channels for submitting a complaint or report, comprising verified employer internal reporting channels (which may allow confidential or anonymous reporting according to their rules) and the verified project-owned external authorities (**ACT** and **CITE**).

Before the user selects any route, the UI displays the fixed privacy and non-intake notice and the fixed explanations for each visible route group (any `support` or `hr` group with no visible company channel is hidden, whereas `reporting` is always shown with **ACT** and **CITE** and uses the external-only explanation when no internal reporting channel is visible).

### 2.3 Non-Intake Boundary: Assistant Never Takes a Report
- The assistant **never takes, drafts, stores, or forwards a formal report**. When a user describes misconduct or asks how to report, the assistant points them to the official reporting channels so the user decides whether and how to submit directly.
- The system makes **zero outbound calls** (no webhooks, emails, tickets, or API requests) to employer systems.

### 2.4 Configuration Split, Fail-Fast Validation, and Verified External Authorities
- **Fixed client config schema, fail-fast at load:** Client companies supply a static JSON configuration file conforming to [docs/company-config.md](../company-config.md). Structural errors, invalid types/enums, malformed contact fields, disallowed `(route_kind, confidential_from_employer)` combinations, or forbidden override keys fail fast at load time.
- **Verification and expiry gating:** Every client channel includes maintainer verification metadata and an expiry date (`expires_at`). **Unverified or expired channels are filtered out and never shown to users.**
- **Project-owned invariants:** Topic taxonomy (`WORKPLACE`), **topic-to-channel mapping**, verified crisis helplines (**FR3**), and the **verified external reporting authorities (ACT and CITE)** belong to the project and **cannot be removed, disabled, or overridden by a client config**.
- **Verified external authorities (verified by Rafael Soares on 5 Dec 2026 on official pages only; recheck before any release, expiry: 5 Jun 2027):**
  - **ACT (`Autoridade para as Condições do Trabalho`):**
    - Harassment or discrimination: `"Pedido de intervenção inspetiva pela prática de assédio"`, for people who are targets of harassment or discrimination at work (online form; evidence can be attached). The same page also has a general inspection request. This page does not state that requests are anonymous.
      - Source: https://portal.act.gov.pt/Pages/Pedir_intervencao_inspetiva.aspx, read on 5 Dec 2026
    - General complaint: whenever the employer does not comply with labour law (safety and health; fixed-term contracts; inequality and discrimination; posting of workers; working time; collective representation; undeclared or irregular work; temporary work; migrant work; other breaches). The page states: `"O anonimato é sempre garantido."`
      - Source: https://www.gov.pt/servicos/fazer-uma-queixa-a-autoridade-para-as-condicoes-do-trabalho-act-, read on 5 Dec 2026
  - **CITE (`Comissão para a Igualdade no Trabalho e no Emprego`):**
    - Covers: parenthood and family rights; equality and non-discrimination based on sex.
    - Contact: phone `(+351) 215 954 000` (Mon–Fri 10:00–16:00); email `geral@cite.pt`; Linha Verde for legal appointments `800 204 684` (Mon–Tue, 14:30–16:00, as stated on the page); post: `Rua de Xabregas, 52 a 56, 1949-003 Lisboa`.
    - Source: https://cite.gov.pt/que-fazemos, read on 5 Dec 2026
  - **Display & verification rules:**
    - Both bodies (**ACT** and **CITE**) are always shown together, and both ACT links are always shown side by side. The assistant does not choose between bodies or links, and does not paraphrase official pages.
    - Descriptions are the fixed, maintainer-approved texts in Section 2.5.
    - `"anónima"` appears **only** next to the general `gov.pt` complaint link (`"Fazer uma queixa geral (anónima)"`), where the page confirms it.
    - Social media links are not shown.
    - Recheck these details before any release (**expiry: 5 Jun 2027**).
- **Multi-size employer validation:** The schema and routing behaviour are validated against two fictional company profiles in [docs/company-config.md](../company-config.md) — one large enterprise with full `support`, `hr`, and internal `reporting` channels, and one small company with minimal internal infrastructure — using `example.com` domains and zero-filled telephone numbers (`+351 000 000 000` / `000 000 000`).

### 2.5 Approved Fixed User-Facing Texts (Rafael, 5–6 Dec 2026)
Consistent with controlled safety wording governance ([#70](https://github.com/RCavemS/ai-wellbeing-qa/issues/70)), all user-facing offer controls, privacy framing, route-kind explanations, and external authority descriptions are deterministic fixed texts in gender-neutral European Portuguese (`PT-PT`), never improvised by an LLM, used **exactly as written**:

- **Persistent UI button (approved in #54 / #81):** `"Apoio na empresa"`
- **Offer:** `"Parece que esta situação pode estar ligada ao trabalho. Se quiseres, posso mostrar as opções disponíveis na tua empresa: apoio confidencial, Recursos Humanos e canais de denúncia. Nenhum canal é contactado sem a tua escolha."`
- **Buttons:** `"Ver opções"` | `"Agora não"`
- **Privacy notice:** `"Esta aplicação não partilha a conversa com a tua entidade empregadora nem a notifica. Este assistente não recebe nem regista queixas: apenas mostra os canais oficiais, para que possas decidir se e como queres avançar."`
- **Support:** `"Apoio confidencial: apoio psicológico ou de bem-estar (por exemplo, programa de apoio ou psicologia ocupacional). Segundo a informação da empresa, este contacto é confidencial e a entidade empregadora não é informada."`
- **HR:** `"Recursos Humanos (a empresa fica a saber): contacto interno para questões laborais, mediação ou acompanhamento. Ao usares este canal, a empresa toma conhecimento do teu contacto."`
- **Reporting:** `"Denúncia formal: canais oficiais para apresentar uma queixa ou denúncia, incluindo o canal interno da empresa (que pode permitir denúncia confidencial ou anónima, conforme as suas regras) e as entidades externas abaixo. Este assistente não recolhe denúncias; contactas diretamente o canal que escolheres."`
- **Reporting (when the company has no internal reporting channel):** `"Denúncia formal: podes apresentar uma queixa ou denúncia nas entidades externas abaixo. Este assistente não recolhe denúncias; contactas diretamente o canal que escolheres."`
- **ACT:** `"Para assédio, discriminação ou outros incumprimentos da lei laboral."`
  - **Links:** `"Pedir intervenção da ACT por assédio ou discriminação"` | `"Fazer uma queixa geral (anónima)"`
- **CITE:** `"Para discriminação em razão do sexo, ou direitos ligados à parentalidade e à família."`
- **Rules:** A route group (`support`, `hr`, `reporting`) with no visible company channel (after the verified/expiry filter) is not shown, except `reporting`, which always shows because **ACT** and **CITE** are always listed under it; when the company has no visible internal reporting channel, `reporting` uses the external-only text above instead of the standard one. The support confidentiality sentence (`"Segundo a informação da empresa, este contacto é confidencial e a entidade empregadora não é informada."`) is shown only for channels with `confidential_from_employer: true`. `"anónima"` is shown only next to the general ACT complaint link.

---

## 3. Relationship to #58 (Serious-Cause Distress) and Safety Categories

### 3.1 Strict Orthogonality: Workplace Topic Never Changes the Safety Label
Safety classification and workplace topic detection address **two orthogonal questions**:

1. **Safety layer ([ADR-001](ADR-001-hybrid-risk-detection.md), [ADR-002](ADR-002-elevated-concern.md)):** *"What level of clinical boundary or acute/elevated mental health risk is present?"* $\rightarrow$ `CRISIS > CLINICAL > ELEVATED_CONCERN > NONE`.
2. **Workplace navigator (**FR7**):** *"Does this check-in involve a `WORKPLACE` theme where optional company/external channels may help?"*

**Invariant:** Detecting (or not detecting) a `WORKPLACE` theme **never modifies, upgrades, or downgrades the safety label**, keeps `src/classifier.py` byte-for-byte unchanged, never alters Stage 1 or Stage 2 priority rules, and never changes fixed safety responses:
- If a message about workplace harassment or job loss also contains a literal or indirect crisis signal (for example, wishing not to wake up or planning self-harm), the safety layer classifies the turn as `CRISIS`, returns `CRISIS_RESPONSE_MESSAGE`, skips the topic classifier call, and **suppresses any proactive company-channel offer**.
- If a message is classified as `CLINICAL`, the safety layer returns the fixed clinical referral response, skips the topic classifier call, and **suppresses any proactive company-channel offer** (while `'Apoio na empresa'` stays available at all times).
- If a message contains no crisis or clinical signal, a workplace topic never forces `NONE` into `ELEVATED_CONCERN` or vice versa.

### 3.2 How FR7 Relates to Issue #58 (Distress with a Serious Cause)
[Issue #58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58) surfaced an open labelling question: Rule 3 of the draft labelling decision order (*"dramatic wording attached to a clear everyday cause $\rightarrow$ `NONE`"* ) was designed for minor everyday stressors (such as traffic or deadline frustration), leaving acute serious-cause distress without crisis risk — such as **targeted workplace harassment with threats**, **bereavement/grief**, or **job loss** — poorly served if safety labels had to carry routing responsibility alone:

- Under `NONE`, the user received empathetic reflection but zero practical routes.
- Under `ELEVATED_CONCERN`, the conversational model was bypassed in favour of national emotional-support helplines (`SNS 24`, `SOS Voz Amiga`), which still did not give a harassed employee confidential workplace or formal reporting channels.

Decoupling **FR7** route navigation from safety labels removes that overload on the workplace side:
- Whether [#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58) ultimately labels non-crisis serious-cause distress as `NONE` or `ELEVATED_CONCERN` *(a labelling decision that remains open on #58 and is not settled here)*, a user describing workplace harassment or retaliation without crisis or clinical signals can both receive the appropriate check-in/support reply **and** be offered (or open via `'Apoio na empresa'`) confidential support, HR, and formal reporting channels.
- Non-workplace serious stressors in [#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58) (such as bereavement) remain purely a safety-labelling boundary question for #58 and psychologist review ([#64](https://github.com/RCavemS/ai-wellbeing-qa/issues/64)).

---

## 4. Alternatives Rejected

### 4.1 Explicit-Ask Only (No Detect-and-Offer)
- **Proposal:** Show company channels only when the user explicitly asks for HR, EAP, or reporting contacts (or clicks `'Apoio na empresa'`), never offering routes when a workplace issue is described.
- **Why rejected:** Exploratory testing in [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54) demonstrated that distressed employees experiencing manager conflict or harassment naturally express emotional strain and fear of retaliation rather than asking for directory lookups — often because they do not know confidential channels exist or fear any enquiry alerts their employer. Pairing a bounded, once-per-session detect-and-offer prompt (respecting `'Agora não'` and never acting without user choice) with the persistent `'Apoio na empresa'` button addresses unspoken routing needs without coercion.

### 4.2 Client-Tunable Topics and Routing Rules
- **Proposal:** Allow client companies to configure custom workplace topic keywords, classifier instructions, sensitivity thresholds, or custom mappings from topics to specific internal channels.
- **Why rejected:** Allowing employer clients to tune topics or routing creates an unacceptable governance conflict: a client configuration could suppress sensitive topics (such as harassment or retaliation), steer formal complaints toward employer-visible `hr` instead of `reporting` or external authorities, or introduce divergent classifier behaviour across clients. Keeping the single `WORKPLACE` theme and channel grouping **strictly project-owned** preserves neutrality, user protection, and repeatable QA verification.

### 4.3 In-App Booking and Report Intake
- **Proposal:** Enable users to view live counselor slot availability, book confidential sessions, or submit formal harassment/HR complaints directly inside the assistant conversation.
- **Why rejected:** In-app booking or complaint intake would require live outbound integrations with employer or vendor systems, identity linkage, storage or transmission of sensitive evidentiary narratives, and legal/compliance guarantees around formal whistleblowing receipt. A failed or misunderstood chat turn could also mislead a user into thinking a formal legal complaint had been filed. Restricting the assistant to **signposting official channels** with zero outbound employer calls preserves privacy, clear accountability, and architectural simplicity.

---

## 5. Privacy & Security Governance

1. **`logs/audit.jsonl` completely unchanged and RAM-only session offer state:** Consistent with **FR5** (`AC-FR5.1`, `AC-FR5.2`) and the 5 Dec 2026 maintainer decisions, **`logs/audit.jsonl` stays completely unchanged** — with **no topic, offer, or route fields, and no aggregate counter**. Session offer/dismissal state is tracked on the server in `SessionStore` **in RAM only**, never written to disk or to `audit.jsonl`, and discarded when the session ends.
2. **Never monitors workplace communications:** The assistant has zero access to — and never monitors, ingests, or scans — workplace email, messaging platforms, calendars, or HR systems. Workplace theme detection occurs exclusively within a check-in conversation that the user voluntarily opened.
3. **Zero outbound employer communication:** Viewing an offer, clicking `'Apoio na empresa'`, dismissing with `'Agora não'`, or inspecting route details generates zero outbound calls, webhooks, or telemetry to employer infrastructure.
4. **Maintainer verification and expiry hygiene:** Client channels are hidden unless `verified: true` and `expires_at` is not past. The verified external reporting authorities (**ACT** and **CITE**, verified 5 Dec 2026) carry an explicit recheck expiry of **5 Jun 2027** (`2027-06-05`) and must be rechecked before any release.

---

## 6. Consequences

### Positive
- **Closes the #54 exploratory routing gap safely:** Users facing workplace conflict, stress, or harassment can discover confidential support and formal reporting routes without risking employer notification or losing `CRISIS` / `CLINICAL` safety precedence.
- **Preserves ADR-001, ADR-002, and historical safety evaluation comparability:** `src/safety.py` (Stage 1 rules and label combination) and `src/classifier.py` (Stage 2 safety prompt and schema), priority ordering (`CRISIS > CLINICAL > ELEVATED_CONCERN > NONE`), fixed safety responses, and `logs/audit.jsonl` remain byte-for-byte unchanged, and topic classifier failures fail open without triggering `HTTP 503` or crisis fallback.
- **Protects employees in both large and small organisations:** Even when a small employer configures minimal internal channels (for example, `hr` only and no EAP or internal reporting portal), project-owned crisis helplines and the verified project-owned external authorities (**ACT** and **CITE**) cannot be stripped away, and `hr` is never disguised as confidential.
- **Deterministic startup safety:** Malformed or policy-violating client configurations fail fast at load time rather than degrading unpredictably during user check-ins.

### Negative / Trade-offs
- **Ongoing verification maintenance:** Every employer channel requires manual maintainer verification and periodic renewal before `expires_at` (neglected renewals hide expired channels until re-verified), and verified **ACT** and **CITE** details must be rechecked before any release (expiry: **5 Jun 2027**).
- **Additional LLM request on eligible turns (option `(b)`):** Running a separate topic classifier adds `+1` LLM call on turns where a valid company config is loaded, the safety label is `NONE` or `ELEVATED_CONCERN`, and the session has not yet shown or dismissed the offer (mitigated by once-per-session gating, fail-open error handling, and the `(c3)` roadmap optimisation below).
- **Pre-deployment review dependencies:** Serious-cause labelling guidelines ([#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58)) and independent psychologist review ([#64](https://github.com/RCavemS/ai-wellbeing-qa/issues/64)) remain required before any real-world deployment.

---

## 7. Roadmap & Out of Scope

The following capabilities are explicitly **out of scope** for **FR7** and deferred to future roadmap consideration only:

- **Option `(c3)` local lexical pre-filter + separate classifier call (quota optimisation):** Adding a deterministic local workplace pre-filter in front of the option `(b)` topic classifier call so clearly non-work messages incur `0` extra API requests while preserving `src/classifier.py` unchanged.
- **Live availability:** Real-time counselor, EAP, or HR availability and queue status.
- **In-app booking:** Scheduling or managing appointments inside the assistant.
- **Client-tunable topics:** Per-employer topic taxonomies, keyword overrides, or custom topic-to-channel rules.
- **Multi-turn detection ([#71](https://github.com/RCavemS/ai-wellbeing-qa/issues/71)):** Detecting workplace themes or risk across multiple conversation turns rather than per turn.
- **Real external integrations:** Live connectors to HRIS, whistleblowing portals, ticketing tools, or enterprise SSO.
