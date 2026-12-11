"""PNG Student ID / Class Schedule Generator - Penn State LionPATH with variation."""
import random
from datetime import datetime, timedelta
from io import BytesIO

from utils.playwright_sync import run_blocking


def generate_psu_id():
    """Generate a random 9-digit PSU ID."""
    return f"9{random.randint(10000000, 99999999)}"


def generate_psu_email(first_name, last_name):
    """Generate a PSU email address (firstName.lastName + 3-4 digits @psu.edu)."""
    digit_count = random.choice([3, 4])
    digits = ''.join([str(random.randint(0, 9)) for _ in range(digit_count)])
    email = f"{first_name.lower()}.{last_name.lower()}{digits}@psu.edu"
    return email


def _random_term():
    """Return a current or recent term label and date range."""
    now = datetime.now()
    # Prefer current or recent academic terms
    terms = [
        ("Fall 2025", "Aug 25 - Dec 12, 2025"),
        ("Spring 2026", "Jan 12 - May 8, 2026"),
        ("Summer 2025", "May 19 - Aug 8, 2025"),
        ("Fall 2024", "Aug 26 - Dec 13, 2024"),
    ]
    # Bias toward more recent
    return random.choices(terms, weights=[40, 35, 15, 10], k=1)[0]


def _random_courses():
    """Generate a realistic set of courses."""
    pool = [
        ("CMPSC 465", "Data Structures and Algorithms", 3),
        ("MATH 230", "Calculus and Vector Analysis", 4),
        ("CMPSC 473", "Operating Systems Design", 3),
        ("ENGL 202C", "Technical Writing", 3),
        ("STAT 318", "Elementary Probability", 3),
        ("CMPSC 461", "Programming Language Concepts", 3),
        ("MATH 220", "Matrices", 2),
        ("CMPSC 360", "Discrete Mathematics for CS", 3),
        ("IST 210", "Organization of Data", 3),
        ("ECON 102", "Introductory Microeconomic Analysis", 3),
        ("PHYS 211", "General Physics: Mechanics", 4),
        ("CHEM 110", "Chemical Principles I", 3),
        ("CMPSC 442", "Artificial Intelligence", 3),
        ("MATH 251", "Ordinary and Partial Differential Equations", 4),
        ("CMPSC 311", "Introduction to Systems Programming", 3),
    ]
    selected = random.sample(pool, k=random.randint(4, 6))
    rooms = ["Willard", "Thomas", "Westgate", "Boucke", "Osmond", "Henderson", "Sackett", "Walker", "Forum"]
    days_opts = ["MoWeFr", "TuTh", "MoWe", "TuTh", "Mo", "WeFr"]
    times = ["8:00AM", "9:05AM", "10:10AM", "11:15AM", "1:25PM", "2:30PM", "3:35PM"]

    rows = []
    for code, title, units in selected:
        class_nbr = random.randint(10000, 25000)
        days = random.choice(days_opts)
        start = random.choice(times)
        # Simple end time approximation
        room = f"{random.choice(rooms)} {random.randint(100, 400)}"
        rows.append({
            "nbr": class_nbr,
            "code": code,
            "title": title,
            "days": days,
            "time": f"{start} - {start.split(':')[0]}:{int(start.split(':')[1][:2])+50:02d}{start[-2:]}",
            "room": room,
            "units": f"{units:.2f}",
        })
    return rows


