import sys
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME_DIR) not in sys.path:
    sys.path.append(str(_RUNTIME_DIR))
import cli_privacy  # noqa: E402
from playwright.sync_api import sync_playwright


@cli_privacy.redact_io
def main():
    html_path, pdf_path = sys.argv[1], sys.argv[2]
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page()
            pg.goto(Path(html_path).resolve().as_uri())
            pg.pdf(path=pdf_path, format="Letter", print_background=True)
        finally:
            b.close()
    print("rendered", pdf_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
