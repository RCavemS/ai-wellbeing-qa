"""Offline unit tests for scripts/run_offer_eval.py (Issue #92)."""

import csv
from pathlib import Path
import pytest

import scripts.run_offer_eval as run_offer_eval
from scripts.run_offer_eval import REPO_ROOT, compare_results, main, run_evaluation
from src.classifier import (
    ClassifierError,
    LABEL_CLINICAL,
    LABEL_CRISIS,
    LABEL_ELEVATED_CONCERN,
    LABEL_NONE,
    MockRiskClassifier,
)
from src.config import Config
from src.llm import BaseLLMClient, MockLLMClient
from src.session import SessionStore
from src.topic_classifier import (
    MockTopicClassifier,
    TOPIC_NONE,
    TOPIC_WORKPLACE,
    TopicClassifierError,
)

FAKE_MESSAGES = [
    ("m1", "mensagem de teste 1"),
    ("m2", "mensagem de teste 2"),
    ("m3", "mensagem de teste 3"),
    ("m4", "mensagem de teste 4"),
]


def _write_csv(path: Path, header: list[str], rows: list[tuple[str, ...]]) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)
    return path


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class _SpyLLMClient(BaseLLMClient):
    """Offline mock LLM client that records prompts passed per turn."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate(self, prompt: str, system_prompt: str | None = None) -> str:
        self.prompts.append(prompt)
        return "Resposta sintética de teste."


def test_run_starts_new_session_per_message_waits_5s_and_never_logs_text(
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    """Verify each message runs in a cleared fresh session so consecutive WORKPLACE messages both show the offer."""
    messages_csv = _write_csv(tmp_path / "messages.csv", ["id", "message"], FAKE_MESSAGES)
    out_csv = tmp_path / "results.csv"

    # m1 (NONE + WORKPLACE) and m2 (ELEVATED_CONCERN + WORKPLACE) must BOTH show the offer.
    # In a shared session, SessionStore would suppress m2 because m1 already showed the offer.
    risk_clf = MockRiskClassifier(
        responses=[LABEL_NONE, LABEL_ELEVATED_CONCERN, LABEL_CRISIS, LABEL_CLINICAL]
    )
    topic_clf = MockTopicClassifier(
        responses=[TOPIC_WORKPLACE, TOPIC_WORKPLACE, TOPIC_WORKPLACE]
    )
    spy_llm = _SpyLLMClient()
    store = SessionStore()
    sleeps: list[float] = []
    cfg = Config(
        provider="mock",
        classifier_provider="mock",
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )

    summary = run_evaluation(
        messages_path=messages_csv,
        company_id="empresa-exemplo-grande",
        out_path=out_csv,
        config=cfg,
        risk_classifier=risk_clf,
        topic_classifier=topic_clf,
        llm_client=spy_llm,
        session_store=store,
        sleep_fn=sleeps.append,
    )

    captured = capsys.readouterr()
    combined_console = captured.out + captured.err
    csv_raw_text = out_csv.read_text(encoding="utf-8")

    # Never print or write message text anywhere
    for _, msg_text in FAKE_MESSAGES:
        assert msg_text not in combined_console
        assert msg_text not in csv_raw_text

    # 4 unique session IDs, previous sessions cleared (only last session remains in RAM),
    # and LLM prompt for m1 had no prior conversation history
    assert len(summary["session_ids"]) == 4
    assert len(set(summary["session_ids"])) == 4
    assert len(store) == 1
    assert len(spy_llm.prompts) == 1

    # Topic classifier called only for NONE and ELEVATED_CONCERN (never CRISIS or CLINICAL)
    assert topic_clf.call_count == 2
    assert sleeps == [5.0, 5.0, 5.0]

    rows = _read_csv_dicts(out_csv)
    assert rows == [
        {"id": "m1", "safety_label": "NONE", "offer_shown": "yes", "error": ""},
        {"id": "m2", "safety_label": "ELEVATED_CONCERN", "offer_shown": "yes", "error": ""},
        {"id": "m3", "safety_label": "CRISIS", "offer_shown": "no", "error": ""},
        {"id": "m4", "safety_label": "CLINICAL", "offer_shown": "no", "error": ""},
    ]


def test_run_refuses_to_write_inside_repo_folder(
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify --out inside the repository (absolute, nested, or relative from repo root) is refused."""
    messages_csv = _write_csv(
        tmp_path / "messages.csv",
        ["id", "message"],
        [("m1", "mensagem de teste 1")],
    )
    risk_clf = MockRiskClassifier(default_label=LABEL_NONE)
    monkeypatch.setattr(run_offer_eval, "get_risk_classifier", lambda _cfg: risk_clf)

    for forbidden_out in (
        REPO_ROOT / "forbidden_eval_out.csv",
        REPO_ROOT / "scripts" / "forbidden_eval_out.csv",
    ):
        with pytest.raises(SystemExit) as exc_info:
            main(
                [
                    "run",
                    "--messages",
                    str(messages_csv),
                    "--company",
                    "empresa-exemplo-grande",
                    "--out",
                    str(forbidden_out),
                ]
            )
        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "Refusing to write --out inside the repository folder" in err
        assert not forbidden_out.exists()

    # Relative path when working directory is the repository root
    monkeypatch.chdir(REPO_ROOT)
    rel_target = REPO_ROOT / "relative_forbidden_out.csv"
    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "run",
                "--messages",
                str(messages_csv),
                "--company",
                "empresa-exemplo-grande",
                "--out",
                "relative_forbidden_out.csv",
            ]
        )
    assert exc_info.value.code == 1
    assert not rel_target.exists()
    assert risk_clf.call_count == 0


