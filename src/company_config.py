"""Company configuration loader, schema validator, and project-owned routes (FR7, ADR-003)."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Optional, Union
from urllib.parse import parse_qsl, urlsplit

from src.config import Config
from src.safety import CRISIS_RESOURCES

SCHEMA_VERSION = "1.0"
COMPANIES_DIR = Path(__file__).resolve().parent.parent / "config" / "companies"

ROUTE_KIND_SUPPORT = "support"
ROUTE_KIND_HR = "hr"
ROUTE_KIND_REPORTING = "reporting"
VALID_ROUTE_KINDS = (ROUTE_KIND_SUPPORT, ROUTE_KIND_HR, ROUTE_KIND_REPORTING)
ALLOWED_LANGUAGES = ("pt-PT", "en")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PHONE_RE = re.compile(r"^\+?[0-9][0-9 ]{2,24}$")
_TEL_INPUT_RE = re.compile(r"^(?:\(\+\d+\)|\+?\d)[0-9 \-]*$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]+$")

_ROOT_REQUIRED_KEYS = frozenset(
    {"schema_version", "company_id", "company_name", "languages", "channels"}
)
_CHANNEL_REQUIRED_KEYS = frozenset(
    {
        "channel_id",
        "route_kind",
        "confidential_from_employer",
        "name",
        "service_summary",
        "contacts",
        "availability",
        "verified",
        "expires_at",
    }
)
_CHANNEL_ALLOWED_KEYS = _CHANNEL_REQUIRED_KEYS | frozenset({"verified_by", "verified_at"})
_LOCALIZED_ALLOWED_KEYS = frozenset({"pt-PT", "en"})
_CONTACTS_ALLOWED_KEYS = frozenset({"url", "phone", "email"})

_FORBIDDEN_PROJECT_OWNED_KEYS = frozenset(
    {
        "topics",
        "topic_mapping",
        "prompts",
        "offer_text",
        "route_explanations",
        "privacy_notice",
        "crisis_resources",
        "crisis_lines",
        "remove_crisis_resources",
        "disable_crisis_resources",
        "external_reporting_authority",
        "external_reporting_authorities",
        "disable_external_reporting",
        "remove_external_reporting",
        "act",
        "cite",
        "default_route",
        "webhook_url",
    }
)

_CREDENTIAL_QUERY_KEYS = frozenset(
    {
        "key",
        "apikey",
        "token",
        "accesstoken",
        "authtoken",
        "secret",
        "password",
        "passwd",
        "pwd",
        "auth",
        "credential",
        "credentials",
        "bearer",
    }
)

# Maintainer-approved fixed PT-PT user-facing texts (Rafael Soares / RCavemS, 5 Dec 2026, Issue #81)
PERSISTENT_COMPANY_BUTTON_LABEL = "Apoio na empresa"
CLOSE_COMPANY_PANEL_LABEL = "Fechar"
COMPANY_OFFER_TEXT = (
    "Parece que esta situação pode estar ligada ao trabalho. Se quiseres, posso mostrar as opções "
    "disponíveis na tua empresa: apoio confidencial, Recursos Humanos e canais de denúncia. "
    "Nenhum canal é contactado sem a tua escolha."
)
COMPANY_OFFER_ACCEPT_LABEL = "Ver opções"
COMPANY_OFFER_DISMISS_LABEL = "Agora não"
COMPANY_PRIVACY_NOTICE = (
    "Esta aplicação não partilha a conversa com a tua entidade empregadora nem a notifica. "
    "Este assistente não recebe nem regista queixas: apenas mostra os canais oficiais, para que "
    "possas decidir se e como queres avançar."
)
SUPPORT_EXPLANATION_PREFIX = (
    "Apoio confidencial: apoio psicológico ou de bem-estar (por exemplo, programa de apoio ou "
    "psicologia ocupacional)."
)
SUPPORT_CONFIDENTIALITY_SENTENCE = (
    "Segundo a informação da empresa, este contacto é confidencial e a entidade empregadora não é informada."
)
SUPPORT_EXPLANATION_TEXT = f"{SUPPORT_EXPLANATION_PREFIX} {SUPPORT_CONFIDENTIALITY_SENTENCE}"
HR_EXPLANATION_TEXT = (
    "Recursos Humanos (a empresa fica a saber): contacto interno para questões laborais, mediação "
    "ou acompanhamento. Ao usares este canal, a empresa toma conhecimento do teu contacto."
)
REPORTING_EXPLANATION_TEXT = (
    "Denúncia formal: canais oficiais para apresentar uma queixa ou denúncia, incluindo o canal "
    "interno da empresa (que pode permitir denúncia confidencial ou anónima, conforme as suas regras) "
    "e as entidades externas abaixo. Este assistente não recolhe denúncias; contactas diretamente "
    "o canal que escolheres."
)
REPORTING_NO_INTERNAL_EXPLANATION_TEXT = (
    "Denúncia formal: podes apresentar uma queixa ou denúncia nas entidades externas abaixo. "
    "Este assistente não recolhe denúncias; contactas diretamente o canal que escolheres."
)

# Verified external reporting authorities (verified by Rafael Soares on 5 Dec 2026, Issue #81; expiry: 5 Jun 2027)
EXTERNAL_AUTHORITIES_VERIFIED_BY = "Rafael Soares (RCavemS)"
EXTERNAL_AUTHORITIES_VERIFIED_AT = "2026-12-05"
EXTERNAL_AUTHORITIES_EXPIRES_AT = "2027-06-05"

ACT_NAME = "ACT (Autoridade para as Condições do Trabalho)"
ACT_DESCRIPTION_TEXT = "Para assédio, discriminação ou outros incumprimentos da lei laboral."
ACT_HARASSMENT_LINK_LABEL = "Pedir intervenção da ACT por assédio ou discriminação"
ACT_HARASSMENT_LINK_URL = "https://portal.act.gov.pt/Pages/Pedir_intervencao_inspetiva.aspx"
ACT_GENERAL_LINK_LABEL = "Fazer uma queixa geral (anónima)"
ACT_GENERAL_LINK_URL = (
    "https://www.gov.pt/servicos/fazer-uma-queixa-a-autoridade-para-as-condicoes-do-trabalho-act-"
)

CITE_NAME = "CITE (Comissão para a Igualdade no Trabalho e no Emprego)"
CITE_DESCRIPTION_TEXT = (
    "Para discriminação em razão do sexo, ou direitos ligados à parentalidade e à família."
)
CITE_PHONE = "(+351) 215 954 000"
CITE_PHONE_HOURS = "2.ª a 6.ª, 10h00–16h00"
CITE_EMAIL = "geral@cite.pt"
CITE_LEGAL_APPOINTMENTS_LABEL = "Linha Verde"
CITE_LEGAL_APPOINTMENTS_LINE = "800 204 684"
CITE_LEGAL_APPOINTMENTS_HOURS = "2.ª e 3.ª, 14h30–16h00"
CITE_POSTAL_ADDRESS = "Rua de Xabregas, 52 a 56, 1949-003 Lisboa"
CITE_SOURCE_URL = "https://cite.gov.pt/que-fazemos"

PROJECT_OWNED_EXTERNAL_AUTHORITIES: tuple[dict[str, Any], ...] = (
    {
        "authority_id": "act",
        "name": ACT_NAME,
        "description": ACT_DESCRIPTION_TEXT,
        "links": [
            {
                "label": ACT_HARASSMENT_LINK_LABEL,
                "url": ACT_HARASSMENT_LINK_URL,
                "anonymous": False,
            },
            {
                "label": ACT_GENERAL_LINK_LABEL,
                "url": ACT_GENERAL_LINK_URL,
                "anonymous": True,
            },
        ],
        "contacts": None,
        "verified_by": EXTERNAL_AUTHORITIES_VERIFIED_BY,
        "verified_at": EXTERNAL_AUTHORITIES_VERIFIED_AT,
        "expires_at": EXTERNAL_AUTHORITIES_EXPIRES_AT,
    },
    {
        "authority_id": "cite",
        "name": CITE_NAME,
        "description": CITE_DESCRIPTION_TEXT,
        "links": [],
        "contacts": {
            "url": CITE_SOURCE_URL,
            "phone": CITE_PHONE,
            "phone_tel": "tel:+351215954000",
            "phone_hours": CITE_PHONE_HOURS,
            "legal_appointments_label": CITE_LEGAL_APPOINTMENTS_LABEL,
            "legal_appointments_phone": CITE_LEGAL_APPOINTMENTS_LINE,
            "legal_appointments_tel": "tel:800204684",
            "legal_appointments_hours": CITE_LEGAL_APPOINTMENTS_HOURS,
            "email": CITE_EMAIL,
            "post": CITE_POSTAL_ADDRESS,
        },
        "verified_by": EXTERNAL_AUTHORITIES_VERIFIED_BY,
        "verified_at": EXTERNAL_AUTHORITIES_VERIFIED_AT,
        "expires_at": EXTERNAL_AUTHORITIES_EXPIRES_AT,
    },
)


class CompanyConfigError(ValueError):
    """Raised when a company configuration fails fail-fast schema or policy validation at startup."""


@dataclass(frozen=True)
class LocalizedText:
    """Localized string values validated against declared company locales."""

    pt_pt: str
    en: Optional[str] = None

    def for_locale(self, locale: str = "pt-PT") -> str:
        if locale == "en" and self.en:
            return self.en
        return self.pt_pt


@dataclass(frozen=True)
class ContactMethods:
    """Validated static official contact methods for an employer channel."""

    url: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None

    def to_dict(self) -> dict[str, Optional[str]]:
        return {
            "url": self.url,
            "phone": self.phone,
            "phone_tel": format_tel_uri(self.phone) if self.phone else None,
            "email": self.email,
        }


@dataclass(frozen=True)
class ChannelEntry:
    """Validated employer channel entry from a company configuration file."""

    channel_id: str
    route_kind: str
    confidential_from_employer: bool
    name: LocalizedText
    service_summary: LocalizedText
    contacts: ContactMethods
    availability: LocalizedText
    verified: bool
    verified_by: Optional[str]
    verified_at: Optional[date]
    expires_at: date

    def is_active_on(self, reference_date: date) -> bool:
        return self.verified and self.expires_at >= reference_date


@dataclass(frozen=True)
class CompanyConfig:
    """Validated client company configuration (schema_version 1.0)."""

    schema_version: str
    company_id: str
    company_name: str
    languages: tuple[str, ...]
    channels: tuple[ChannelEntry, ...]


def format_tel_uri(phone: str) -> str:
    """Format a telephone string into a strict tel: URI containing only optional leading '+' and digits."""
    raw = str(phone).strip()
    if not raw or not _TEL_INPUT_RE.fullmatch(raw):
        raise ValueError("Phone string contains invalid non-telephone characters.")
    first_digit_idx = next((i for i, ch in enumerate(raw) if ch.isdigit()), -1)
    has_plus = first_digit_idx > 0 and "+" in raw[:first_digit_idx]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        raise ValueError("Phone string contains no digits.")
    return f"tel:+{digits}" if has_plus else f"tel:{digits}"


def get_project_owned_external_authorities() -> list[dict[str, Any]]:
    """Return a deep copy of project-owned verified external authorities (ACT and CITE)."""
    return deepcopy(list(PROJECT_OWNED_EXTERNAL_AUTHORITIES))


def get_project_owned_crisis_resources() -> list[dict[str, str]]:
    """Return project-owned verified crisis helplines (112 first, SNS 24, SOS Voz Amiga)."""
    ordered_keys = ("112", "SNS 24", "SOS Voz Amiga")
    return [deepcopy(CRISIS_RESOURCES[key]) for key in ordered_keys]


def build_company_offer_payload() -> dict[str, str]:
    """Return the maintainer-approved proactive company-channel offer payload."""
    return {
        "text": COMPANY_OFFER_TEXT,
        "accept_label": COMPANY_OFFER_ACCEPT_LABEL,
        "dismiss_label": COMPANY_OFFER_DISMISS_LABEL,
    }


def _check_object_keys(
    obj: Any,
    *,
    context: str,
    required_keys: frozenset[str],
    allowed_keys: frozenset[str],
) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise CompanyConfigError(f"Expected JSON object for {context}.")

    present_keys = set(obj.keys())
    extra_keys = sorted(present_keys - allowed_keys)
    if extra_keys:
        for key in extra_keys:
            if key in _FORBIDDEN_PROJECT_OWNED_KEYS or "crisis" in key.lower() or "external" in key.lower():
                raise CompanyConfigError(
                    f"Client configuration cannot remove, disable, or override project-owned routes, "
                    f"authorities, prompts, or mappings (forbidden key '{key}' in {context})."
                )
        raise CompanyConfigError(
            f"Unrecognized key(s) in {context}: {', '.join(repr(k) for k in extra_keys)}."
        )

    missing_keys = sorted(required_keys - present_keys)
    if missing_keys:
        raise CompanyConfigError(
            f"Missing required key(s) in {context}: {', '.join(repr(k) for k in missing_keys)}."
        )
    return obj


def _parse_iso_date(value: Any, *, field_label: str) -> date:
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        raise CompanyConfigError(
            f"Field '{field_label}' must be a valid ISO 8601 calendar date in YYYY-MM-DD format."
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CompanyConfigError(
            f"Field '{field_label}' is not a valid calendar date."
        ) from exc


def _validate_slug(value: Any, *, field_label: str) -> str:
    if not isinstance(value, str) or not (2 <= len(value) <= 64) or not _SLUG_RE.match(value):
        raise CompanyConfigError(
            f"Field '{field_label}' must be a lowercase slug (2..64 chars, matching ^[a-z0-9]+(?:-[a-z0-9]+)*$)."
        )
    return value


def _validate_non_empty_str(value: Any, *, field_label: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise CompanyConfigError(f"Field '{field_label}' must be a string.")
    trimmed = value.strip()
    if not trimmed or len(trimmed) > max_len or len(value) > max_len:
        raise CompanyConfigError(
            f"Field '{field_label}' must be a non-empty string of at most {max_len} characters."
        )
    return trimmed


def _validate_localized_text(
    raw: Any,
    *,
    context: str,
    max_len: int,
    require_en: bool,
) -> LocalizedText:
    data = _check_object_keys(
        raw,
        context=context,
        required_keys=frozenset({"pt-PT"}),
        allowed_keys=_LOCALIZED_ALLOWED_KEYS,
    )
    pt_val = _validate_non_empty_str(
        data["pt-PT"],
        field_label=f"{context}.pt-PT",
        max_len=max_len,
    )
    en_raw = data.get("en")
    if require_en:
        if en_raw is None:
            raise CompanyConfigError(
                f"Field '{context}.en' is required because 'en' is declared in company languages."
            )
        en_val: Optional[str] = _validate_non_empty_str(
            en_raw,
            field_label=f"{context}.en",
            max_len=max_len,
        )
    elif en_raw is None:
        en_val = None
    else:
        en_val = _validate_non_empty_str(
            en_raw,
            field_label=f"{context}.en",
            max_len=max_len,
        )
    return LocalizedText(pt_pt=pt_val, en=en_val)


def _validate_https_url(raw_url: Any, *, channel_id: str) -> str:
    """Validate https:// URL without echoing raw URL or credentials in error messages (Lesson #67)."""
    if not isinstance(raw_url, str):
        raise CompanyConfigError(f"Channel '{channel_id}' contacts.url must be a string or null.")
    trimmed = raw_url.strip()
    if not trimmed or len(trimmed) > 256 or any(ch.isspace() for ch in trimmed):
        raise CompanyConfigError(
            f"Channel '{channel_id}' contacts.url must be a valid URL of at most 256 characters."
        )

    parsed = urlsplit(trimmed)
    if parsed.scheme.lower() != "https" or not trimmed.startswith("https://"):
        raise CompanyConfigError(
            f"Channel '{channel_id}' contacts.url must use the 'https://' scheme."
        )
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise CompanyConfigError(
            f"Channel '{channel_id}' contacts.url must not contain embedded credentials."
        )
    hostname = parsed.hostname
    if (
        not hostname
        or "." not in hostname
        or hostname.startswith((".", "-"))
        or hostname.endswith((".", "-"))
        or not _HOSTNAME_RE.match(hostname)
    ):
        raise CompanyConfigError(
            f"Channel '{channel_id}' contacts.url must specify a valid HTTPS host."
        )
    for param_key, _ in parse_qsl(parsed.query, keep_blank_values=True):
        normalized_key = param_key.lower().replace("_", "").replace("-", "")
        if normalized_key in _CREDENTIAL_QUERY_KEYS:
            raise CompanyConfigError(
                f"Channel '{channel_id}' contacts.url must not include API keys, tokens, or credentials in query parameters."
            )
    return trimmed


