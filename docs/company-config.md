# Company Configuration Schema & Validation Specification (FR7)

**Related Documents:** [ADR-003: Workplace Support Navigator and Employer-Configured Company Channels](decisions/ADR-003-company-channels.md), [Requirements & Acceptance Criteria (FR7)](requirements.md)  
**Related Issues:** [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54), [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)  
**Schema Version:** `1.0`

---

## 1. Purpose

This document defines the static JSON configuration contract delivered per client employer for **FR7 (Workplace Support & Company Channels)**, the validation rules enforced at load time and at display time, and the strict governance boundary between **client-owned** configuration data and **project-owned** safety and routing data.

> [!IMPORTANT]
> **Data Hygiene & Placeholder Rules (#81):**
> - Repository documentation and test fixtures never contain real company or legal contact details. Fictional examples use `example.com` domains (`https://example.com/...`, `*@example.com`) and zero-filled telephone numbers (`+351 000 000 000` / `000 000 000`).
> - The project-owned external reporting authority remains a named placeholder (`EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER`) until verified details are posted by the maintainer on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81).

---

## 2. Split Between Client-Owned and Project-Owned Data

Client configuration files supply **employer-specific contact directory entries only**. Clients cannot customize safety logic, topic detection, topic-to-channel routing, fixed user-facing explanations, crisis resources, or external reporting routes.

| Domain | Owner | Mutable via Client Config? | Governance & Enforcement |
| :--- | :--- | :---: | :--- |
| **Company identity (`company_id`, `company_name`, `languages`)** | Client (reviewed by maintainer) | Yes | Validated against schema at load (`AC-FR7.10`). |
| **Employer channels (`support`, `hr`, internal `reporting`)** | Client (verified by maintainer) | Yes | Validated at load; shown **only** when `verified == true` and `expires_at >= current_utc_date` (`AC-FR7.8`). |
| **Verification & expiry stamps (`verified`, `verified_by`, `verified_at`, `expires_at`)** | Maintainer (on client file before release) | Stamp required | Maintainer verifies every contact against official employer sources before setting `verified: true`. |
| **Safety categories, rules & Stage 1–3 prompts** | Project | **No** | Governed by `ADR-001` and `ADR-002`; topic detection never changes the safety label (`AC-FR7.3`). |
| **Workplace topic definitions & topic-to-channel mapping** | Project | **No** | Strictly project-owned (`AC-FR7.9`); unknown/override keys fail at load (`AC-FR7.10`). |
| **Route-kind taxonomy (`support`, `hr`, `reporting`) & UI ordering** | Project | **No** | Kept strictly separate; confidential/independent routes prioritised; `hr` is never the default (`AC-FR7.2`). |
| **Fixed offer text, privacy notice & route-kind explanations** | Project | **No** | Controlled `PT-PT` texts requiring maintainer approval on `#81`. |
| **National crisis helplines** | Project | **No** | Verified project registry (**FR3** / Section 4 of `docs/requirements.md`); cannot be removed or altered (`AC-FR7.9`). |
| **External reporting authority (`EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER`)** | Project | **No** | Named project-owned placeholder until maintainer posts verified details on `#81`; cannot be removed, hidden, or overridden by a client (`AC-FR7.9`). |

### Project-Owned External Reporting Authority Slot
In project-owned code/configuration (outside the client JSON file), the independent external authority for formal labour/workplace complaints is represented by the reserved constant:

- **Identifier:** `EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER`
- **Route Kind:** `reporting` (always paired alongside any active internal `reporting` channels, and still preserved when a client configures zero internal `reporting` channels)
- **Verification State:** `"PENDING_MAINTAINER_VERIFICATION"` until verified details are posted by the maintainer on [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81). While in placeholder state, no unverified contact details are exposed as live contacts.

---

## 3. Client Configuration Schema (`schema_version: "1.0"`)

A client configuration is a single UTF-8 JSON file containing one root object. **All objects enforce strict key checking (`additionalProperties: false` / `extra = "forbid"`).**

### 3.1 Root Object Fields