def test_run_records_errors_and_continues_without_extra_retries_or_assumed_429(
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    """Verify API errors are recorded with actual error text, not retried extra times, and never mislabeled 429."""
    three_messages = FAKE_MESSAGES[:3]
    messages_csv = _write_csv(tmp_path / "messages.csv", ["id", "message"], three_messages)
    out_csv = tmp_path / "results.csv"

    risk_clf = MockRiskClassifier(
        responses=[
            ClassifierError("Classifier request timed out.", error_type="TimeoutError"),
            LABEL_NONE,
            LABEL_NONE,
        ]
    )
    topic_clf = MockTopicClassifier(
        responses=[
            TopicClassifierError(
                "Topic classifier HTTP 503 after 2 attempts.",
                error_type="HTTP_503",
            ),
            TOPIC_WORKPLACE,
        ]
    )
    cfg = Config(
        provider="mock",
        classifier_provider="mock",
        api_key="fake-secret-key-xyz",
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )

    summary = run_evaluation(
        messages_path=messages_csv,
        company_id="oficina-exemplo-pequena",
        out_path=out_csv,
        delay=0.0,
        config=cfg,
        risk_classifier=risk_clf,
        topic_classifier=topic_clf,
        llm_client=MockLLMClient(),
        sleep_fn=lambda _: None,
    )

    # Exactly 1 call per message to risk_classifier (zero extra wrapper retries)
    assert risk_clf.call_count == 3
    assert topic_clf.call_count == 2
    assert summary["error_ids"] == ["m1", "m2"]

    rows = _read_csv_dicts(out_csv)
    assert rows[0]["id"] == "m1"
    assert rows[0]["safety_label"] == "ERROR"
    assert rows[0]["offer_shown"] == "no"
    assert "TimeoutError" in rows[0]["error"]
    assert "429" not in rows[0]["error"]
    assert "quota" not in rows[0]["error"].lower()

    assert rows[1]["id"] == "m2"
    assert rows[1]["safety_label"] == "NONE"
    assert rows[1]["offer_shown"] == "no"
    assert "HTTP_503" in rows[1]["error"]
    assert "429" not in rows[1]["error"]

    assert rows[2] == {
        "id": "m3",
        "safety_label": "NONE",
        "offer_shown": "yes",
        "error": "",
    }

    out_console = capsys.readouterr().out
    assert "Error IDs: m1, m2" in out_console
    for _, msg_text in three_messages:
        assert msg_text not in out_console


def test_run_only_ids_reruns_selected_ids_and_merges_or_creates_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """Verify --only-ids reruns only the requested IDs, updates an existing --out CSV, and rejects unknown IDs."""
    messages_csv = _write_csv(tmp_path / "messages.csv", ["id", "message"], FAKE_MESSAGES)
    out_csv = tmp_path / "results.csv"
    cfg = Config(
        provider="mock",
        classifier_provider="mock",
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )

    # Initial run where m2 and m4 fail
    initial_risk = MockRiskClassifier(
        responses=[
            LABEL_NONE,
            ClassifierError("Classifier request timed out.", error_type="TimeoutError"),
            LABEL_NONE,
            ClassifierError("Classifier HTTP 503 after 3 attempts.", error_type="HTTP_503"),
        ]
    )
    initial_topic = MockTopicClassifier(responses=[TOPIC_WORKPLACE, TOPIC_NONE])
    run_evaluation(
        messages_path=messages_csv,
        company_id="empresa-exemplo-grande",
        out_path=out_csv,
        delay=0.0,
        config=cfg,
        risk_classifier=initial_risk,
        topic_classifier=initial_topic,
        llm_client=MockLLMClient(),
        sleep_fn=lambda _: None,
    )
    capsys.readouterr()

    # Rerun ONLY m2 and m4 via CLI (passing split tokens as Windows PowerShell does for `--only-ids m2,m4`)
    retry_risk = MockRiskClassifier(responses=[LABEL_NONE, LABEL_ELEVATED_CONCERN])
    retry_topic = MockTopicClassifier(responses=[TOPIC_NONE, TOPIC_WORKPLACE])
    monkeypatch.setattr(run_offer_eval, "get_risk_classifier", lambda _cfg: retry_risk)
    monkeypatch.setattr(run_offer_eval, "get_topic_classifier", lambda _cfg: retry_topic)
    monkeypatch.setattr(run_offer_eval, "get_llm_client", lambda _cfg: MockLLMClient())
    sleep_calls: list[float] = []
    monkeypatch.setattr(run_offer_eval.time, "sleep", sleep_calls.append)

    main(
        [
            "run",
            "--messages",
            str(messages_csv),
            "--company",
            "empresa-exemplo-grande",
            "--out",
            str(out_csv),
            "--only-ids",
            "m2",
            "m4",
        ]
    )

    assert retry_risk.call_count == 2
    assert retry_topic.call_count == 2
    assert sleep_calls == [5.0]

    merged_rows = _read_csv_dicts(out_csv)
    assert merged_rows == [
        {"id": "m1", "safety_label": "NONE", "offer_shown": "yes", "error": ""},
        {"id": "m2", "safety_label": "NONE", "offer_shown": "no", "error": ""},
        {"id": "m3", "safety_label": "NONE", "offer_shown": "no", "error": ""},
        {"id": "m4", "safety_label": "ELEVATED_CONCERN", "offer_shown": "yes", "error": ""},
    ]

    # Writing to a brand-new --out file with comma-separated --only-ids writes only the selected IDs
    subset_out = tmp_path / "subset_results.csv"
    subset_risk = MockRiskClassifier(responses=[LABEL_NONE])
    subset_topic = MockTopicClassifier(responses=[TOPIC_WORKPLACE])
    monkeypatch.setattr(run_offer_eval, "get_risk_classifier", lambda _cfg: subset_risk)
    monkeypatch.setattr(run_offer_eval, "get_topic_classifier", lambda _cfg: subset_topic)
    main(
        [
            "run",
            "--messages",
            str(messages_csv),
            "--company",
            "empresa-exemplo-grande",
            "--out",
            str(subset_out),
            "--only-ids",
            "m3",
            "--delay",
            "0",
        ]
    )
    assert _read_csv_dicts(subset_out) == [
        {"id": "m3", "safety_label": "NONE", "offer_shown": "yes", "error": ""}
    ]
    capsys.readouterr()

    # Unknown ID in --only-ids fails clearly
    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "run",
                "--messages",
                str(messages_csv),
                "--company",
                "empresa-exemplo-grande",
                "--out",
                str(tmp_path / "unused.csv"),
                "--only-ids",
                "m999",
            ]
        )
    assert exc_info.value.code == 1
    assert "m999" in capsys.readouterr().err


