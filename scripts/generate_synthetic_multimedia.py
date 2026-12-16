"""Generate the deterministic synthetic Elowen multimedia export outside project data paths."""

import argparse
import json
from pathlib import Path


def _validate_manual_output(output_dir):
    target = Path(output_dir).expanduser().resolve()
    project = Path(__file__).resolve().parents[1]
    for relative in (".pytest-tmp", "workspace", "datasets"):
        blocked = (project / relative).resolve()
        try: target.relative_to(blocked)
        except ValueError: continue
        raise ValueError("Elige una carpeta fuera de .pytest-tmp, workspace y datasets.")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", help="carpeta nueva o vacía, por ejemplo la carpeta de documentos del usuario")
    args = parser.parse_args()
    try:
        target = _validate_manual_output(args.output_dir)
        # Keep --help independent from PyAV, NumPy, Pillow and generator modules.
        from elowen.utils.synthetic_multimedia import generate_multimedia_scenario

        result = generate_multimedia_scenario(target)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"output_directory": str(target), "archive": result["archive"],
        "synthetic_only": result["synthetic_only"], "fixture_count": len(result["fixtures"])},
        ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
