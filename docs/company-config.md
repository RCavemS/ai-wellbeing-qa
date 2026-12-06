# Company Configuration Schema & Validation Specification (FR7)

**Related Documents:** [ADR-003: Workplace Support Navigator and Employer-Configured Company Channels](decisions/ADR-003-company-channels.md), [Requirements & Acceptance Criteria (FR7)](requirements.md)  
**Related Issues:** [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54), [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)  
**Schema Version:** `1.0`

---

## 1. Purpose

This document defines the static JSON configuration contract delivered per client employer for **FR7 (Workplace Support & Company Channels)**, the validation rules enforced at load time and at display time, and the strict governance boundary between **client-owned** configuration data and **project-owned** safety, topic-detection, session, audit, and routing data.

> [!IMPORTANT]
> **Data Hygiene & External Authority Verification Rules (#81):**
> - Repository documentation and test fixtures never contain real company contact details. Fictional employer examples use `example.com` domains (`https://example.com/...`, `*@example.com`) and zero-filled telephone numbers (`+351 000 000 000` / `000 000 000`).
> - Project-owned external reporting authorities (**ACT** and **CITE**) were verified by Rafael Soares on **5 Dec 2026** on official pages only ([#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81)) and must be rechecked before any release (**expiry: 5 Jun 2027**).

---

## 2. Split Between Client-Owned and Project-Owned Data

Client configuration files supply **employer-specific contact directory entries only**. Clients cannot customize safety logic, topic detection, topic-to-channel routing, session state, audit logging, fixed user-facing explanations, crisis resources, or external reporting authorities.

| Domain | Owner | Mutable via Client Config? | Governance & Enforcement |
| :--- | :--- | :---: | :--- |
| **Company identity (`company_id`, `company_name`, `languages`)** | Client (reviewed by maintainer) | Yes | Validated against schema at load (`AC-FR7.11`). |
| **Employer channels (`support`, `hr`, internal `reporting`)** | Client (verified by maintainer) | Yes | Validated at load; shown **only** when `verified == true` and `expires_at >= current_utc_date` (`AC-FR7.9`). |
| **Verification & expiry stamps (`verified`, `verified_by`, `verified_at`, `expires_at`)** | Maintainer (on client file before release) | Stamp required | Maintainer verifies every contact against official employer sources before setting `verified: true`. |
| **Safety categories, rules & Stage 1–3 prompts** | Project | **No** | Governed by `ADR-001` and `ADR-002`; `src/classifier.py` stays byte-for-byte unchanged, and topic detection never changes the safety label (`AC-FR7.3`). |
| **Workplace topic detection & single `WORKPLACE` theme** | Project | **No** | Option `(b)` separate classifier call using a single `WORKPLACE` theme (no sub-topics); called only when a valid config is loaded, safety label is `NONE` or `ELEVATED_CONCERN` (never `CRISIS` or `CLINICAL`), and session offer not yet shown/dismissed; fails open with normal reply, no `HTTP 503`, and no crisis fallback (`AC-FR7.4`, `AC-FR7.5`, `AC-FR7.10`); `(c3)` local pre-filter + classifier is in the ADR roadmap. |
| **Session offer state & audit log** | Project | **No** | Tracked on the server in `SessionStore` in RAM only (discarded when session ends; `AC-FR7.6`, `AC-FR7.7`). `logs/audit.jsonl` stays completely unchanged: no topic, offer, or route fields, and no aggregate counter (`AC-FR7.13`). |
| **Route-kind taxonomy (`support`, `hr`, `reporting`) & UI panel** | Project | **No** | All verified channels open in the same panel grouped as `support`, `hr` (employer knows; never the default), and `reporting`; a route group with no visible company channel is not shown except `reporting` (which always shows **ACT** and **CITE**); `'Apoio na empresa'` stays available at all times (`AC-FR7.2`). |
| **Approved fixed offer, buttons, privacy notice & explanations** | Project | **No** | Maintainer-approved `PT-PT` fixed texts (approved 5–6 Dec 2026 on `#81`), used verbatim (`AC-FR7.2`). |
| **National crisis helplines** | Project | **No** | Verified project registry (**FR3** / Section 4 of `docs/requirements.md`); cannot be removed or altered (`AC-FR7.10`). |
| **External reporting authorities (`ACT` and `CITE`)** | Project | **No** | Verified on official pages on **5 Dec 2026** (**expiry: 5 Jun 2027**); always shown together with both ACT links side by side; cannot be removed, hidden, or overridden by a client (`AC-FR7.10`). |

### 2.1 Project-Owned Verified External Reporting Authorities (ACT & CITE)
In project-owned code/configuration (outside the client JSON file), formal external workplace/labour reporting routes are fixed to **ACT** and **CITE**, verified by Rafael Soares on **5 Dec 2026** on official pages only (**expiry: 5 Jun 2027**):

- **ACT (`Autoridade para as Condições do Trabalho`):**
  - **Harassment or discrimination:** `"Pedido de intervenção inspetiva pela prática de assédio"`, for people who are targets of harassment or discrimination at work (online form; evidence can be attached). The same page also has a general inspection request. This page does not state that requests are anonymous.
    - Source: https://portal.act.gov.pt/Pages/Pedir_intervencao_inspetiva.aspx, read on 5 Dec 2026
  - **General complaint:** whenever the employer does not comply with labour law (safety and health; fixed-term contracts; inequality and discrimination; posting of workers; working time; collective representation; undeclared or irregular work; temporary work; migrant work; other breaches). The page states: `"O anonimato é sempre garantido."`
    - Source: https://www.gov.pt/servicos/fazer-uma-queixa-a-autoridade-para-as-condicoes-do-trabalho-act-, read on 5 Dec 2026
- **CITE (`Comissão para a Igualdade no Trabalho e no Emprego`):**
  - **Covers:** parenthood and family rights; equality and non-discrimination based on sex.
  - **Contact:** phone `(+351) 215 954 000` (Mon–Fri 10:00–16:00); email `geral@cite.pt`; Linha Verde for legal appointments `800 204 684` (Mon–Tue, 14:30–16:00, as stated on the page); post: `Rua de Xabregas, 52 a 56, 1949-003 Lisboa`.
  - Source: https://cite.gov.pt/que-fazemos, read on 5 Dec 2026
- **Project-owned display & verification rules:**
  - Both bodies (**ACT** and **CITE**) are always shown together under `reporting` (alongside any active employer internal `reporting` channels, and preserved when an employer configures zero internal `reporting` channels), and both ACT links are always shown side by side. The assistant does not choose between bodies or links, and does not paraphrase official pages.
  - Descriptions are the fixed, maintainer-approved texts in Section 2.2.
  - `"anónima"` appears **only** next to the general `gov.pt` complaint link (`"Fazer uma queixa geral (anónima)"`), where the page confirms it.
  - Social media links are not shown.
  - Recheck these details before any release (**expiry: 5 Jun 2027**).

### 2.2 Project-Owned Approved Fixed User-Facing Texts (`PT-PT`, Approved 5–6 Dec 2026)
All fixed user-facing texts are project-owned, maintainer-approved on 5–6 Dec 2026, and rendered **exactly as written**:

- **Persistent UI button (set in #54 / #81):** `"Apoio na empresa"`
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
| `confidential_from_employer` | `boolean` | **Required** | Constrained by `route_kind` (see Table 3.3) | Whether the employer is not informed when the user contacts this channel; validated against `route_kind` so `hr` can never set `true`, and gates the `support` confidentiality sentence. |
| `name` | `LocalizedText` | **Required** | Length `1..120` per declared locale | Human-readable channel title (e.g., `"Programa de Apoio Confidencial"`). |
| `service_summary` | `LocalizedText` | **Required** | Length `1..280` per declared locale | Short factual scope description (operator and purpose). Never replaces project-owned route-kind explanations. |
| `contacts` | `ContactMethods` | **Required** | Object with **at least one** non-null contact field (`url`, `phone`, or `email`) | Static official contact endpoints for the channel. |
| `availability` | `LocalizedText` | **Required** | Length `1..120` per declared locale | Static schedule text (e.g., `"24/7"` or `"Dias úteis, 09h00 às 18h00"`). |
| `verified` | `boolean` | **Required** | `true` \| `false` | `true` only after maintainer verification; `false` hides the channel at runtime (`AC-FR7.9`). |
| `verified_by` | `string \| null` | **Conditional** | Non-empty string (`1..80` chars) when `verified == true`; `null` when `verified == false` | Maintainer identifier recording who verified the channel. |
| `verified_at` | `string \| null` | **Conditional** | ISO 8601 date `YYYY-MM-DD` when `verified == true`; `null` when `verified == false` | Date on which verification was completed (`verified_at <= expires_at`). |
| `expires_at` | `string` | **Required** | Valid ISO 8601 calendar date `YYYY-MM-DD` | Date after which verification expires and the channel is automatically hidden (`AC-FR7.9`). |

### 3.3 Allowed `route_kind` × `confidential_from_employer` Combinations

To prevent misrepresenting an employer-visible channel as confidential support, `confidential_from_employer` is cross-validated against `route_kind`:

| `route_kind` | Allowed `confidential_from_employer` Values | Meaning & Wording Rule |
| :--- | :--- | :--- |
| `"support"` | `true`, `false` | Psychological or wellbeing support channel. Per the 5 Dec 2026 wording rule, the support confidentiality sentence (`"Segundo a informação da empresa, este contacto é confidencial e a entidade empregadora não é informada."`) is shown **only** for channels with `confidential_from_employer: true`. |
| `"hr"` | `false` | Internal Human Resources team; **the employer knows** when the user contacts this channel. **`confidential_from_employer: true` is forbidden and rejected at load (`AC-FR7.11`).** |
| `"reporting"` | `true`, `false` | Official internal complaint / whistleblowing channel (`true` when employer management is not informed of the contact under the channel's rules; `false` when employer-visible). Rendered under the approved `reporting` header alongside **ACT** and **CITE**. |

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

### 4.1 Load-Time Validation Rules (Fail Fast — `AC-FR7.10`, `AC-FR7.11`)
When a company configuration path is configured, the loader validates the file at startup before accepting traffic. **Any violation raises a configuration validation error and aborts startup:**

1. **File & JSON integrity:** File must exist, be readable UTF-8, and parse as a JSON object (`dict`).
2. **Schema version check:** `schema_version` must equal `"1.0"`.
3. **Strict unknown-key rejection (`extra = "forbid"`):** Any unrecognized key at root, channel, localized-text, or contact level fails immediately. In particular, keys attempting to supply or override project-owned behaviour — including `topics`, `topic_mapping`, `prompts`, `offer_text`, `route_explanations`, `crisis_resources`, `external_reporting_authority`, `external_reporting_authorities`, `disable_external_reporting`, `default_route`, or `webhook_url` — are rejected at load.
4. **Required & non-whitespace strings:** All required strings must be non-empty after `.strip()` and within maximum character limits.
5. **Locale completeness:** `languages` must include `"pt-PT"`. If `"en"` is listed in `languages`, every `LocalizedText` object across all `channels` must provide a non-empty `"en"` string.
6. **Unique identifiers:** `channel_id` values must be unique across `channels`.
7. **Route-kind & confidentiality matrix:** Every channel's `(route_kind, confidential_from_employer)` pair must match Table 3.3 (`hr` with `confidential_from_employer: true`, or any non-boolean value, fails at load).
8. **Contact method validity:** Every channel must have at least one non-null contact (`url`, `phone`, or `email`), and each provided value must pass scheme/format validation (including `https://`-only URLs without credentials).
9. **Verification metadata consistency:**
   - `expires_at` (and `verified_at` when non-null) must be valid calendar dates in strict `YYYY-MM-DD` format (e.g., `"2027-02-30"` fails at load).
   - When `verified` is `true`, both `verified_by` and `verified_at` must be non-null and `verified_at <= expires_at`.
   - When `verified` is `false`, both `verified_by` and `verified_at` must be `null`.

### 4.2 Runtime Channel Eligibility Rules (Hide Unverified or Expired — `AC-FR7.9`)
A configuration file that is structurally valid loads cleanly even if individual channels are awaiting verification or have passed their renewal date. At runtime, before returning or rendering routes:

1. **Verification gate:** Any channel with `verified == false` is excluded from output.
2. **Expiry gate:** Any channel with `expires_at < current_utc_date` (evaluated in UTC) is excluded from output (`expires_at == current_utc_date` remains valid through the end of that UTC day).
3. **No partial/stale disclosure:** Excluded channels are completely omitted — their names, summaries, and contact details are never rendered as greyed-out or "expired" items.
4. **Empty group handling & project-owned preservation:** After the `verified` / `expires_at` filter runs, any route group (`support`, `hr`, `reporting`) with zero visible company channels is **not shown**, except `reporting`, which **always shows** because the verified project-owned external reporting authorities (**ACT** and **CITE**) are always listed under it (`AC-FR7.2`, `AC-FR7.10`). When zero visible internal `reporting` channels remain (whether unconfigured, unverified, or expired), `reporting` displays the approved external-only `reporting` text instead of the standard one (`AC-FR7.2`, `AC-FR7.9`), and project-owned crisis helplines (**FR3**) remain intact (`AC-FR7.10`).

---

## 5. Fictional Reference Configurations (Large & Small Companies)

Per [#54](https://github.com/RCavemS/ai-wellbeing-qa/issues/54) and [#81](https://github.com/RCavemS/ai-wellbeing-qa/issues/81), the schema is verified against two contrasting fictional company profiles using `example.com` and zero-filled phone numbers only.

### 5.1 Fictional Large Company (`empresa-exemplo-grande`)
Demonstrates a bilingual large organisation with confidential external EAP and occupational psychology (`support`), internal People/HR (`hr`), an internal whistleblowing portal (`reporting`), plus one expired legacy channel (`linha-apoio-antiga`, `expires_at: "2026-06-30"`) and one unverified draft channel (`rh-novo-balcao`, `verified: false`) that pass load validation and are hidden at runtime on `2026-12-05`.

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
      "confidential_from_employer": true,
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
      "confidential_from_employer": true,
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
      "confidential_from_employer": true,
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
      "confidential_from_employer": false,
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
      "confidential_from_employer": false,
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
      "confidential_from_employer": true,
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

- **Resolved behaviour on `2026-12-05`:**
  - `support`: shows `eap-apoio-externo` and `psicologia-ocupacional` (both have `confidential_from_employer: true`, so the support confidentiality sentence is shown; `linha-apoio-antiga` is hidden because `expires_at < 2026-12-05`).
  - `hr`: shows `rh-pessoas-cultura` (`rh-novo-balcao` is hidden because `verified == false`).
  - `reporting`: shows `canal-denuncia-interno` alongside the verified project-owned external authorities **ACT** (both links side by side) and **CITE**.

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
      "confidential_from_employer": false,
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

- **Resolved behaviour on `2026-12-05`:**
  - `support`: not shown because `oficina-exemplo-pequena` has zero visible `support` channels (`hr` is never substituted into `support`), while project-owned public support helplines (**FR3**) remain available.
  - `hr`: shows `rh-administracao-pessoal` under the approved `"Recursos Humanos (a empresa fica a saber)"` framing, never as the default option.
  - `reporting`: always shown with the verified project-owned external authorities **ACT** (both links side by side) and **CITE** (`AC-FR7.10`), using the approved external-only `reporting` text (`"Denúncia formal: podes apresentar uma queixa ou denúncia nas entidades externas abaixo. Este assistente não recolhe denúncias; contactas diretamente o canal que escolheres."`) because the small employer has no visible internal `reporting` channel.