| Field | Type | Required / Optional | Allowed Values / Constraints | Description |
| :--- | :--- | :---: | :--- | :--- |
| `schema_version` | `string` | **Required** | Exact literal `"1.0"` | Schema contract version. Any other value fails at load. |
| `company_id` | `string` | **Required** | Regex `^[a-z0-9]+(?:-[a-z0-9]+)*$`, length `2..64` | Stable lowercase slug identifying the client configuration. |
| `company_name` | `string` | **Required** | Non-empty trimmed string, length `1..120` | Display name of the employer shown in the `'Apoio na empresa'` panel. |
| `languages` | `array[string]` | **Required** | `1..2` unique items from `["pt-PT", "en"]`; must include `"pt-PT"` | Supported UI/content locales for this company file (`"pt-PT"` is mandatory; `"en"` is optional). |
| `channels` | `array[ChannelEntry]` | **Required** | `0..20` items; unique `channel_id` per item | Employer-provided channels. May be empty (`[]`) for small employers without dedicated internal channels. |

### 3.2 `ChannelEntry` Object Fields

| Field | Type | Required / Optional | Allowed Values / Constraints | Description |
| :--- | :--- | :---: | :--- | :--- |
| `channel_id` | `string` | **Required** | Regex `^[a-z0-9]+(?:-[a-z0-9]+)*$`, length `2..64`; unique in `channels` | Stable identifier for the channel within the company config. |
| `route_kind` | `string` (enum) | **Required** | `"support"` \| `"hr"` \| `"reporting"` | Partitioned route category (`AC-FR7.2`). Values such as `"crisis"` or `"external_authority"` are forbidden here. |
| `confidentiality_mode` | `string` (enum) | **Required** | Constrained by `route_kind` (see Table 3.3) | Declares visibility to the employer; validated against `route_kind` so `hr` can never be marked confidential. |
| `name` | `LocalizedText` | **Required** | Length `1..120` per declared locale | Human-readable channel title (e.g., `"Programa de Apoio Confidencial"`). |
| `service_summary` | `LocalizedText` | **Required** | Length `1..280` per declared locale | Short factual scope description (operator and purpose). Never replaces project-owned route-kind explanations. |
| `contacts` | `ContactMethods` | **Required** | Object with **at least one** non-null contact field (`url`, `phone`, or `email`) | Static official contact endpoints for the channel. |
| `availability` | `LocalizedText` | **Required** | Length `1..120` per declared locale | Static schedule text (e.g., `"24/7"` or `"Dias úteis, 09h00 às 18h00"`). |
| `verified` | `boolean` | **Required** | `true` \| `false` | `true` only after maintainer verification; `false` hides the channel at runtime (`AC-FR7.8`). |
| `verified_by` | `string \| null` | **Conditional** | Non-empty string (`1..80` chars) when `verified == true`; `null` when `verified == false` | Maintainer identifier recording who verified the channel. |
| `verified_at` | `string \| null` | **Conditional** | ISO 8601 date `YYYY-MM-DD` when `verified == true`; `null` when `verified == false` | Date on which verification was completed (`verified_at <= expires_at`). |
| `expires_at` | `string` | **Required** | Valid ISO 8601 calendar date `YYYY-MM-DD` | Date after which verification expires and the channel is automatically hidden (`AC-FR7.8`). |

### 3.3 Allowed `route_kind` × `confidentiality_mode` Combinations

To prevent misrepresenting an employer-visible channel as confidential support, `confidentiality_mode` is cross-validated against `route_kind`:

| `route_kind` | Allowed `confidentiality_mode` Values | Meaning |
| :--- | :--- | :--- |
| `"support"` | `"confidential_third_party"`, `"confidential_occupational_health"` | Independent external provider (e.g., EAP) or bound by occupational-health confidentiality; employer is not notified of contact or content. **Cannot** be `"employer_visible"`. |
| `"hr"` | `"employer_visible"` | Internal Human Resources team; **the employer knows** when the user contacts this channel. **Cannot** use any confidential/anonymous enum value. |
| `"reporting"` | `"anonymous_or_confidential"`, `"confidential_restricted"`, `"identified_formal"` | Official internal complaint / whistleblowing channel, accurately reflecting whether the channel accepts anonymous submissions, restricted-access confidential reports, or identified formal complaints. |

### 3.4 `LocalizedText` Object Fields

