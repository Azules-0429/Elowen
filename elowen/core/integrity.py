
import hashlib

from pathlib import Path

from elowen.config import CHUNK_SIZE


def calculate_hashes(file_path: Path) -> dict[str, str]:
    path = Path(file_path)

    if not path.is_file():
        raise FileNotFoundError(
            f"No se encontró la evidencia: {path}"
        )

    algorithms = {
        "md5": hashlib.md5(usedforsecurity=False),
        "sha1": hashlib.sha1(usedforsecurity=False),
        "sha256": hashlib.sha256(),
    }

    with path.open("rb") as evidence:
        while chunk := evidence.read(CHUNK_SIZE):
            for algorithm in algorithms.values():
                algorithm.update(chunk)

    return {
        name: algorithm.hexdigest()
        for name, algorithm in algorithms.items()
    }


def verify_integrity(
    file_path: Path,
    expected_hashes: dict[str, str]
) -> dict:

    required = {"md5", "sha1", "sha256"}

    if not required.issubset(expected_hashes):
        raise ValueError(
            "Se requieren los tres hashes de referencia."
        )

    calculated = calculate_hashes(file_path)

    comparison = {
        algorithm: (
            calculated[algorithm].lower()
            == expected_hashes[algorithm].lower()
        )
        for algorithm in required
    }

    return {
        "verified": all(comparison.values()),
        "calculated": calculated,
        "comparison": comparison,
    }
