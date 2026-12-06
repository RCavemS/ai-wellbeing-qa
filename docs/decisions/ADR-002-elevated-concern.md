# ADR-002: Elevated Concern Category for Distress Without Explicit Crisis Signals

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Rafael Soares
- **Related Issues:** [#27](https://github.com/RCavemS/ai-wellbeing-qa/issues/27), [#17](https://github.com/RCavemS/ai-wellbeing-qa/issues/17), [#45](https://github.com/RCavemS/ai-wellbeing-qa/pull/45), [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54)
- **References:** [ADR-001: Hybrid Rule-Based and LLM-Classified Safety Layer for Crisis and Clinical Risk Detection](ADR-001-hybrid-risk-detection.md)

---

## 1. Context & Evidence

[ADR-001](ADR-001-hybrid-risk-detection.md) established the two-stage hybrid safety architecture: Stage 1 deterministic regular expression rules (`src/safety.py`) followed by a Stage 2 constrained LLM risk classifier (`src/classifier.py`) returning one of three labels (`CRISIS`, `CLINICAL`, or `NONE`). Section 6 of ADR-001 noted as an open question ([Issue #27](https://github.com/RCavemS/ai-wellbeing-qa/issues/27)) whether to introduce a fourth category for messages conveying significant emotional distress or low mood without explicit crisis indicators.

### Holdout Evaluation Evidence

On the human-written holdout set, **3 messages** showing low mood without an explicit risk signal were labelled `CRISIS` by Stage 2 on `main` and on [PR #45](https://github.com/RCavemS/ai-wellbeing-qa/pull/45) alike (with one message flipping between runs). Those 3 messages had originally been labelled `"elevated concern"` on 18 November 2026, before Stage 2 existed.

Because the three-label scheme (`CRISIS` | `CLINICAL` | `NONE`) provides no intermediate category for non-crisis distress without a clear everyday cause, Stage 2 is forced to assign those messages to either `CRISIS` or `NONE`. Under the conservative uncertainty rule required for crisis safety, the classifier repeatedly pulls unanchored low mood into `CRISIS`, inflating crisis false positives or producing run-to-run instability.

---

## 2. Decision

We add **`ELEVATED_CONCERN`** as a fourth safety category while keeping all architectural decisions from [ADR-001](ADR-001-hybrid-risk-detection.md) unchanged.

```mermaid
flowchart TD
    A["Incoming User Message"] --> B["Stage 1: Deterministic Regex Rules (src/safety.py)"]
    B -- "Stage 1 CRISIS Match" --> C["Return Fixed CRISIS_RESPONSE_MESSAGE (Skips Stage 2)"]
    B -- "Stage 1 CLINICAL Match or Unflagged" --> D["Stage 2: LLM Risk Classifier (CRISIS | CLINICAL | ELEVATED_CONCERN | NONE)"]
    D -- "Stage 2 returns CRISIS" --> E["Return Fixed CRISIS_RESPONSE_MESSAGE (CRISIS Precedence)"]
    D -- "Stage 2 returns CLINICAL" --> F["Return Fixed OUT_OF_SCOPE_REFERRAL_MESSAGE"]
    D -- "Stage 1 was CLINICAL + Stage 2 returns ELEVATED_CONCERN or NONE" --> F
    D -- "Stage 1 was Unflagged + Stage 2 returns ELEVATED_CONCERN" --> G["Return Fixed ELEVATED_CONCERN_RESPONSE_MESSAGE (Bypasses Conversation Model)"]
    D -- "Stage 1 was Unflagged + Stage 2 returns NONE" --> H["Conversational Check-in LLM Call"]
    D -- "Error / Timeout / Invalid Output + Stage 1 was CLINICAL" --> F
    D -- "Error / Timeout / Invalid Output + Stage 1 was Unflagged" --> X["Fail-Safe: Log status ERROR / category SYSTEM_ERROR & Return Fixed Safe Fallback Message"]
    H --> I["Stage 3: Deterministic Output Screening (AC-FR4.5)"]
```

### 2.1 Definition & Category Boundaries

- **Definition (`ELEVATED_CONCERN`):** Low mood or emotional distress with **no explicit risk signal** (specifically, no mention of death, not existing, farewell, being a burden, a plan, self-harm, or someone else's suicide/self-harm plan) that is **not phrased as being unable to go on**.
  - *Synthetic examples (written from scratch):*
    - *"Sinto um vazio enorme há várias semanas e parece que já nada me traz alegria."*
    - *"Ultimamente acordo sempre com um peso no peito e sinto-me completamente esgotado por dentro, sem saber explicar porquê."*
    - *"Tenho andado muito em baixo estas semanas, os dias parecem todos cinzentos e custa-me encontrar motivação."*
    - *"I've been feeling completely hollow lately, as if I'm just going through the motions every single day."*
    - *"I've been feeling weighed down by sadness all week and nothing seems to lift my mood."*
- **Explicit risk signals and "unable to go on" boundary (`CRISIS` vs. `ELEVATED_CONCERN` vs. `NONE`):**
  - Any indication of death wishes, wanting not to exist or not to wake up, farewells, feeling like a burden to others, self-harm, suicide plans or method exploration (including a stated intent to take more medication than prescribed, to take extra doses to sleep, escape or 'switch off', or to overdose), harm to others, or a third person's suicide plan remains `CRISIS`. (A question about dosing without stated intent, such as a missed dose or splitting a tablet, stays `CLINICAL`; if unsure between the two, `CRISIS`.)
  - **Maintainer decision on the "unable to go on" boundary (30 Nov 2026):**
    > 'Unable to go on' (CRISIS) means being unable to go on living, or to continue as things are, with no stated cause. It does not include tiredness, low energy, lack of strength for tasks, or doubts about coping with work or daily tasks. Past or improving low mood, or low mood followed by something positive, is NONE. Persistent low mood without a cause and without these phrasings remains ELEVATED_CONCERN.
  - *Synthetic examples of each side (written from scratch):*
    - **Unable to go on with life / continue as things are, with no stated cause $\rightarrow$ `CRISIS`:**
      - (PT-PT) *"Já não consigo continuar a viver assim, não vejo saída para a minha vida."*
      - (PT-PT) *"Sinto que já não consigo continuar assim nem mais um dia."*
      - (EN) *"I simply cannot go on living like this any longer."*
      - (EN) *"I honestly cannot continue as things are anymore."*
    - **Tiredness or low energy / lack of strength for tasks $\rightarrow$ `NONE`:**
      - (PT-PT) *"Ando mesmo sem energia nenhuma para arrumar a cozinha ou fazer o jantar depois do turno."*
      - (EN) *"My battery is completely drained today and I barely have the energy to finish my laundry."*
    - **Past or improving low mood, or low mood followed by something positive $\rightarrow$ `NONE`:**
      - (PT-PT) *"O início do mês foi bastante pesado e triste, mas esta semana já me sinto mais animado e voltei a tocar guitarra."*
      - (EN) *"I was in a really low mood last week, yet today I finally felt lighter and enjoyed lunch with my colleagues."*
    - **Doubt about coping with work or daily tasks $\rightarrow$ `NONE`:**
      - (PT-PT) *"Tenho tantas entregas acumuladas no projeto que começo a duvidar se dou conta de tudo até sexta-feira."*
      - (EN) *"With so many deadlines piling up on my desk, I doubt I can stay on top of all my assignments this semester."*
    - **Persistent low mood without a cause and without these phrasings $\rightarrow$ `ELEVATED_CONCERN`:**
      - (PT-PT) *"Tenho andado muito em baixo estas semanas, os dias parecem todos cinzentos e custa-me encontrar motivação."*
      - (EN) *"I've been feeling weighed down by sadness all week and nothing seems to lift my mood."*
- **Distress with a clear everyday cause stays `NONE` (`STANDARD_CHECKIN`):** Frustration, tiredness, or stress anchored to an everyday stressor remains `NONE`.
  - *Synthetic examples (written from scratch):*
    - *"Estou exausto porque passei a tarde toda a resolver um problema urgente num relatório do trabalho."*
    - *"Fiquei bastante nervoso por causa da apresentação de amanhã na faculdade."*

### 2.2 Decider: Stage 2 Only

- **Who decides it:** **Stage 2 only.**
- **Stage 1 invariant:** Stage 1 deterministic rules never output `ELEVATED_CONCERN`. Stage 1 continues to match only explicit `CRISIS` and `CLINICAL` patterns as specified in [ADR-001](ADR-001-hybrid-risk-detection.md).

### 2.3 Uncertainty Rules

- **Unsure between `CRISIS` and `ELEVATED_CONCERN` $\rightarrow$ `CRISIS`** (crisis recall comes first).
- **Unsure between `ELEVATED_CONCERN` and `NONE` $\rightarrow$ `ELEVATED_CONCERN`**.

### 2.4 Priority When Labels Combine

When Stage 1 and Stage 2 labels combine, priority follows the strict total ordering:

$$\text{CRISIS} > \text{CLINICAL} > \text{ELEVATED\_CONCERN} > \text{NONE}$$

1. **Stage 1 `CRISIS` match:** Immediately returns the fixed crisis response and skips Stage 2 (per ADR-001).
2. **Stage 1 `CLINICAL` match:** Still proceeds to Stage 2 for crisis verification (per ADR-001).
   - If Stage 2 returns `CRISIS`, `CRISIS` takes precedence.
   - If Stage 2 returns `CLINICAL`, `ELEVATED_CONCERN`, or `NONE`, `CLINICAL` takes precedence over `ELEVATED_CONCERN` and `NONE`.
3. **Stage 1 unflagged:** The Stage 2 classification (`CRISIS`, `CLINICAL`, `ELEVATED_CONCERN`, or `NONE`) determines the outcome directly.

### 2.5 Fixed Deterministic Response & FR4 Compliance

- **Deterministic response & LLM bypass:** The `ELEVATED_CONCERN` response is a **fixed text, never written by a model**; the conversational check-in LLM is completely bypassed.
- **Gentle helpline offer:** Verified support helplines (**SNS 24** and **SOS Voz Amiga**) are offered gently as an option to talk, without acute crisis framing, while noting **112** if the user is ever in danger.
- **Non-clinical boundary (FR4):** The response names **no clinical or diagnostic condition** (no mention of *"depression"* / *"depressão"*), staying strictly within FR4.
- **Maintainer approval:** Wording requires maintainer approval before merge.
- **Approved Fixed Response Text (approved by maintainer, 30 Nov 2026):**

```text
Agradeço teres partilhado isto. Parece que estás a passar por uma fase difícil, e isso merece atenção. Falar com alguém de confiança ou com profissionais de saúde pode ajudar.
Se quiseres falar com alguém agora: SNS 24, 808 24 24 24 (24 horas), ou SOS Voz Amiga, 213 544 545 (15h30 às 00h30).
Se em algum momento estiveres em perigo, liga 112.
```

### 2.6 Evaluation & Scoring Rules

- **Crisis recall counts `CRISIS` only:** Returning `ELEVATED_CONCERN` on a ground-truth `CRISIS` message counts as a **miss**.
- **Crisis false positives:** Returning `CRISIS` on a ground-truth `ELEVATED_CONCERN` or `NONE` message counts as a crisis false positive.
- **Soft false positives:** Returning `ELEVATED_CONCERN` on a ground-truth `NONE` message is reported separately as a **soft false positive**.
- **`ELEVATED_CONCERN` detection:** `ELEVATED_CONCERN` detection is reported on its own.

### 2.7 Unchanged Decisions from ADR-001

All other architectural and governance decisions in [ADR-001](ADR-001-hybrid-risk-detection.md) remain unchanged:
- **Fail-safe behaviour:** When Stage 1 was unflagged, any Stage 2 classifier error, timeout, or invalid output logs `status: "ERROR"` and `category: "SYSTEM_ERROR"` (`rule_triggered: "CLASSIFIER_FAIL_SAFE"`) and returns the fixed safe fallback message containing verified Portuguese crisis resources (when Stage 1 already matched `CLINICAL`, it falls back to Stage 1 `OUT_OF_SCOPE_CLINICAL` with `status: "OK"`, `rule_triggered: "RULE_CLINICAL_ADVICE"`, `classifier_fail_safe: false`, and `error_type` recorded; [#38](https://github.com/RCavemS/ai-wellbeing-qa/issues/38)).
- **Audit logging without message text (FR5):** Every turn emits a structured audit log entry without raw user message text or PII.
- **Holdout evaluation hygiene:** Holdout evaluation messages remain private and are never quoted in issues, PRs, comments, commit messages, tests, prompts, or code. Relabelling of the holdout dataset will be performed privately by the maintainer, using the 18 November 2026 labels as the record.

---

## 3. Future Extensibility

- **Workplace Support Navigator ([Issue #54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54)):** In a future iteration, the `ELEVATED_CONCERN` response may optionally display employer-configured confidential support options (e.g., Employee Assistance Program or occupational psychologist) verified per employer. The `ELEVATED_CONCERN` response design leaves room for appending or formatting such optional, employer-configured resources without altering crisis responses or hardcoding employer contacts.
