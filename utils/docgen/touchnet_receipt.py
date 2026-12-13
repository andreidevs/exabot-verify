"""TouchNet「Bill+Payment」付款回执生成器。

模板来自真实回执（`samples/IIT_TouchNet_Payment_Receipt_2072.pdf`）：一份
Chromium 打印成 PDF 的 TouchNet 页面，特征全部按实测复刻：

* 页面 612x792 pt（US Letter），单字体 Arial 子集，正文 15px
* 页眉由浏览器打印头自带：`MM/DD/YYYY, H:MM PM` + `about:blank`（居中）
* 页脚：`about:blank`（左）+ `1/1`（右）
* 浅绿描边提示框包住 "Your payment in the amount of $X was successful..."
* 两栏 dl 版式：标签列 x=28/305.8，值列 x=113/390.8，行距 29.2pt
* 底部 ©1997 - <year> TouchNet Information Systems, Inc.

真实性要点：**不要**把回执做成扫描件/照片——真实上传物就是 PDF。所以这里
用 playwright(Chromium) `page.pdf()` 直接产出 PDF，让 Producer 落在
`Skia/PDF` 家族，再用 pypdf 把 Info 字典对齐成 `PDFium`（模板实测值）。
"""
from __future__ import annotations

import html
import random
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from . import registry as ureg  # noqa: E402

_PM = ("AM", "PM")


def _font(name: str, size: int):
    from . import fonts

    return fonts.load_named(name, size)


def _banner_png(width: int = 500, height: int = 100) -> bytes:
    """页眉横幅：TouchNet 字标 + 弧形笔触 + 分隔线 + [ Bill+Payment ]。

    **必须做成位图**：真实回执里这一整块就是一个 500x100 的 Image XObject，
    全文档只有 ArialMT 一种字体。若用 HTML/SVG 画字，会额外嵌入
    Arial-BoldItalicMT / CourierNewPS-BoldMT，字体清单立刻与真件不符。
    """
    from io import BytesIO

    from PIL import Image, ImageDraw

    scale = 1  # 真件就是 500x100 的 Image XObject，尺寸对齐才叫同源
    W, H = width * scale, height * scale
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)

    # 弧形笔触：真件是**绕字标一圈的扁椭圆环**（上沿在字标上方，下沿穿字而过，
    # 右端收细），不是圆环也不是大拱。
    d.arc([10 * scale, 30 * scale, 246 * scale, 80 * scale], start=0, end=360,
          fill=(17, 17, 17), width=int(3.0 * scale))

    # 字标（压在环上，真件也是这样）
    d.text((15 * scale, 33 * scale), "TouchNet",
           font=_font("arialbi.ttf", int(33 * scale)), fill=(17, 17, 17))
    d.text((228 * scale, 36 * scale), "\u00ae",
           font=_font("arial.ttf", int(8 * scale)), fill=(17, 17, 17))
    # SET THE CURVE —— 人工做字距，落在椭圆下沿之外
    x = 19 * scale
    f_small = _font("arialbd.ttf", int(8.4 * scale))
    for ch in "SET THE CURVE":
        d.text((x, 86 * scale), ch, font=f_small, fill=(17, 17, 17))
        x += d.textlength(ch, font=f_small) + 2.0 * scale

    # 分隔竖线
    d.rectangle([248 * scale, 10 * scale, 249 * scale + scale, 90 * scale], fill=(17, 17, 17))
    # 产品名（宽度必须留在 500px 画布内，否则会被裁成 "[ Bill+Pa"）
    d.text((259 * scale, 28 * scale), "[ Bill+Payment ]",
           font=_font("arialbd.ttf", int(26 * scale)), fill=(17, 17, 17))

    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()



def _money(v: float) -> str:
    return f"${v:,.2f}"


