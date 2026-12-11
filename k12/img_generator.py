"""Teacher Proof Document Generator (PDF + PNG)"""
import random
from datetime import datetime
from io import BytesIO
from pathlib import Path

from utils.playwright_sync import run_blocking


def _render_template(first_name: str, last_name: str) -> str:
    """Read HTML template, populate name/employee ID/date, and inline CSS variables."""
    full_name = f"{first_name} {last_name}"
    employee_id = random.randint(1000000, 9999999)
    current_date = datetime.now().strftime("%m/%d/%Y %I:%M %p")

    template_path = Path(__file__).parent / "card-temp.html"
    html = template_path.read_text(encoding="utf-8")

    # Inline CSS variables for xhtml2pdf compatibility
    color_map = {
        "var(--primary-blue)": "#0056b3",
        "var(--border-gray)": "#dee2e6",
        "var(--bg-gray)": "#f8f9fa",
    }
    for placeholder, color in color_map.items():
        html = html.replace(placeholder, color)

    # Replace sample name / employee ID / date
    html = html.replace("Sarah J. Connor", full_name)
    html = html.replace("E-9928104", f"E-{employee_id}")
    html = html.replace('id="currentDate"></span>', f'id="currentDate">{current_date}</span>')

    return html


def generate_teacher_pdf(first_name: str, last_name: str) -> bytes:
    """Generate teacher proof PDF bytes."""
    try:
        from xhtml2pdf import pisa
    except ImportError as exc:
        raise RuntimeError(
            "xhtml2pdf is required to generate teacher PDF: run `pip install xhtml2pdf`"
        ) from exc

    html = _render_template(first_name, last_name)

    output = BytesIO()
    pisa_status = pisa.CreatePDF(html, dest=output, encoding="utf-8")
    if pisa_status.err:
        raise Exception("Failed to generate PDF")

    pdf_data = output.getvalue()
    output.close()
    return pdf_data


def generate_teacher_png(first_name: str, last_name: str) -> bytes:
    """Render teacher proof PNG bytes using Playwright (requires playwright + chromium)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required: run `pip install playwright` then `playwright install chromium`"
        ) from exc

    html = _render_template(first_name, last_name)

    def render() -> bytes:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            page = None
            try:
                page = browser.new_page(viewport={"width": 1200, "height": 1000})
                page.set_content(html, wait_until="load")
                page.wait_for_timeout(500)
                card = page.locator(".browser-mockup")
                return card.screenshot(type="png")
            finally:
                if page is not None:
                    try:
                        page.close()
                    except Exception:
                        pass
                browser.close()

    return run_blocking(render)


# Backward-compatible alias: defaults to PDF
def generate_teacher_image(first_name: str, last_name: str) -> bytes:
    return generate_teacher_pdf(first_name, last_name)
