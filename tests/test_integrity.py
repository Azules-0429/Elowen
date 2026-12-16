
import hashlib
import pytest

from elowen.core.integrity import (
    calculate_hashes,
    verify_integrity,
)


def test_calculate_hashes(tmp_path):
    evidence = tmp_path / "evidence.txt"
    content = b"Elowen forensic evidence"

    evidence.write_bytes(content)

    hashes = calculate_hashes(evidence)

    assert hashes["md5"] == hashlib.md5(content).hexdigest()
    assert hashes["sha1"] == hashlib.sha1(content).hexdigest()
    assert hashes["sha256"] == hashlib.sha256(content).hexdigest()


def test_known_hashes(tmp_path):
    evidence = tmp_path / "known.txt"
    evidence.write_bytes(b"abc")

    hashes = calculate_hashes(evidence)

    assert hashes["md5"] == (
        "900150983cd24fb0d6963f7d28e17f72"
    )

    assert hashes["sha1"] == (
        "a9993e364706816aba3e25717850c26c9cd0d89d"
    )

    assert hashes["sha256"] == (
        "ba7816bf8f01cfea414140de5dae2223"
        "b00361a396177a9cb410ff61f20015ad"
    )


def test_hash_lengths(tmp_path):
    evidence = tmp_path / "length.txt"
    evidence.write_text("Elowen", encoding="utf-8")

    hashes = calculate_hashes(evidence)

    assert len(hashes["md5"]) == 32
    assert len(hashes["sha1"]) == 40
    assert len(hashes["sha256"]) == 64


def test_valid_integrity(tmp_path):
    evidence = tmp_path / "original.txt"
    evidence.write_bytes(b"Original evidence")

    expected = calculate_hashes(evidence)

    result = verify_integrity(evidence, expected)

    assert result["verified"] is True


def test_modified_integrity(tmp_path):
    evidence = tmp_path / "modified.txt"
    evidence.write_bytes(b"Original evidence")

    expected = calculate_hashes(evidence)

    evidence.write_bytes(b"Modified evidence")

    result = verify_integrity(evidence, expected)

    assert result["verified"] is False


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        calculate_hashes(tmp_path / "missing.txt")


def test_incomplete_hash_reference(tmp_path):
    evidence = tmp_path / "test.txt"
    evidence.write_bytes(b"Evidence")

    with pytest.raises(ValueError):
        verify_integrity(
            evidence,
            {"sha256": "invalid"}
        )