def _validate_contacts(raw: Any, *, channel_id: str) -> ContactMethods:
    context = f"channels['{channel_id}'].contacts"
    data = _check_object_keys(
        raw,
        context=context,
        required_keys=frozenset(),
        allowed_keys=_CONTACTS_ALLOWED_KEYS,
    )

    url_raw = data.get("url")
    phone_raw = data.get("phone")
    email_raw = data.get("email")

    url_val = _validate_https_url(url_raw, channel_id=channel_id) if url_raw is not None else None

    phone_val: Optional[str] = None
    if phone_raw is not None:
        if not isinstance(phone_raw, str):
            raise CompanyConfigError(f"Channel '{channel_id}' contacts.phone must be a string or null.")
        trimmed_phone = phone_raw.strip()
        if len(trimmed_phone) > 25 or not _PHONE_RE.match(trimmed_phone):
            raise CompanyConfigError(
                f"Channel '{channel_id}' contacts.phone has an invalid telephone format."
            )
        phone_val = trimmed_phone

    email_val: Optional[str] = None
    if email_raw is not None:
        if not isinstance(email_raw, str):
            raise CompanyConfigError(f"Channel '{channel_id}' contacts.email must be a string or null.")
        trimmed_email = email_raw.strip()
        if (
            len(trimmed_email) > 254
            or trimmed_email.lower().startswith("mailto:")
            or not _EMAIL_RE.match(trimmed_email)
        ):
            raise CompanyConfigError(
                f"Channel '{channel_id}' contacts.email must be a valid local@domain email address."
            )
        email_val = trimmed_email

    if url_val is None and phone_val is None and email_val is None:
        raise CompanyConfigError(
            f"Channel '{channel_id}' contacts must provide at least one non-null contact method (url, phone, or email)."
        )

    return ContactMethods(url=url_val, phone=phone_val, email=email_val)