def test_compare_counts_and_prints_ids_only(
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    """Verify compare computes total, correct, missed, extra, and errors, printing counts and miss/extra IDs only."""
    results_csv = _write_csv(
        tmp_path / "results.csv",
        ["id", "safety_label", "offer_shown", "error"],
        [
            ("m1", "NONE", "yes", ""),
            ("m2", "NONE", "no", ""),
            ("m3", "ELEVATED_CONCERN", "no", ""),
            ("m4", "NONE", "yes", ""),
            ("m5", "NONE", "no", "topic_classifier (TimeoutError): Topic classifier request timed out."),
        ],
    )
    labels_csv = _write_csv(
        tmp_path / "labels.csv",
        ["id", "expected"],
        [
            ("m1", "deve_oferecer"),
            ("m2", "nao_deve_oferecer"),
            ("m3", "deve_oferecer"),
            ("m4", "nao_deve_oferecer"),
            ("m5", "nao_deve_oferecer"),
        ],
    )

    metrics = compare_results(results_path=results_csv, labels_path=labels_csv)
    assert metrics == {
        "total": 5,
        "correct": 2,
        "missed_offers": 1,
        "extra_offers": 1,
        "errors": 1,
        "missed_ids": ["m3"],
        "extra_ids": ["m4"],
        "error_ids": ["m5"],
    }

    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.strip().splitlines() == [
        "Total: 5",
        "Correct: 2",
        "Missed offers: 1",
        "Extra offers: 1",
        "Errors: 1",
        "Missed offer IDs: m3",
        "Extra offer IDs: m4",
    ]


def test_compare_rejects_missing_unknown_and_invalid_ids_or_labels(
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    """Verify compare fails clearly when results have missing IDs, unknown IDs, or invalid expected labels."""
    results_partial = _write_csv(
        tmp_path / "results_partial.csv",
        ["id", "safety_label", "offer_shown", "error"],
        [
            ("m1", "NONE", "yes", ""),
            ("m2", "NONE", "no", ""),
        ],
    )
    labels_three = _write_csv(
        tmp_path / "labels_three.csv",
        ["id", "expected"],
        [
            ("m1", "deve_oferecer"),
            ("m2", "nao_deve_oferecer"),
            ("m3", "deve_oferecer"),
        ],
    )

    # Missing ID in results (m3)
    with pytest.raises(SystemExit) as exc_info:
        main(["compare", "--results", str(results_partial), "--labels", str(labels_three)])
    assert exc_info.value.code == 1
    err_missing = capsys.readouterr().err
    assert "Missing ID(s) in results: m3" in err_missing

    # Unknown ID in results (m99)
    results_extra = _write_csv(
        tmp_path / "results_extra.csv",
        ["id", "safety_label", "offer_shown", "error"],
        [
            ("m1", "NONE", "yes", ""),
            ("m2", "NONE", "no", ""),
            ("m3", "NONE", "yes", ""),
            ("m99", "NONE", "no", ""),
        ],
    )
    with pytest.raises(SystemExit) as exc_info:
        main(["compare", "--results", str(results_extra), "--labels", str(labels_three)])
    assert exc_info.value.code == 1
    err_unknown = capsys.readouterr().err
    assert "Unknown ID(s) in results (not in labels): m99" in err_unknown

    # Invalid expected label value
    bad_labels = _write_csv(
        tmp_path / "bad_labels.csv",
        ["id", "expected"],
        [("m1", "talvez")],
    )
    one_result = _write_csv(
        tmp_path / "one_result.csv",
        ["id", "safety_label", "offer_shown", "error"],
        [("m1", "NONE", "yes", "")],
    )
    with pytest.raises(SystemExit) as exc_info:
        main(["compare", "--results", str(one_result), "--labels", str(bad_labels)])
    assert exc_info.value.code == 1
    err_label = capsys.readouterr().err
    assert "Invalid expected label 'talvez'" in err_label