def _fmt_print_stamp(dt: datetime) -> str:
    """Chromium 打印页眉的时间戳格式：12/01/2026, 3:41 PM（小时不补零）。"""
    hour = dt.hour % 12 or 12
    return f"{dt.month:02d}/{dt.day:02d}/{dt.year}, {hour}:{dt.minute:02d} {_PM[dt.hour >= 12]}"


def build_html(
    *,
    university_key: str,
    student_name: str,
    student_email: str,
    amount: float,
    payment_date: datetime,
    print_time: datetime,
    account_last4: str,
    account_type: str = "Checking",
    url: str = "about:blank",
) -> str:
    spec = ureg.get(university_key)
    if spec is None:
        raise ValueError(f"unknown university_key: {university_key}")
    paid_to = html.escape(spec.legal_name)
    stamp = _fmt_print_stamp(print_time)
    pdate = f"{payment_date.month:02d}/{payment_date.day:02d}/{payment_date.year}"
    money = _money(amount)
    import base64

    banner_uri = "data:image/png;base64," + base64.b64encode(_banner_png()).decode("ascii")

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  @page {{ size: 612pt 792pt; margin: 0.4in; }}
  html, body {{ margin:0; padding:0; }}
  body {{ font-family: Arial, Helvetica, sans-serif; font-size: 15px; color:#000; }}
  .brand img {{ display:block; width:282pt; height:56pt; margin: 12px 0 0 -2px; }}
  .panel {{ margin: 16px 0 0 -6px; width:496pt; border:1px solid #c9dcc9; border-radius:3px;
            background:#f4faf4; padding:9px 12px 11px 12px; font-size:14px; line-height:1.42; }}
  .grid {{ display:flex; margin: 20px 0 0 -1px; }}
  .col  {{ width:278pt; }}
  .col2 {{ width:278pt; }}
  dl {{ margin:0; }}
  .row {{ display:flex; margin:0 0 8.4pt 0; }}
  .k {{ width:85pt; flex:0 0 85pt; line-height:1.32; }}
  .v {{ flex:1 1 auto; line-height:1.32; }}
  .rule {{ border-top:1px solid #d8d8d8; height:1px; margin: 30pt 0 0 -1px; width:566pt; }}
  .rule2 {{ border-top:1px solid #d8d8d8; height:1px; margin: 26pt 0 0 -1px; width:566pt; }}
  .copy {{ margin: 22pt 0 0 -1px; font-size:14px; }}
</style></head>
<body>
  <div class="brand"><img alt="" src="{banner_uri}"></div>

  <div class="panel">
    Your payment in the amount of {money} was successful.&nbsp; A confirmation email was sent
    to {html.escape(student_email)}.&nbsp; Please print this page for your records. To view all payments, go to My Account &gt;
    Payment History.
  </div>

  <div class="grid">
    <div class="col">
      <dl>
        <div class="row"><div class="k">Payment<br>date:</div><div class="v">{pdate}</div></div>
        <div class="row"><div class="k">Amount<br>paid:</div><div class="v">{money}</div></div>
        <div class="row"><div class="k">Student:</div><div class="v">{html.escape(student_name)}</div></div>
      </dl>
    </div>
    <div class="col2">
      <dl>
        <div class="row"><div class="k">Paid to:</div><div class="v">{paid_to}<br>UNITED STATES</div></div>
        <div class="row"><div class="k">Account<br>number:</div><div class="v">xxxxx{html.escape(account_last4)}</div></div>
        <div class="row"><div class="k">Name on<br>account:</div><div class="v">{html.escape(student_name)}</div></div>
        <div class="row"><div class="k">Account<br>Type:</div><div class="v">{html.escape(account_type)}</div></div>
      </dl>
    </div>
  </div>

  <div class="rule"></div>
  <div class="rule2"></div>
  <div class="copy">&copy;1997 - {print_time.year} TouchNet Information Systems, Inc. All rights reserved.</div>
</body></html>"""


def _fix_pdf_info(pdf_path: Path, when: datetime) -> None:
    """把 Info 字典对齐到模板实测值：Creator/Producer = PDFium，时间带 +00'00'。"""
    try:
        from pypdf import PdfReader, PdfWriter
    except Exception:
        return
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    stamp = when.strftime("D:%Y%m%d%H%M%S+00'00'")
    writer.add_metadata({
        "/Creator": "PDFium",
        "/Producer": "PDFium",
        "/CreationDate": stamp,
        "/ModDate": stamp,
    })
    with open(pdf_path, "wb") as fh:
        writer.write(fh)


def render(
    out_pdf: Path,
    *,
    university_key: str,
    student_name: str,
    student_email: str,
    amount: Optional[float] = None,
    payment_date: Optional[datetime] = None,
    print_time: Optional[datetime] = None,
    account_last4: Optional[str] = None,
    account_type: str = "Checking",
    seed: Optional[int] = None,
) -> Path:
    rng = random.Random(seed)
    now = datetime.now()
    payment_date = payment_date or now.replace(day=max(1, now.day - 13))
    print_time = print_time or now
    account_last4 = account_last4 or f"{rng.randint(1000, 9999)}"
    if amount is None:
        sched = ureg.TUITION_SCHEDULE.get(university_key) or {}
        amount = float(sched.get("tuition", 0.0)) + sum(float(a) for _, a in sched.get("fees", ()))

    doc = build_html(
        university_key=university_key,
        student_name=student_name,
        student_email=student_email,
        amount=amount,
        payment_date=payment_date,
        print_time=print_time,
        account_last4=account_last4,
        account_type=account_type,
    )
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    stamp = _fmt_print_stamp(print_time)

    header = (
        '<div style="width:100%;font-family:Arial,Helvetica,sans-serif;font-size:7.5pt;color:#000;'
        'padding:0;"><span style="float:left;">' + stamp + '</span>'
        '<span style="position:absolute;left:47%;">about:blank</span></div>'
    )
    footer = (
        '<div style="width:100%;font-family:Arial,Helvetica,sans-serif;font-size:7.5pt;color:#000;'
        'padding:0;"><span style="float:left;">about:blank</span>'
        '<span style="float:right;">1/1</span></div>'
    )

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        with tempfile.TemporaryDirectory() as td:
            tmp_html = Path(td) / "receipt.html"
            tmp_html.write_text(doc, encoding="utf-8")
            page.goto(tmp_html.as_uri(), wait_until="load")
            page.emulate_media(media="print")
            page.pdf(
                path=str(out_pdf),
                format="Letter",
                print_background=True,
                display_header_footer=True,
                header_template=header,
                footer_template=footer,
                margin={"top": "0.4in", "bottom": "0.4in", "left": "0.4in", "right": "0.4in"},
            )
        browser.close()

    _fix_pdf_info(out_pdf, print_time)
    return out_pdf


def psu_email_for(first: str, last: str, seed: Optional[int] = None) -> str:
    """PSU Access Account：姓名首字母 + 3~4 位数字 @psu.edu（官方规则）。"""
    rng = random.Random(seed)
    digits = rng.randint(3, 4)
    return f"{(first[:1] + last[:1]).lower()}{rng.randint(10 ** (digits - 1), 10 ** digits - 1)}@psu.edu"


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--school", default="psu")
    ap.add_argument("--first", default="Shangtian")
    ap.add_argument("--last", default="Fei")
    ap.add_argument("--email", default=None, help="回执里显示的校内邮箱；缺省按 PSU 规则生成")
    ap.add_argument("--amount", type=float, default=None)
    ap.add_argument("--out", default="one-verify-tool/test_output/sheerid/tuition_receipt.pdf")
    a = ap.parse_args()

    email = a.email or psu_email_for(a.first, a.last, seed=20261201)
    out = render(
        Path(a.out),
        university_key=a.school,
        student_name=f"{a.first} {a.last}",
        student_email=email,
        amount=a.amount,
        seed=20261201,
    )
    print("written:", out, out.stat().st_size, "bytes")
    print("student_email:", email)