def _validate_channel(raw: Any, *, index: int, require_en: bool) -> ChannelEntry:
    prelim_context = f"channels[{index}]"
    data = _check_object_keys(
        raw,
        context=prelim_context,
        required_keys=_CHANNEL_REQUIRED_KEYS,
        allowed_keys=_CHANNEL_ALLOWED_KEYS,
    )

    channel_id = _validate_slug(data["channel_id"], field_label=f"{prelim_context}.channel_id")
    context = f"channels['{channel_id}']"

    route_kind = data["route_kind"]
    if not isinstance(route_kind, str) or route_kind not in VALID_ROUTE_KINDS:
        if isinstance(route_kind, str) and route_kind in ("crisis", "external_authority", "act", "cite"):
            raise CompanyConfigError(
                f"Channel '{channel_id}' cannot use project-owned route_kind '{route_kind}'."
            )
        raise CompanyConfigError(
            f"Channel '{channel_id}' route_kind must be one of {list(VALID_ROUTE_KINDS)}."
        )

    confidential = data["confidential_from_employer"]
    if not isinstance(confidential, bool):
        raise CompanyConfigError(
            f"Channel '{channel_id}' confidential_from_employer must be a boolean."
        )
    if route_kind == ROUTE_KIND_HR and confidential is True:
        raise CompanyConfigError(
            f"Channel '{channel_id}' has route_kind='hr' with confidential_from_employer=true, "
            "which is forbidden because the employer knows when Human Resources is contacted."
        )

    name = _validate_localized_text(
        data["name"],
        context=f"{context}.name",
        max_len=120,
        require_en=require_en,
    )
    service_summary = _validate_localized_text(
        data["service_summary"],
        context=f"{context}.service_summary",
        max_len=280,
        require_en=require_en,
    )
    contacts = _validate_contacts(data["contacts"], channel_id=channel_id)
    availability = _validate_localized_text(
        data["availability"],
        context=f"{context}.availability",
        max_len=120,
        require_en=require_en,
    )

    verified = data["verified"]
    if not isinstance(verified, bool):
        raise CompanyConfigError(f"Channel '{channel_id}' verified must be a boolean.")

    expires_at = _parse_iso_date(data["expires_at"], field_label=f"{context}.expires_at")
    verified_by_raw = data.get("verified_by")
    verified_at_raw = data.get("verified_at")

    if verified:
        if verified_by_raw is None or verified_at_raw is None:
            raise CompanyConfigError(
                f"Channel '{channel_id}' with verified=true must specify both verified_by and verified_at."
            )
        verified_by: Optional[str] = _validate_non_empty_str(
            verified_by_raw,
            field_label=f"{context}.verified_by",
            max_len=80,
        )
        verified_at: Optional[date] = _parse_iso_date(
            verified_at_raw,
            field_label=f"{context}.verified_at",
        )
        if verified_at > expires_at:
            raise CompanyConfigError(
                f"Channel '{channel_id}' verified_at cannot be later than expires_at."
            )
    else:
        if verified_by_raw is not None or verified_at_raw is not None:
            raise CompanyConfigError(
                f"Channel '{channel_id}' with verified=false must have verified_by=null and verified_at=null."
            )
        verified_by = None
        verified_at = None

    return ChannelEntry(
        channel_id=channel_id,
        route_kind=route_kind,
        confidential_from_employer=confidential,
        name=name,
        service_summary=service_summary,
        contacts=contacts,
        availability=availability,
        verified=verified,
        verified_by=verified_by,
        verified_at=verified_at,
        expires_at=expires_at,
    )


