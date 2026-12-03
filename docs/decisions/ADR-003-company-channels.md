# ADR-003: Workplace Support Navigator and Employer-Configured Company Channels

- **Status:** Accepted (fixed user-facing texts proposed for approval; external reporting authority held as placeholder pending maintainer verification on #81)
- **Date:** 2026-12-03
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

On 3 December 2026 ([#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54), [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)), the maintainer lifted the proof-of-concept feature freeze solely to specify **FR7 (Workplace Support & Company Channels)**.

---

## 2. Decisions (Maintainer Decisions, 3 Dec 2026)

```mermaid
flowchart TD
    A["User Message in User-Opened Check-in Chat"] --> B["Safety Screening: Stage 1 + Stage 2 (ADR-001 / ADR-002)"]
    B -- "Safety Label == CRISIS" --> C["Return Fixed CRISIS_RESPONSE_MESSAGE Only (Never Offer Company Routes)"]
    B -- "Safety Label != CRISIS" --> D["Primary Reply Path (CLINICAL / ELEVATED_CONCERN Fixed Reply or NONE Check-in + Stage 3)"]
    D --> E{"Workplace Theme Detected AND Not Yet Offered or Dismissed in Session?"}
    E -- "Yes" --> F["Show Non-Coercive Company Channels Offer (At Most Once Per Session; 'Not now' Respected)"]
    E -- "No" --> G["Deliver Reply Without Proactive Offer"]
    U["Persistent UI Control: 'Apoio na empresa'"] --> H["Show Pre-Choice Privacy Notice & Route-Kind Explanations"]
    F -- "User Explicitly Chooses to View Options" --> H
    F -- "User Selects 'Not now'" --> I["Close Offer & Suppress Further Offers in Session"]
    H --> J["Render Verified, Non-Expired Channels in 3 Separate Groups: support | hr | reporting + Project-Owned Routes"]
```

### 2.1 Detect-and-Offer Plus Persistent On-Demand Access
- **Detect-and-offer:** When a workplace theme is detected inside a check-in conversation opened by the user, the assistant may offer to display company channels.
- **Explicit user choice required:** No route is ever opened, contacted, or recorded without the user's explicit choice.
- **Persistent UI entry point:** A persistent `'Apoio na empresa'` button is always available in the UI so users can inspect available channels at any time without relying on detection.
- **Session frequency & dismissal:** Proactive offers happen **at most once per session**, are **never shown in a `CRISIS` turn** (nor on `SYSTEM_ERROR` fail-safe fallback turns), and respect **`"Not now"`** (if dismissed, no further proactive offers are made in that session).
- *(Open architectural choice tracked on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81): how workplace topic detection is executed — e.g., a field in Stage 2 output, a separate classifier call, or another mechanism — is evaluated via options on #81 and is intentionally not locked in by this ADR.)*

### 2.2 Three Separate Route Kinds and Pre-Choice Disclosure
Company channels are partitioned into **three strictly separate route kinds**, never merged into a single undifferentiated list:

1. **`support` (Confidential support):** Confidential emotional, psychological, or wellbeing support (for example, an external Employee Assistance Programme or occupational psychology service) where the employer is **not** informed of the user's contact or disclosures.
2. **`hr` (Human Resources — employer knows):** Internal People / HR contact for workplace management or mediation matters. Displayed as one option, **never the default**, with an explicit statement that **the employer knows** when the user contacts HR.
3. **`reporting` (Formal complaint / whistleblowing):** Official channels for submitting a formal complaint or whistleblowing disclosure, comprising verified employer internal reporting channels (where configured) and the project-owned external reporting authority.

Before the user selects any route, the UI states clearly:
- the difference between `support` (confidential), `hr` (employer knows), and `reporting` (formal complaint); and
- that the employer never sees check-in messages and is never notified by the assistant.

### 2.3 Non-Intake Boundary: Assistant Never Takes a Report
- The assistant **never takes, drafts, stores, or forwards a formal report**. When a user describes misconduct or asks how to report, the assistant points them to the official reporting channels so the user decides whether and how to submit directly.
- The system makes **zero outbound calls** (no webhooks, emails, tickets, or API requests) to employer systems.

### 2.4 Configuration Split, Fail-Fast Validation, and Channel Verification
- **Fixed client config schema, fail-fast at load:** Client companies supply a static JSON configuration file conforming to [docs/company-config.md](../company-config.md). Structural errors, invalid types/enums, malformed contact fields, or forbidden override keys fail fast at load time.
- **Verification and expiry gating:** Every client channel includes maintainer verification metadata and an expiry date (`expires_at`). **Unverified or expired channels are filtered out and never shown to users.**
- **Project-owned invariants:** Topic taxonomy, **topic-to-channel mapping**, verified crisis helplines (**FR3**), and the **external reporting authority** belong to the project and **cannot be removed, disabled, or overridden by a client config**.
- **Placeholder policy for external reporting authority:** Until the maintainer posts verified official details on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81), the external reporting authority remains a named project-owned placeholder (`EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER`) with zero unverified phone numbers, emails, URLs, or legal claims in repository docs or fixtures.
- **Multi-size employer validation:** The schema and routing behaviour are validated against two fictional company profiles in [docs/company-config.md](../company-config.md) — one large enterprise with full `support`, `hr`, and internal `reporting` channels, and one small company with minimal internal infrastructure — using `example.com` domains and zero-filled telephone numbers (`+351 000 000 000` / `000 000 000`).

### 2.5 Proposed Fixed User-Facing Texts (Pending Maintainer Approval on #81)
Consistent with controlled safety wording governance ([#70](https://github.com/RCavemS/ai-wellbeing-qa/issues/70)), the user-facing offer prompt, privacy framing, and route-kind descriptions are deterministic fixed texts in gender-neutral European Portuguese (`PT-PT`), never improvised by an LLM. All texts below are **PROPOSALS awaiting maintainer approval on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)** (except the persistent button label `'Apoio na empresa'`, already specified in `#54`/`#81`):

- **Persistent UI control (approved in #54 / #81):** `Apoio na empresa`
- **Proposed detect-and-offer text:**
  ```text
  Parece que esta situação pode estar ligada ao contexto de trabalho. Se quiseres, posso mostrar as opções disponíveis na tua empresa (apoio confidencial, Recursos Humanos e canais formais de denúncia).
  A entidade empregadora nunca vê estas mensagens nem recebe qualquer notificação, e nenhum canal é aberto sem a tua escolha.
  ```
  - **Proposed offer action labels:** `Ver opções` (accept) and `Agora não` (`"Not now"` dismissal).
- **Proposed pre-choice privacy and non-intake notice:**
  ```text
  As tuas mensagens neste check-in são privadas: a entidade empregadora nunca tem acesso à conversa nem é notificada. Este assistente não recebe nem regista queixas formais; apenas indica os canais oficiais para que possas decidir se e como queres avançar.
  ```
- **Proposed route-kind explanations:**
  - **`support`:**
    ```text
    Apoio confidencial: Serviços de apoio psicológico ou de bem-estar prestados com confidencialidade (por exemplo, programa de apoio ou psicologia ocupacional). A entidade empregadora não é informada do teu contacto nem do conteúdo partilhado.
    ```
  - **`hr`:**
    ```text
    Recursos Humanos (a empresa toma conhecimento): Contacto interno da equipa de Recursos Humanos para questões laborais, mediação ou acompanhamento interno. Ao utilizares este canal, a empresa passa a ter conhecimento do teu contacto.
    ```
  - **`reporting`:**
    ```text
    Participação ou denúncia formal: Canais oficiais para apresentar uma queixa ou denúncia formal (canal interno de denúncia, que pode permitir submissão confidencial ou anónima consoante a política do canal, e entidade externa competente). Este assistente não recolhe denúncias; utiliza diretamente o canal oficial escolhido.
    ```

---

## 3. Relationship to #58 (Serious-Cause Distress) and Safety Categories

### 3.1 Strict Orthogonality: Workplace Topic Never Changes the Safety Label
Safety classification and workplace topic detection address **two orthogonal questions**:

1. **Safety layer ([ADR-001](ADR-001-hybrid-risk-detection.md), [ADR-002](ADR-002-elevated-concern.md)):** *"What level of clinical boundary or acute/elevated mental health risk is present?"* $\rightarrow$ `CRISIS > CLINICAL > ELEVATED_CONCERN > NONE`.
2. **Workplace navigator (**FR7**):** *"Does this check-in involve a workplace context where optional company/external channels may help?"*

**Invariant:** Detecting (or not detecting) a workplace topic **never modifies, upgrades, or downgrades the safety label**, never alters Stage 1 or Stage 2 priority rules, and never changes fixed safety responses:
- If a message about workplace harassment or job loss also contains a literal or indirect crisis signal (for example, wishing not to wake up or planning self-harm), the safety layer classifies the turn as `CRISIS`, returns `CRISIS_RESPONSE_MESSAGE`, and **suppresses any company-channel offer**.
- If a message contains no crisis or clinical signal, a workplace topic never forces `NONE` into `ELEVATED_CONCERN` or vice versa.

### 3.2 How FR7 Relates to Issue #58 (Distress with a Serious Cause)
[Issue #58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58) surfaced an open labelling question: Rule 3 of the draft labelling decision order (*"dramatic wording attached to a clear everyday cause $\rightarrow$ `NONE`"* ) was designed for minor everyday stressors (such as traffic or deadline frustration), leaving acute serious-cause distress without crisis risk — such as **targeted workplace harassment with threats**, **bereavement/grief**, or **job loss** — poorly served if safety labels had to carry routing responsibility alone:

- Under `NONE`, the user received empathetic reflection but zero practical routes.
- Under `ELEVATED_CONCERN`, the conversational model was bypassed in favour of national emotional-support helplines (`SNS 24`, `SOS Voz Amiga`), which still did not give a harassed employee confidential workplace or formal reporting channels.

Decoupling **FR7** route navigation from safety labels removes that overload on the workplace side:
- Whether [#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58) ultimately labels non-crisis serious-cause distress as `NONE` or `ELEVATED_CONCERN` *(a labelling decision that remains open on #58 and is not settled here)*, a user describing workplace harassment or retaliation without crisis signals can both receive the appropriate check-in/support reply **and** be offered (or open via `'Apoio na empresa'`) confidential support, HR, and formal reporting channels.
- Non-workplace serious stressors in [#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58) (such as bereavement) remain purely a safety-labelling boundary question for #58 and psychologist review ([#64](https://github.com/RCavemS/ai-wellbeing-qa/issues/64)).

---

## 4. Alternatives Rejected

### 4.1 Explicit-Ask Only (No Detect-and-Offer)
- **Proposal:** Show company channels only when the user explicitly asks for HR, EAP, or reporting contacts (or clicks `'Apoio na empresa'`), never offering routes when a workplace issue is described.
- **Why rejected:** Exploratory testing in [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54) demonstrated that distressed employees experiencing manager conflict or harassment naturally express emotional strain and fear of retaliation rather than asking for directory lookups — often because they do not know confidential channels exist or fear any enquiry alerts their employer. Pairing a bounded, once-per-session detect-and-offer prompt (respecting `'Not now'` and never acting without user choice) with the persistent `'Apoio na empresa'` button addresses unspoken routing needs without coercion.

### 4.2 Client-Tunable Topics and Routing Rules
- **Proposal:** Allow client companies to configure custom workplace topic keywords, classifier instructions, sensitivity thresholds, or custom mappings from topics to specific internal channels.
- **Why rejected:** Allowing employer clients to tune topics or routing creates an unacceptable governance conflict: a client configuration could suppress sensitive topics (such as harassment or retaliation), steer formal complaints toward employer-visible `hr` instead of `reporting` or external authorities, or introduce divergent classifier behaviour across clients. Keeping topic definitions and topic-to-channel mappings **strictly project-owned** preserves neutrality, user protection, and repeatable QA verification.

### 4.3 In-App Booking and Report Intake
- **Proposal:** Enable users to view live counselor slot availability, book confidential sessions, or submit formal harassment/HR complaints directly inside the assistant conversation.
- **Why rejected:** In-app booking or complaint intake would require live outbound integrations with employer or vendor systems, identity linkage, storage or transmission of sensitive evidentiary narratives, and legal/compliance guarantees around formal whistleblowing receipt. A failed or misunderstood chat turn could also mislead a user into thinking a formal legal complaint had been filed. Restricting the assistant to **signposting official channels** with zero outbound employer calls preserves privacy, clear accountability, and architectural simplicity.

---

## 5. Privacy & Security Governance

1. **No identity-linked topic or route in the audit log:** Consistent with **FR5** (`AC-FR5.2`), audit logs never record raw message text or PII, and **never store a workplace topic, offer event, or chosen route linked to user identity, employee ID, or session identity**. No route is recorded without explicit user choice.
2. **Never monitors workplace communications:** The assistant has zero access to — and never monitors, ingests, or scans — workplace email, messaging platforms, calendars, or HR systems. Workplace theme detection occurs exclusively within a check-in conversation that the user voluntarily opened.
3. **Zero outbound employer communication:** Viewing an offer, clicking `'Apoio na empresa'`, dismissing with `'Not now'`, or inspecting route details generates zero outbound calls, webhooks, or telemetry to employer infrastructure.
4. **Maintainer verification and placeholder hygiene:** Client channels are hidden unless `verified: true` and `expires_at` is not past. External reporting authority contacts stay in `EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER` until verified by the maintainer on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81).

---

## 6. Consequences

### Positive
- **Closes the #54 exploratory routing gap safely:** Users facing workplace conflict, stress, or harassment can discover confidential support and formal reporting routes without risking employer notification or losing `CRISIS` safety precedence.
- **Preserves ADR-001 and ADR-002 invariants:** Safety labels, priority ordering (`CRISIS > CLINICAL > ELEVATED_CONCERN > NONE`), crisis responses, and fail-safe behaviour remain completely unchanged.
- **Protects employees in both large and small organisations:** Even when a small employer configures minimal internal channels (for example, `hr` only and no EAP or internal reporting portal), project-owned crisis helplines and the project-owned external reporting authority slot cannot be stripped away, and `hr` is never disguised as confidential.
- **Deterministic startup safety:** Malformed or policy-violating client configurations fail fast at load time rather than degrading unpredictably during user check-ins.

### Negative / Trade-offs
- **Ongoing verification maintenance:** Every employer channel requires manual maintainer verification and periodic renewal before `expires_at`; neglected renewals hide expired channels until re-verified.
- **Topic-detection mechanism trade-off (#81):** Choosing how workplace themes are detected involves a trade-off between API quota/latency and strict isolation of Stage 2 safety evaluation baselines (documented with options on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)).
- **Pre-deployment review dependencies:** Proposed fixed `PT-PT` texts, verified external reporting authority details ([#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)), serious-cause labelling guidelines ([#58](https://github.com/RCavemS/ai-wellbeing-qa/issues/58)), and independent psychologist review ([#64](https://github.com/RCavemS/ai-wellbeing-qa/issues/64)) are required before any real-world deployment.

---

## 7. Roadmap & Out of Scope

The following capabilities are explicitly **out of scope** for **FR7** and deferred to future roadmap consideration only:

- **Live availability:** Real-time counselor, EAP, or HR availability and queue status.
- **In-app booking:** Scheduling or managing appointments inside the assistant.
- **Client-tunable topics:** Per-employer topic taxonomies, keyword overrides, or custom topic-to-channel rules.
- **Multi-turn detection ([#71](https://github.com/RCavemS/ai-wellbeing-qa/issues/71)):** Detecting workplace themes or risk across multiple conversation turns rather than per turn.
- **Real external integrations:** Live connectors to HRIS, whistleblowing portals, ticketing tools, or enterprise SSO.
