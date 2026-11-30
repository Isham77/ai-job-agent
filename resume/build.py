"""Resume builder - everything stays in this one folder, the version is in the file name.

  python resume/build.py MAIN                 rebuild <First>_<Last>_Resume_MAIN.pdf from resume_MAIN.html
  python resume/build.py new java-backend     copy resume_MAIN.html -> resume_java-backend.html
  python resume/build.py java-backend         rebuild <First>_<Last>_Resume_java-backend.pdf
  python resume/build.py list                 show all versions

Every build checks: exactly 1 page and no odd characters (ATS-safe).
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def html(name):
    return ROOT / f"resume_{name}.html"


def prefix():
    try:
        import yaml
        p = yaml.safe_load((ROOT.parent / "config" / "profile.yaml").read_text(encoding="utf-8"))
        return f"{p['first_name']}_{p['last_name']}_Resume_".replace(" ", "_")
    except Exception:
        return "Resume_"


def pdf(name):
    return ROOT / f"{prefix()}{name}.pdf"


def build(name):
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader

    src = html(name)
    if not src.exists():
        sys.exit(f"Not found: {src.name}")
    out = pdf(name)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.goto(src.as_uri())
        pg.wait_for_timeout(500)
        pg.pdf(path=str(out), format="A4", prefer_css_page_size=True)
        b.close()
    r = PdfReader(str(out))
    odd = sorted(set(c for c in r.pages[0].extract_text() if ord(c) > 126))
    print(out.name)
    print(f"  pages: {len(r.pages)} {'OK' if len(r.pages) == 1 else '<-- TOO LONG, trim it'}")
    print(f"  ATS-safe characters: {'OK' if not odd else 'PROBLEM ' + ''.join(odd)}")


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
    elif args[0] == "list":
        for f in sorted(ROOT.glob(f"{prefix()}*.pdf")):
            print(f.name)
    elif args[0] == "new":
        if len(args) < 2:
            sys.exit("usage: python resume/build.py new <name>")
        if html(args[1]).exists():
            sys.exit(f"{html(args[1]).name} already exists")
        shutil.copy(html("MAIN"), html(args[1]))
        print(f"Created {html(args[1]).name} from MAIN. Edit it, then: python resume/build.py {args[1]}")
    else:
        build(args[0])


if __name__ == "__main__":
    main()