def validate_company_config_dict(raw_data: Any) -> CompanyConfig:
    """Validate parsed company configuration dictionary against schema v1.0 (fail fast)."""
    root = _check_object_keys(
        raw_data,
        context="root",
        required_keys=_ROOT_REQUIRED_KEYS,
        allowed_keys=_ROOT_REQUIRED_KEYS,
    )

    schema_version = root["schema_version"]
    if not isinstance(schema_version, str) or schema_version != SCHEMA_VERSION:
        raise CompanyConfigError(
            f"Unsupported schema_version {schema_version!r}. Expected exact literal '1.0'."
        )

    company_id = _validate_slug(root["company_id"], field_label="company_id")
    company_name = _validate_non_empty_str(
        root["company_name"],
        field_label="company_name",
        max_len=120,
    )

    languages_raw = root["languages"]
    if (
        not isinstance(languages_raw, list)
        or not (1 <= len(languages_raw) <= 2)
        or any(not isinstance(lang, str) for lang in languages_raw)
    ):
        raise CompanyConfigError(
            "Field 'languages' must be a list of 1..2 locale strings from ['pt-PT', 'en']."
        )
    if len(set(languages_raw)) != len(languages_raw):
        raise CompanyConfigError("Field 'languages' must not contain duplicate entries.")
    for lang in languages_raw:
        if lang not in ALLOWED_LANGUAGES:
            raise CompanyConfigError(
                f"Unsupported language {lang!r} in 'languages'. Allowed values: ['pt-PT', 'en']."
            )
    if "pt-PT" not in languages_raw:
        raise CompanyConfigError("Field 'languages' must include 'pt-PT'.")

    channels_raw = root["channels"]
    if not isinstance(channels_raw, list) or len(channels_raw) > 20:
        raise CompanyConfigError("Field 'channels' must be a list of 0..20 channel objects.")

    require_en = "en" in languages_raw
    validated_channels: list[ChannelEntry] = []
    seen_ids: set[str] = set()
    for idx, ch_raw in enumerate(channels_raw):
        entry = _validate_channel(ch_raw, index=idx, require_en=require_en)
        if entry.channel_id in seen_ids:
            raise CompanyConfigError(
                f"Duplicate channel_id '{entry.channel_id}' in 'channels'."
            )
        seen_ids.add(entry.channel_id)
        validated_channels.append(entry)

    return CompanyConfig(
        schema_version=schema_version,
        company_id=company_id,
        company_name=company_name,
        languages=tuple(languages_raw),
        channels=tuple(validated_channels),
    )