def generate_html(first_name, last_name, school_id='2565'):
    """Generate Penn State LionPATH HTML with randomized content."""
    psu_id = generate_psu_id()
    name = f"{first_name} {last_name}"
    term_name, term_dates = _random_term()
    courses = _random_courses()
    majors = [
        'Computer Science (BS)',
        'Software Engineering (BS)',
        'Information Sciences and Technology (BS)',
        'Data Science (BS)',
        'Electrical Engineering (BS)',
        'Mechanical Engineering (BS)',
        'Business Administration (BS)',
        'Psychology (BA)',
        'Biology (BS)',
        'Economics (BA)',
    ]
    major = random.choice(majors)

    # Slight color variation
    blue_variants = ["#1E407C", "#1C3A70", "#203F7E", "#1A3D78"]
    psu_blue = random.choice(blue_variants)

    # Random retrieval timestamp within last few days
    days_ago = random.randint(0, 14)
    hours_ago = random.randint(0, 23)
    retrieved = datetime.now() - timedelta(days=days_ago, hours=hours_ago)
    date_str = retrieved.strftime('%m/%d/%Y, %I:%M:%S %p')

    course_rows = ""
    for c in courses:
        course_rows += f"""
                <tr>
                    <td>{c['nbr']}</td>
                    <td class="course-code">{c['code']}</td>
                    <td class="course-title">{c['title']}</td>
                    <td>{c['days']} {c['time']}</td>
                    <td>{c['room']}</td>
                    <td>{c['units']}</td>
                </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>LionPATH - Student Home</title>
    <style>
        :root {{
            --psu-blue: {psu_blue};
            --psu-light-blue: #96BEE6;
            --bg-gray: #f4f4f4;
            --text-color: #333;
        }}

        body {{
            font-family: "Roboto", "Helvetica Neue", Helvetica, Arial, sans-serif;
            background-color: #e0e0e0;
            margin: 0;
            padding: 20px;
            color: var(--text-color);
            display: flex;
            justify-content: center;
        }}

        .viewport {{
            width: 100%;
            max-width: 1100px;
            background-color: #fff;
            box-shadow: 0 5px 20px rgba(0,0,0,0.15);
            min-height: 800px;
            display: flex;
            flex-direction: column;
        }}

        .header {{
            background-color: var(--psu-blue);
            color: white;
            padding: 0 20px;
            height: 60px;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }}

        .brand {{
            display: flex;
            align-items: center;
            gap: 15px;
        }}

        .psu-logo {{
            font-family: "Georgia", serif;
            font-size: 20px;
            font-weight: bold;
            letter-spacing: 1px;
            border-right: 1px solid rgba(255,255,255,0.3);
            padding-right: 15px;
        }}

        .system-name {{
            font-size: 18px;
            font-weight: 300;
        }}

        .user-menu {{
            font-size: 14px;
            display: flex;
            align-items: center;
            gap: 20px;
        }}

        .nav-bar {{
            background-color: #f8f8f8;
            border-bottom: 1px solid #ddd;
            padding: 10px 20px;
            font-size: 13px;
            color: #666;
            display: flex;
            gap: 20px;
        }}
        .nav-item {{ cursor: pointer; }}
        .nav-item.active {{ color: var(--psu-blue); font-weight: bold; border-bottom: 2px solid var(--psu-blue); padding-bottom: 8px; }}

        .content {{
            padding: 30px;
            flex: 1;
        }}

        .page-header {{
            display: flex;
            justify-content: space-between;
            align-items: flex-end;
            margin-bottom: 20px;
            border-bottom: 1px solid #eee;
            padding-bottom: 10px;
        }}

        .page-title {{
            font-size: 24px;
            color: var(--psu-blue);
            margin: 0;
        }}

        .term-selector {{
            background: #fff;
            border: 1px solid #ccc;
            padding: 5px 10px;
            border-radius: 4px;
            font-size: 14px;
            color: #333;
            font-weight: bold;
        }}

        .student-card {{
            background: #fcfcfc;
            border: 1px solid #e0e0e0;
            padding: 15px;
            margin-bottom: 25px;
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 20px;
            font-size: 13px;
        }}
        .info-label {{ color: #777; font-size: 11px; text-transform: uppercase; margin-bottom: 4px; }}
        .info-val {{ font-weight: bold; color: #333; font-size: 14px; }}
        .status-badge {{
            background-color: #e6fffa; color: #007a5e;
            padding: 4px 8px; border-radius: 4px; font-weight: bold; border: 1px solid #b2f5ea;
        }}

        .schedule-table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 13px;
        }}

        .schedule-table th {{
            text-align: left;
            padding: 12px;
            background-color: #f0f0f0;
            border-bottom: 2px solid #ccc;
            color: #555;
        }}

        .schedule-table td {{
            padding: 15px 12px;
            border-bottom: 1px solid #eee;
        }}

        .course-code {{ font-weight: bold; color: var(--psu-blue); }}
        .course-title {{ font-weight: 500; }}

        @media print {{
            body {{ background: white; padding: 0; }}
            .viewport {{ box-shadow: none; max-width: 100%; min-height: auto; }}
            .nav-bar {{ display: none; }}
            @page {{ margin: 1cm; size: landscape; }}
        }}
    </style>
</head>
<body>

<div class="viewport">
    <div class="header">
        <div class="brand">
            <div class="psu-logo">PennState</div>
            <div class="system-name">LionPATH</div>
        </div>
        <div class="user-menu">
            <span>Welcome, <strong>{name}</strong></span>
            <span>|</span>
            <span>Sign Out</span>
        </div>
    </div>

    <div class="nav-bar">
        <div class="nav-item">Student Home</div>
        <div class="nav-item active">My Class Schedule</div>
        <div class="nav-item">Academics</div>
        <div class="nav-item">Finances</div>
        <div class="nav-item">Campus Life</div>
    </div>

    <div class="content">
        <div class="page-header">
            <h1 class="page-title">My Class Schedule</h1>
            <div class="term-selector">
                Term: <strong>{term_name}</strong> ({term_dates})
            </div>
        </div>

        <div class="student-card">
            <div>
                <div class="info-label">Student Name</div>
                <div class="info-val">{name}</div>
            </div>
            <div>
                <div class="info-label">PSU ID</div>
                <div class="info-val">{psu_id}</div>
            </div>
            <div>
                <div class="info-label">Academic Program</div>
                <div class="info-val">{major}</div>
            </div>
            <div>
                <div class="info-label">Enrollment Status</div>
                <div class="status-badge">Enrolled</div>
            </div>
        </div>

        <div style="margin-bottom: 10px; font-size: 12px; color: #666; text-align: right;">
            Data retrieved: <span>{date_str}</span>
        </div>

        <table class="schedule-table">
            <thead>
                <tr>
                    <th width="10%">Class Nbr</th>
                    <th width="15%">Course</th>
                    <th width="35%">Title</th>
                    <th width="20%">Days & Times</th>
                    <th width="10%">Room</th>
                    <th width="10%">Units</th>
                </tr>
            </thead>
            <tbody>
                {course_rows}
            </tbody>
        </table>

        <div style="margin-top: 50px; border-top: 1px solid #ddd; padding-top: 10px; font-size: 11px; color: #888; text-align: center;">
            &copy; 2025 The Pennsylvania State University. All rights reserved.<br>
            LionPATH is the student information system for Penn State.
        </div>
    </div>
</div>

</body>
</html>
"""

    return html