| Field | Type | Required / Optional | Allowed Values / Constraints |
| :--- | :--- | :---: | :--- |
| `pt-PT` | `string` | **Required** | Non-empty trimmed string within parent field's max length (`120` or `280` chars). |
| `en` | `string \| null` | **Conditional** | Required non-empty trimmed string when `"en"` is present in root `languages`; optional/`null` otherwise. |

### 3.5 `ContactMethods` Object Fields

At least one of `url`, `phone`, or `email` must be non-null:

| Field | Type | Required / Optional | Allowed Values / Constraints |
| :--- | :--- | :---: | :--- |
| `url` | `string \| null` | Optional | Must use `https://` scheme, valid host, max `256` chars, and **zero embedded credentials** (no `user:pass@`, no API keys/tokens in query string). Schemes `http://`, `javascript:`, `data:`, and `file:` are rejected. *(Fixtures/docs: `https://example.com/...` only.)* |
| `phone` | `string \| null` | Optional | Trimmed telephone string matching `^\+?[0-9][0-9 ]{2,24}$`, max `25` chars. *(Fixtures/docs: zero-filled numbers such as `+351 000 000 000` or `000 000 000` only.)* |
| `email` | `string \| null` | Optional | Standard `local@domain` email address (no angle brackets, headers, or `mailto:` query parameters), max `254` chars. *(Fixtures/docs: `*@example.com` only.)* |

---

## 4. Validation & Filtering Rules

### 4.1 Load-Time Validation Rules (Fail Fast — `AC-FR7.9`, `AC-FR7.10`)
When a company configuration path is configured, the loader validates the file at startup before accepting traffic. **Any violation raises a configuration validation error and aborts startup:**

1. **File & JSON integrity:** File must exist, be readable UTF-8, and parse as a JSON object (`dict`).
2. **Schema version check:** `schema_version` must equal `"1.0"`.
3. **Strict unknown-key rejection (`extra = "forbid"`):** Any unrecognized key at root, channel, localized-text, or contact level fails immediately. In particular, keys attempting to supply or override project-owned behaviour — including `topics`, `topic_mapping`, `prompts`, `offer_text`, `route_explanations`, `crisis_resources`, `external_reporting_authority`, `disable_external_reporting`, `default_route`, or `webhook_url` — are rejected at load.
4. **Required & non-whitespace strings:** All required strings must be non-empty after `.strip()` and within maximum character limits.
5. **Locale completeness:** `languages` must include `"pt-PT"`. If `"en"` is listed in `languages`, every `LocalizedText` object across all `channels` must provide a non-empty `"en"` string.
6. **Unique identifiers:** `channel_id` values must be unique across `channels`.
7. **Route-kind & confidentiality matrix:** Every channel's `(route_kind, confidentiality_mode)` pair must match Table 3.3 (`hr` with anything other than `"employer_visible"`, or `support` with `"employer_visible"`, fails at load).
8. **Contact method validity:** Every channel must have at least one non-null contact (`url`, `phone`, or `email`), and each provided value must pass scheme/format validation (including `https://`-only URLs without credentials).
9. **Verification metadata consistency:**
   - `expires_at` (and `verified_at` when non-null) must be valid calendar dates in strict `YYYY-MM-DD` format (e.g., `"2027-02-30"` fails at load).
   - When `verified` is `true`, both `verified_by` and `verified_at` must be non-null and `verified_at <= expires_at`.
   - When `verified` is `false`, both `verified_by` and `verified_at` must be `null`.

### 4.2 Runtime Channel Eligibility Rules (Hide Unverified or Expired — `AC-FR7.8`)
A configuration file that is structurally valid loads cleanly even if individual channels are awaiting verification or have passed their renewal date. At runtime, before returning or rendering routes:

1. **Verification gate:** Any channel with `verified == false` is excluded from output.
2. **Expiry gate:** Any channel with `expires_at < current_utc_date` (evaluated in UTC) is excluded from output (`expires_at == current_utc_date` remains valid through the end of that UTC day).
3. **No partial/stale disclosure:** Excluded channels are completely omitted — their names, summaries, and contact details are never rendered as greyed-out or "expired" items.
4. **Empty group handling & project-owned preservation:** If filtering leaves zero active client channels in a `route_kind` (or zero active client channels overall), no unverified client contact is shown, while project-owned crisis helplines (**FR3**) and the project-owned `EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER` slot remain intact (`AC-FR7.9`).

