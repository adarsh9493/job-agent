#!/usr/bin/env python
"""Archive genuinely Applied job folders via the workflow service.

    python scripts/runtime/archive.py            # archive Applied folders
    python scripts/runtime/archive.py --help     # usage only; moves nothing

Archiving is tied exclusively to confirmed Applied evidence (workflow
submitted flag / tracker Applied status) through
``workflow_service.archive_applied_opportunities``. Screenshots, image
files, and filename hints never trigger archiving.
"""

import argparse
import sys
from pathlib import Path

import cli_privacy


@cli_privacy.redact_io
def main(argv=None):
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(argv)

    print("=== Archive confirmed applications ===")
    scripts_dir = str(Path(__file__).resolve().parents[1])
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from services import workflow_service as wf  # noqa: PLC0415

    result = wf.archive_applied_opportunities()
    moved = result.get("moved") or []
    conflicts = result.get("conflicts") or []
    left = result.get("left") or []
    for record in moved:
        print(f"  archived -> archive/: {record.get('name')} (via workflow Applied evidence)")
    for record in conflicts:
        print(f"  SKIPPED (already in archive/): {record.get('name')}")
    for name in left:
        print(f"  left in current/ (not applied): {name}")
    print(f"  moved: {len(moved)} | left: {len(left)} | conflicts: {len(conflicts)}")
    return 0


if __name__ == "__main__":
    sys.exit(cli_privacy.run_safely(main))