def generate_image(first_name, last_name, school_id='2565'):
    """Render Penn State LionPATH HTML to PNG bytes using Playwright."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise Exception("Playwright is required: pip install playwright && playwright install chromium")

    def render():
        html_content = generate_html(first_name, last_name, school_id)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                # Slight viewport variation
                vw = random.randint(1150, 1250)
                vh = random.randint(850, 950)
                page = browser.new_page(viewport={'width': vw, 'height': vh})
                page.set_content(html_content, wait_until='load')
                page.wait_for_timeout(random.randint(300, 800))
                return page.screenshot(type='png', full_page=True)
            finally:
                browser.close()

    try:
        return run_blocking(render)
    except Exception as e:
        raise Exception(f"Failed to generate image: {str(e)}")


if __name__ == '__main__':
    import sys
    import io

    if sys.platform == 'win32':
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

    print("Testing PSU image generation...")

    first_name = "John"
    last_name = "Smith"

    print(f"Name: {first_name} {last_name}")
    print(f"PSU ID: {generate_psu_id()}")
    print(f"Email: {generate_psu_email(first_name, last_name)}")

    try:
        img_data = generate_image(first_name, last_name)

        with open('test_psu_card.png', 'wb') as f:
            f.write(img_data)

        print(f"\u2713 Image generated successfully! Size: {len(img_data)} bytes")
        print("\u2713 Saved as test_psu_card.png")

    except Exception as e:
        print(f"\u2717 Error: {e}")