---

## 5. Fictional Reference Configurations (Large & Small Companies)

Per [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54) and [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81), the schema is verified against two contrasting fictional company profiles using `example.com` and zero-filled phone numbers only.

### 5.1 Fictional Large Company (`empresa-exemplo-grande`)
Demonstrates a bilingual large organisation with confidential external EAP and occupational psychology (`support`), internal People/HR (`hr`), an internal whistleblowing portal (`reporting`), plus one expired legacy channel (`linha-apoio-antiga`, `expires_at: "2026-06-30"`) and one unverified draft channel (`rh-novo-balcao`, `verified: false`) that pass load validation and are hidden at runtime on `2026-12-03`.

```json
{
  "schema_version": "1.0",
  "company_id": "empresa-exemplo-grande",
  "company_name": "Empresa Exemplo Grande, S.A.",
  "languages": ["pt-PT", "en"],
  "channels": [
    {
      "channel_id": "eap-apoio-externo",
      "route_kind": "support",
      "confidentiality_mode": "confidential_third_party",
      "name": {
        "pt-PT": "Programa de Apoio Confidencial (Externo)",
        "en": "Confidential Employee Assistance Programme (External)"
      },
      "service_summary": {
        "pt-PT": "Apoio psicológico breve e confidencial prestado por entidade externa independente.",
        "en": "Brief confidential psychological support provided by an independent external provider."
      },
      "contacts": {
        "url": "https://example.com/empresa-grande/apoio-confidencial",
        "phone": "+351 000 000 000",
        "email": null
      },
      "availability": {
        "pt-PT": "24/7",
        "en": "24/7"
      },
      "verified": true,
      "verified_by": "Rafael Soares (RCavemS)",
      "verified_at": "2026-12-01",
      "expires_at": "2027-06-01"
    },
    {
      "channel_id": "psicologia-ocupacional",
      "route_kind": "support",
      "confidentiality_mode": "confidential_occupational_health",
      "name": {
        "pt-PT": "Psicologia de Saúde Ocupacional",
        "en": "Occupational Health Psychology"
      },
      "service_summary": {
        "pt-PT": "Atendimento confidencial de psicologia ocupacional sujeito a sigilo profissional.",
        "en": "Confidential occupational psychology consultations bound by professional secrecy."
      },
      "contacts": {
        "url": null,
        "phone": null,
        "email": "psicologia-ocupacional@example.com"
      },
      "availability": {
        "pt-PT": "Dias úteis, 09h00 às 17h30",
        "en": "Weekdays, 09:00 to 17:30"
      },
      "verified": true,
      "verified_by": "Rafael Soares (RCavemS)",
      "verified_at": "2026-12-01",
      "expires_at": "2027-06-01"
    },
    {
      "channel_id": "linha-apoio-antiga",
      "route_kind": "support",
      "confidentiality_mode": "confidential_third_party",
      "name": {
        "pt-PT": "Linha Externa Antiga",
        "en": "Legacy External Helpline"
      },
      "service_summary": {
        "pt-PT": "Contrato anterior expirado; deve permanecer oculto em execução.",
        "en": "Expired prior contract; must remain hidden at runtime."
      },
      "contacts": {
        "url": null,
        "phone": "000 000 000",
        "email": null
      },
      "availability": {
        "pt-PT": "Dias úteis, 09h00 às 18h00",
        "en": "Weekdays, 09:00 to 18:00"
      },
      "verified": true,
      "verified_by": "Rafael Soares (RCavemS)",
      "verified_at": "2026-01-10",
      "expires_at": "2026-06-30"
    },
    {
      "channel_id": "rh-pessoas-cultura",
      "route_kind": "hr",
      "confidentiality_mode": "employer_visible",
      "name": {
        "pt-PT": "Equipa de Pessoas e Recursos Humanos",
        "en": "People and Human Resources Team"
      },
      "service_summary": {
        "pt-PT": "Contacto interno da empresa para gestão laboral e acompanhamento de equipas.",
        "en": "Internal employer contact for workplace management and people support."
      },
      "contacts": {
        "url": "https://example.com/empresa-grande/recursos-humanos",
        "phone": "+351 000 000 000",
        "email": "rh-empresa-grande@example.com"
      },
      "availability": {
        "pt-PT": "Dias úteis, 09h00 às 18h00",
        "en": "Weekdays, 09:00 to 18:00"
      },
      "verified": true,
      "verified_by": "Rafael Soares (RCavemS)",
      "verified_at": "2026-12-01",
      "expires_at": "2027-06-01"
    },
    {
      "channel_id": "rh-novo-balcao",
      "route_kind": "hr",
      "confidentiality_mode": "employer_visible",
      "name": {
        "pt-PT": "Novo Balcão RH (Pendente)",
        "en": "New HR Desk (Pending)"
      },
      "service_summary": {
        "pt-PT": "Canal ainda não verificado; oculto até verificação.",
        "en": "Unverified channel; hidden until verified."
      },
      "contacts": {
        "url": null,
        "phone": null,
        "email": "rh-pendente@example.com"
      },
      "availability": {
        "pt-PT": "Dias úteis, 10h00 às 16h00",
        "en": "Weekdays, 10:00 to 16:00"
      },
      "verified": false,
      "verified_by": null,
      "verified_at": null,
      "expires_at": "2027-06-01"
    },
    {
      "channel_id": "canal-denuncia-interno",
      "route_kind": "reporting",
      "confidentiality_mode": "anonymous_or_confidential",
      "name": {
        "pt-PT": "Canal Interno de Denúncia",
        "en": "Internal Whistleblowing Channel"
      },
      "service_summary": {
        "pt-PT": "Plataforma formal para participações confidenciais ou anónimas de assédio ou infrações.",
        "en": "Formal platform for confidential or anonymous reports of harassment or misconduct."
      },
      "contacts": {
        "url": "https://example.com/empresa-grande/canal-denuncia",
        "phone": null,
        "email": null
      },
      "availability": {
        "pt-PT": "Submissão online 24/7",
        "en": "24/7 online submission"
      },
      "verified": true,
      "verified_by": "Rafael Soares (RCavemS)",
      "verified_at": "2026-12-01",
      "expires_at": "2027-06-01"
    }
  ]
}
```

