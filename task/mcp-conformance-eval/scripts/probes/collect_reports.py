"""Extract per-check reports from the conformance probe Job logs."""

from __future__ import annotations

import argparse
import logging
import re
from itertools import chain, pairwise
from pathlib import Path

logger = logging.getLogger(__name__)
_REPORT_MARKER = re.compile(r"===REPORT_JSON:([\w-]+-check\.json)===", re.ASCII)


def collect_reports(log_file: Path, results_dir: Path) -> int:
    """Copy the line following each report marker for the gate to read."""
    count = 0
    with log_file.open(encoding="utf-8", errors="replace") as logs:
        for line, payload in pairwise(chain(logs, ("",))):
            marker = _REPORT_MARKER.fullmatch(line.rstrip("\n"))
            if marker is None:
                continue
            filename = marker.group(1)
            if not payload.strip() or payload.startswith("===REPORT"):
                logger.warning("No JSON after marker for %s", filename)
                continue
            (results_dir / filename).write_text(payload.rstrip("\n") + "\n", encoding="utf-8")
            logger.info("Saved %s", filename)
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-file", type=Path, required=True)
    parser.add_argument("--results-dir", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    count = collect_reports(args.log_file, args.results_dir)
    logger.info("Saved %d report(s) to %s", count, args.results_dir)


if __name__ == "__main__":
    main()
