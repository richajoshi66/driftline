"""The download refuses a changed licence, a changed archive and unexpected paths."""

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import download_olist
import pytest
from download_olist import FILES, DownloadRefusedError, download, main


def _archive(extra: dict[str, bytes] | None = None, drop: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name in sorted(FILES - {drop} if drop else FILES):
            bundle.writestr(name, f"header-of-{name}\n")
        for name, data in (extra or {}).items():
            bundle.writestr(name, data)
    return buffer.getvalue()


def _source(archive: bytes, licence: str = "CC BY-NC-SA 4.0") -> download_olist.Fetch:
    metadata = json.dumps({"licenseName": licence, "title": "t", "ownerName": "o"}).encode()

    def get(url: str) -> bytes:
        return metadata if url == download_olist.VIEW_URL else archive

    return get


@pytest.fixture
def pinned(monkeypatch: pytest.MonkeyPatch) -> bytes:
    """An archive whose hash is the pinned one, for the duration of a test."""
    archive = _archive(extra={"../../outside.csv": b"nope", "notes/readme.txt": b"x"})
    monkeypatch.setattr(download_olist, "SHA256", hashlib.sha256(archive).hexdigest())
    return archive


def test_a_verified_download_writes_the_expected_files_and_a_source_record(
    tmp_path: Path, pinned: bytes
) -> None:
    target = download(tmp_path / "olist", _source(pinned))

    assert {path.name for path in target.iterdir()} == FILES | {"SOURCE.json"}
    record = json.loads((target / "SOURCE.json").read_text(encoding="utf-8"))
    assert record["licence"] == "CC BY-NC-SA 4.0"
    assert record["sha256"] == download_olist.SHA256


def test_nothing_outside_the_expected_names_is_extracted(tmp_path: Path, pinned: bytes) -> None:
    download(tmp_path / "olist", _source(pinned))

    assert not (tmp_path / "outside.csv").exists()
    assert not (tmp_path.parent / "outside.csv").exists()
    assert not (tmp_path / "olist" / "notes").exists()


def test_a_changed_licence_stops_the_download(tmp_path: Path, pinned: bytes) -> None:
    with pytest.raises(DownloadRefusedError, match=re.escape("licence is now 'CC BY 4.0'")):
        download(tmp_path, _source(pinned, licence="CC BY 4.0"))


def test_an_archive_with_another_hash_is_refused(tmp_path: Path) -> None:
    with pytest.raises(DownloadRefusedError, match="SHA-256"):
        download(tmp_path, _source(_archive()))


def test_an_archive_missing_a_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive(drop="olist_orders_dataset.csv")
    monkeypatch.setattr(download_olist, "SHA256", hashlib.sha256(archive).hexdigest())

    with pytest.raises(DownloadRefusedError, match=re.escape("olist_orders_dataset.csv")):
        download(tmp_path, _source(archive))


def test_a_verified_copy_is_not_downloaded_again(tmp_path: Path, pinned: bytes) -> None:
    download(tmp_path, _source(pinned))

    def refuse(url: str) -> bytes:
        raise AssertionError(f"fetched {url}")

    assert download(tmp_path, refuse) == tmp_path


def test_the_command_reports_a_refusal_with_its_own_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(download_olist, "fetch", _source(_archive(), licence="Proprietary"))
    monkeypatch.setattr(
        download_olist,
        "download",
        lambda target, force=False: download(target, download_olist.fetch, force=force),
    )

    assert main(["--target", str(tmp_path)]) == 2
    assert "refused: the dataset's licence is now 'Proprietary'" in capsys.readouterr().err