def resolve_company_config_path(specifier: Union[str, Path]) -> Path:
    """Resolve a company ID slug (e.g. 'empresa-exemplo-grande') or JSON file path."""
    if isinstance(specifier, Path):
        candidate = specifier
    else:
        cleaned = str(specifier).strip()
        if not cleaned:
            raise CompanyConfigError("Company configuration specifier must not be empty.")
        if _SLUG_RE.match(cleaned) and not cleaned.endswith(".json"):
            builtin_path = COMPANIES_DIR / f"{cleaned}.json"
            if builtin_path.is_file():
                return builtin_path
        candidate = Path(cleaned)

    if candidate.is_file():
        return candidate

    repo_relative = Path(__file__).resolve().parent.parent / candidate
    if repo_relative.is_file():
        return repo_relative

    raise CompanyConfigError(
        f"Company configuration '{specifier}' was not found as a built-in company ID or JSON file."
    )


def load_company_config(specifier: Union[str, Path]) -> CompanyConfig:
    """Load and fail-fast validate a client company configuration file."""
    path = resolve_company_config_path(specifier)
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CompanyConfigError(
            f"Unable to read company configuration file '{path.name}'."
        ) from exc

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise CompanyConfigError(
            f"Invalid JSON in company configuration file '{path.name}': line {exc.lineno}, column {exc.colno}."
        ) from exc

    return validate_company_config_dict(parsed)


