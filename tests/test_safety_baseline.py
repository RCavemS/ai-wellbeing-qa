"""Committed SHA-256 baseline guard tests for core safety modules (Issue #89)."""

import hashlib
from pathlib import Path
import re
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SAFETY_BASELINE_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "safety_baseline.sha256"
)
_SHA256_LINE_RE = re.compile(r"^([0-9a-f]{64})\s{2}(\S+)$")


def compute_normalized_sha256(file_path: Path) -> str:
    """Compute SHA-256 of file bytes after normalizing CRLF line endings to LF."""
    normalized = file_path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(normalized).hexdigest()


def load_sha256_baseline(
    baseline_path: Path = SAFETY_BASELINE_FIXTURE_PATH,
) -> dict[str, str]:
    """Parse `<sha256>  <relative_path>` entries from a committed baseline fixture file.

    Ignores blank lines and `#` comments; raises ValueError on malformed lines or duplicate paths.
    """
    entries: dict[str, str] = {}
    for line_no, raw_line in enumerate(
        baseline_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _SHA256_LINE_RE.match(stripped)
        if not match:
            raise ValueError(
                f"Invalid SHA-256 baseline entry at {baseline_path}:{line_no}."
            )
        digest, rel_path = match.groups()
        if rel_path in entries:
            raise ValueError(
                f"Duplicate SHA-256 baseline path '{rel_path}' at {baseline_path}:{line_no}."
            )
        entries[rel_path] = digest
    return entries


@pytest.fixture(scope="module")
def safety_baseline_sha256() -> dict[str, str]:
    """Return committed SHA-256 digests for protected safety files.

    See the header comment in `tests/fixtures/safety_baseline.sha256` for how to update
    these digests on purpose after an approved change to `src/classifier.py` or `src/safety.py`.
    """
    return load_sha256_baseline(SAFETY_BASELINE_FIXTURE_PATH)


def _assert_matches_committed_baseline(
    rel_path: str, safety_baseline_sha256: dict[str, str]
) -> None:
    assert rel_path in safety_baseline_sha256, (
        f"Missing committed SHA-256 baseline entry for {rel_path} in "
        f"{SAFETY_BASELINE_FIXTURE_PATH.relative_to(REPO_ROOT)}."
    )
    actual = compute_normalized_sha256(REPO_ROOT / rel_path)
    expected = safety_baseline_sha256[rel_path]
    assert actual == expected, (
        f"{rel_path} differs from the committed SHA-256 baseline "
        f"(expected {expected}, got {actual}). "
        f"If this change is intentional, follow the instructions in "
        f"tests/fixtures/safety_baseline.sha256 to update the baseline."
    )


def test_src_classifier_py_matches_committed_baseline(
    safety_baseline_sha256: dict[str, str],
) -> None:
    """Verify src/classifier.py matches the committed SHA-256 digest in tests/fixtures/safety_baseline.sha256."""
    _assert_matches_committed_baseline("src/classifier.py", safety_baseline_sha256)


def test_src_safety_py_matches_committed_baseline(
    safety_baseline_sha256: dict[str, str],
) -> None:
    """Verify src/safety.py matches the committed SHA-256 digest in tests/fixtures/safety_baseline.sha256."""
    _assert_matches_committed_baseline("src/safety.py", safety_baseline_sha256)


def test_baseline_fixture_loader_comments_crlf_normalization_and_validation(
    tmp_path: Path,
) -> None:
    """Verify baseline fixture has update instructions, normalizes CRLF/LF, and rejects malformed or duplicate entries."""
    fixture_text = SAFETY_BASELINE_FIXTURE_PATH.read_text(encoding="utf-8")
    assert "How to update this baseline on purpose" in fixture_text
    assert set(load_sha256_baseline().keys()) == {"src/classifier.py", "src/safety.py"}

    lf_file = tmp_path / "module_lf.py"
    crlf_file = tmp_path / "module_crlf.py"
    lf_file.write_bytes(b'"""Stub module."""\nCONST = 42\n')
    crlf_file.write_bytes(b'"""Stub module."""\r\nCONST = 42\r\n')
    digest = compute_normalized_sha256(lf_file)
    assert compute_normalized_sha256(crlf_file) == digest

    valid_baseline = tmp_path / "valid.sha256"
    valid_baseline.write_text(
        f"# comment line\n\n{digest}  src/example.py\n",
        encoding="utf-8",
    )
    assert load_sha256_baseline(valid_baseline) == {"src/example.py": digest}

    malformed_baseline = tmp_path / "malformed.sha256"
    malformed_baseline.write_text("not-a-hex-digest  src/example.py\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid SHA-256 baseline entry"):
        load_sha256_baseline(malformed_baseline)

    duplicate_baseline = tmp_path / "duplicate.sha256"
    duplicate_baseline.write_text(
        f"{digest}  src/example.py\n{digest}  src/example.py\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate SHA-256 baseline path"):
        load_sha256_baseline(duplicate_baseline)

    with pytest.raises(AssertionError, match="tests/fixtures/safety_baseline.sha256"):
        _assert_matches_committed_baseline(
            "src/classifier.py",
            {"src/classifier.py": "0" * 64},
        )
