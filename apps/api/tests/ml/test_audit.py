"""The audit measures the data and keeps the document's generated tables current."""

import json
from pathlib import Path

import pytest

from driftline.ml import audit
from driftline.ml.paths import raw_dir, repo_root, reports_dir
from driftline.ml.schema import TABLES_BY_NAME
from tests.ml.world import Order, build, write_csvs

TEMPLATE = """# Audit

<!-- generated:columns -->
<!-- /generated:columns -->

<!-- generated:population -->
<!-- /generated:population -->

<!-- generated:evidence -->
old numbers
<!-- /generated:evidence -->
"""


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    data, reports = tmp_path / "data", tmp_path / "reports"
    raw = build(
        [
            Order(
                "on-time",
                "2018-01-02 09:00:00",
                "2018-01-20",
                handed="2018-01-03 09:00:00",
                delivered="2018-01-10 10:00:00",
            ),
            Order(
                "late",
                "2018-01-02 09:00:00",
                "2018-01-20",
                handed="2018-01-03 09:00:00",
                delivered="2018-01-25 10:00:00",
            ),
            Order(
                "lost",
                "2018-01-05 09:00:00",
                "2018-01-22",
                handed="2018-01-06 09:00:00",
                status="shipped",
            ),
        ]
    )
    write_csvs(raw, data)
    reviews = TABLES_BY_NAME["reviews"]
    (data / reviews.file).write_text(
        ",".join(c.name for c in reviews.columns)
        + "\nr1,on-time,5,,,2018-01-11 00:00:00,2018-01-12 00:00:00"
        + "\nr2,late,1,,,2018-01-21 00:00:00,2018-01-22 00:00:00\n",
        encoding="utf-8",
    )
    reports.mkdir()
    (reports / audit.DOCUMENT).write_text(TEMPLATE, encoding="utf-8")
    return data, reports


def test_the_audit_writes_a_profile_and_fills_every_generated_block(
    workspace: tuple[Path, Path],
) -> None:
    data, reports = workspace

    assert audit.main(["--data", str(data), "--reports", str(reports)]) == 0

    profile = json.loads((reports / audit.PROFILE).read_text(encoding="utf-8"))
    ordered = profile["populations"]["ordered"]
    assert ordered["scored"] == 3
    assert ordered["outcomes"] == {"on_time": 1, "late": 1, "not_delivered": 1}
    assert profile["reviews"]["before_delivery"] == 1
    assert profile["reviews"]["late_rate_when_before_delivery"] == 1.0
    document = (reports / audit.DOCUMENT).read_text(encoding="utf-8")
    assert "old numbers" not in document
    assert "| orders | `order_status` | **forbidden** |" in document
    assert "Late (either way): 2, 66.7%." in document


def test_the_check_passes_when_current_and_fails_when_the_document_drifts(
    workspace: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    data, reports = workspace
    audit.main(["--data", str(data), "--reports", str(reports)])

    assert audit.main(["--check", "--reports", str(reports)]) == 0

    document = reports / audit.DOCUMENT
    document.write_text(
        document.read_text(encoding="utf-8").replace("66.7%", "5.0%"), encoding="utf-8"
    )
    assert audit.main(["--check", "--reports", str(reports)]) == 1
    assert "out of date" in capsys.readouterr().err


def test_a_document_missing_a_block_or_with_an_unknown_block_is_an_error() -> None:
    with pytest.raises(KeyError, match="no block for"):
        audit.sync(
            "<!-- generated:columns -->\n<!-- /generated:columns -->",
            {"columns": "x", "other": "y"},
        )
    with pytest.raises(KeyError, match="no renderer"):
        audit.sync("<!-- generated:mystery -->\n<!-- /generated:mystery -->", {})


def test_the_committed_audit_matches_the_registry_and_the_committed_profile() -> None:
    assert audit.main(["--check"]) == 0


def test_default_paths_point_into_the_checkout() -> None:
    root = repo_root()

    assert (root / "apps" / "api" / "pyproject.toml").exists()
    assert raw_dir() == root / "data" / "raw" / "olist"
    assert reports_dir() == root / "ml" / "reports"
