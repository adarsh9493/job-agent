"""Render and verify every job folder that has a `tailoring.json`.

    python scripts/tailoring/build_all.py                  # every job in job_search/current
    python scripts/tailoring/build_all.py <job key> ...    # specific jobs (current or archive)

Each job's configuration is read from `<job folder>/tailoring.json`; the shared master-derived
content comes from `my_profile/secrets/resume/tailoring-base.json`. Nothing is invented: `gen.py`
renders only the content in those two files.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(os.path.dirname(HERE), "runtime")
for entry in (HERE, RUNTIME_DIR):
    if entry not in sys.path:
        sys.path.insert(0, entry)
import gen  # noqa: E402  (sibling module)
import cli_privacy  # noqa: E402
from file_ops import publish_file  # noqa: E402


RENDER = os.path.join(HERE, "render_pdf.py")
VERIFY = os.path.join(HERE, "verify_pdf.py")


@cli_privacy.redact_io
def main():
    apps = gen.CURRENT_APPS_DIR
    targets = sys.argv[1:] or gen.job_keys(current_only=True)
    if not targets:
        print(
            "No local tailoring configurations are available. Use the tailoring skill "
            "to build this job from the user's profile and master resume.",
            file=sys.stderr,
        )
        return 2

    configs = []
    for target in targets:
        config = gen.load_job_config(target)
        if config is None:
            print(f"Unknown job config: {target}", file=sys.stderr)
            return 2
        configs.append(config)

    name_parts = gen.profile_identity()["legal_name"].split()
    if len(name_parts) < 2:
        print("Profile legal name must include first and last name", file=sys.stderr)
        return 2
    file_stem = f"{name_parts[0].title()}_{name_parts[-1].title()}"

    for cfg in configs:
        key = cfg["key"]
        # Render into the folder that actually holds this tailoring.json
        # (job_search/current, legacy history/current, archive, …), falling
        # back to the legacy apps root only for configs without a known folder.
        folder = Path(cfg["_job_folder"]) if cfg.get("_job_folder") else apps / cfg["folder"]
        os.makedirs(folder, exist_ok=True)
        rh = Path(gen.TEMP) / f"resume_{key}.html"
        ch = Path(gen.TEMP) / f"cover_{key}.html"
        os.makedirs(gen.TEMP, exist_ok=True)
        rpdf = folder / f"{file_stem}_Resume.pdf"
        cpdf = folder / f"{file_stem}_Cover_Letter.pdf"
        temp_rpdf = Path(gen.TEMP) / f"resume_{key}.pdf"
        temp_cpdf = Path(gen.TEMP) / f"cover_{key}.pdf"

        try:
            rh.write_text(gen.render_resume(cfg), encoding="utf-8")
            ch.write_text(gen.render_cover(cfg), encoding="utf-8")
            for src, dst in ((rh, temp_rpdf), (ch, temp_cpdf)):
                result = subprocess.run(
                    [sys.executable, RENDER, str(src), str(dst)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if result.returncode:
                    print(f"RENDER FAIL {key}: {result.stderr[-500:]}", file=sys.stderr)
                    return result.returncode

            result = subprocess.run(
                [sys.executable, VERIFY, str(temp_rpdf), str(temp_cpdf),
                 "--job-folder", str(folder), "--resume-html", str(rh)],
                capture_output=True,
                text=True,
                check=False,
            )
            print(result.stdout.strip())
            if result.returncode:
                print(result.stderr[-500:], file=sys.stderr)
                return result.returncode
            publish_file(temp_rpdf, rpdf)
            publish_file(temp_cpdf, cpdf)
            # Tailored PDFs live only in the job folder (named by the
            # builder); there is no generated/ mirror copy.
            print("-" * 80)
        finally:
            rh.unlink(missing_ok=True)
            ch.unlink(missing_ok=True)
            temp_rpdf.unlink(missing_ok=True)
            temp_cpdf.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