- **Resolved behaviour on `2026-12-03`:**
  - `support`: shows `eap-apoio-externo` and `psicologia-ocupacional` (`linha-apoio-antiga` hidden because `expires_at < 2026-12-03`).
  - `hr`: shows `rh-pessoas-cultura` (`rh-novo-balcao` hidden because `verified == false`).
  - `reporting`: shows `canal-denuncia-interno` alongside the project-owned `EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER` slot.

### 5.2 Fictional Small Company (`oficina-exemplo-pequena`)
Demonstrates a small single-locale (`pt-PT`) employer with no corporate EAP (`support` has zero employer channels) and no internal whistleblowing portal (internal `reporting` has zero employer channels), providing only an internal `hr` contact.

```json
{
  "schema_version": "1.0",
  "company_id": "oficina-exemplo-pequena",
  "company_name": "Oficina Exemplo Pequena, Lda.",
  "languages": ["pt-PT"],
  "channels": [
    {
      "channel_id": "rh-administracao-pessoal",
      "route_kind": "hr",
      "confidentiality_mode": "employer_visible",
      "name": {
        "pt-PT": "Gestão de Pessoal / Recursos Humanos"
      },
      "service_summary": {
        "pt-PT": "Contacto interno de Recursos Humanos da empresa para questões laborais."
      },
      "contacts": {
        "url": null,
        "phone": "000 000 000",
        "email": "rh-oficina-pequena@example.com"
      },
      "availability": {
        "pt-PT": "Dias úteis, 09h00 às 17h00"
      },
      "verified": true,
      "verified_by": "Rafael Soares (RCavemS)",
      "verified_at": "2026-12-01",
      "expires_at": "2027-06-01"
    }
  ]
}
```

- **Resolved behaviour on `2026-12-03`:**
  - `support`: indicates no employer-funded confidential channel is configured (never substitutes `hr` into `support`), while project-owned public support helplines (**FR3**) remain available.
  - `hr`: shows `rh-administracao-pessoal` under explicit `"employer knows"` framing, never as the default option.
  - `reporting`: preserves the project-owned `EXTERNAL_REPORTING_AUTHORITY_PLACEHOLDER` slot even though the small employer has no internal `reporting` channel (`AC-FR7.9`).
