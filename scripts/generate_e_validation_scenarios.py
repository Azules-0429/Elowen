"""Command-line entry point for synthetic Block E scenario generation."""

import argparse
import json
from pathlib import Path
import sys

from elowen.utils.e_validation_scenarios import generate_e_validation_scenarios


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate synthetic Elowen Block E ZIP scenarios.")
    parser.add_argument("output_directory", help="New or empty destination outside workspace, datasets and test temp.")
    args = parser.parse_args(argv)
    try:
        result = generate_e_validation_scenarios(Path(args.output_directory))
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