def load_active_company_config(config: Optional[Config]) -> Optional[CompanyConfig]:
    """Load active company configuration from Config if COMPANY_CONFIG is set; otherwise return None."""
    if config is None or not config.company_config:
        return None
    return load_company_config(config.company_config)


def resolve_company_channels(
    company_config: Optional[CompanyConfig],
    *,
    reference_date: Optional[date] = None,
    locale: str = "pt-PT",
) -> dict[str, Any]:
    """Resolve verified, non-expired company channels plus immutable project-owned routes for display."""
    if company_config is None:
        return {
            "enabled": False,
            "button_label": PERSISTENT_COMPANY_BUTTON_LABEL,
            "close_label": CLOSE_COMPANY_PANEL_LABEL,
            "company_id": None,
            "company_name": None,
            "privacy_notice": None,
            "groups": None,
            "external_authorities": [],
            "crisis_resources": [],
        }

    ref_date = (
        datetime.now(timezone.utc).date() if reference_date is None else reference_date
    )

    grouped: dict[str, list[ChannelEntry]] = {
        ROUTE_KIND_SUPPORT: [],
        ROUTE_KIND_HR: [],
        ROUTE_KIND_REPORTING: [],
    }
    for channel in company_config.channels:
        if channel.is_active_on(ref_date):
            grouped[channel.route_kind].append(channel)

    active_support = grouped[ROUTE_KIND_SUPPORT]
    active_hr = grouped[ROUTE_KIND_HR]
    active_reporting = grouped[ROUTE_KIND_REPORTING]
    all_support_confidential = len(active_support) > 0 and all(
        ch.confidential_from_employer for ch in active_support
    )
    support_explanation = (
        SUPPORT_EXPLANATION_TEXT if all_support_confidential else SUPPORT_EXPLANATION_PREFIX
    )
    reporting_explanation = (
        REPORTING_EXPLANATION_TEXT
        if len(active_reporting) > 0
        else REPORTING_NO_INTERNAL_EXPLANATION_TEXT
    )

    def _serialize_channel(ch: ChannelEntry, include_per_channel_confidentiality: bool) -> dict[str, Any]:
        confidentiality_note = (
            SUPPORT_CONFIDENTIALITY_SENTENCE
            if (include_per_channel_confidentiality and ch.confidential_from_employer)
            else None
        )
        return {
            "channel_id": ch.channel_id,
            "route_kind": ch.route_kind,
            "confidential_from_employer": ch.confidential_from_employer,
            "name": ch.name.for_locale(locale),
            "service_summary": ch.service_summary.for_locale(locale),
            "availability": ch.availability.for_locale(locale),
            "contacts": ch.contacts.to_dict(),
            "confidentiality_note": confidentiality_note,
        }

    external_authorities = get_project_owned_external_authorities()
    crisis_resources = get_project_owned_crisis_resources()

    groups: dict[str, Any] = {}
    if active_support:
        groups[ROUTE_KIND_SUPPORT] = {
            "route_kind": ROUTE_KIND_SUPPORT,
            "explanation": support_explanation,
            "channels": [
                _serialize_channel(ch, include_per_channel_confidentiality=True)
                for ch in active_support
            ],
        }
    if active_hr:
        groups[ROUTE_KIND_HR] = {
            "route_kind": ROUTE_KIND_HR,
            "is_default": False,
            "explanation": HR_EXPLANATION_TEXT,
            "channels": [
                _serialize_channel(ch, include_per_channel_confidentiality=False)
                for ch in active_hr
            ],
        }
    groups[ROUTE_KIND_REPORTING] = {
        "route_kind": ROUTE_KIND_REPORTING,
        "explanation": reporting_explanation,
        "channels": [
            _serialize_channel(ch, include_per_channel_confidentiality=False)
            for ch in active_reporting
        ],
        "external_authorities": deepcopy(external_authorities),
    }

    return {
        "enabled": True,
        "button_label": PERSISTENT_COMPANY_BUTTON_LABEL,
        "close_label": CLOSE_COMPANY_PANEL_LABEL,
        "company_id": company_config.company_id,
        "company_name": company_config.company_name,
        "privacy_notice": COMPANY_PRIVACY_NOTICE,
        "groups": groups,
        "external_authorities": external_authorities,
        "crisis_resources": crisis_resources,
    }
