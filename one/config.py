# SheerID Verification Configuration

# SheerID API settings
PROGRAM_ID = '67c8c14f5f17a83b745e3f82'
# Can be overridden with SHEERID_PROGRAM_ID_ONE (env) or /setprogram (live, no restart)
SHEERID_BASE_URL = 'https://services.sheerid.com'
MY_SHEERID_URL = 'https://my.sheerid.com'

# File size limit
MAX_FILE_SIZE = 1 * 1024 * 1024  # 1MB

# Schools configuration - mix of high-success US universities
# Weights used by pick_school_id(); higher = more frequent
SCHOOLS = {
    # Penn State campuses (original, still high weight)
    '2565': {
        'id': 2565,
        'idExtended': '2565',
        'name': 'Pennsylvania State University-Main Campus',
        'city': 'University Park',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'psu.edu',
        'latitude': 40.798214,
        'longitude': -77.85991,
        'weight': 100,
    },
    '651379': {
        'id': 651379,
        'idExtended': '651379',
        'name': 'Pennsylvania State University-World Campus',
        'city': 'University Park',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'psu.edu',
        'latitude': 40.832783,
        'longitude': -77.84159,
        'weight': 40,
    },
    # High-success public universities (IDs verified against orgsearch.sheerid.net)
    '3499': {
        'id': 3499,
        'idExtended': '3499',
        'name': 'University of California-Los Angeles',
        'city': 'Los Angeles',
        'state': 'CA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'ucla.edu',
        'latitude': 34.06892,
        'longitude': -118.44518,
        'weight': 98,
    },
    '3530': {
        'id': 3530,
        'idExtended': '3530',
        'name': 'University of Florida',
        'city': 'Gainesville',
        'state': 'FL',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'ufl.edu',
        'latitude': 29.643633,
        'longitude': -82.35493,
        'weight': 95,
    },
    '2449': {
        'id': 2449,
        'idExtended': '2449',
        'name': 'Ohio State University',
        'city': 'Columbus',
        'state': 'OH',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'osu.edu',
        'latitude': 40.01419,
        'longitude': -83.030914,
        'weight': 94,
    },
    '2632': {
        'id': 2632,
        'idExtended': '2632',
        'name': 'Purdue University',
        'city': 'West Lafayette',
        'state': 'IN',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'purdue.edu',
        'latitude': 40.423706,
        'longitude': -86.921196,
        'weight': 93,
    },
    '3337': {
        'id': 3337,
        'idExtended': '3337',
        'name': 'University of Arizona',
        'city': 'Tucson',
        'state': 'AZ',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'arizona.edu',
        'latitude': 32.231884,
        'longitude': -110.95011,
        'weight': 92,
    },
    '3551': {
        'id': 3551,
        'idExtended': '3551',
        'name': 'University of Illinois Urbana-Champaign',
        'city': 'Champaign',
        'state': 'IL',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'illinois.edu',
        'latitude': 40.104717,
        'longitude': -88.22911,
        'weight': 91,
    },
    '2028': {
        'id': 2028,
        'idExtended': '2028',
        'name': 'Michigan State University',
        'city': 'East Lansing',
        'state': 'MI',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'msu.edu',
        'latitude': 42.701847,
        'longitude': -84.48217,
        'weight': 90,
    },
    '3589': {
        'id': 3589,
        'idExtended': '3589',
        'name': 'University of Michigan-Ann Arbor',
        'city': 'Ann Arbor',
        'state': 'MI',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'umich.edu',
        'latitude': 42.27804,
        'longitude': -83.73823,
        'weight': 88,
    },
    '3696': {
        'id': 3696,
        'idExtended': '3696',
        'name': 'The University of Texas at Austin',
        'city': 'Austin',
        'state': 'TX',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'utexas.edu',
        'latitude': 30.284918,
        'longitude': -97.734055,
        'weight': 87,
    },
    # Online / high-volume friendly
    '1804': {
        'id': 1804,
        'idExtended': '1804',
        'name': 'Liberty University',
        'city': 'Lynchburg',
        'state': 'VA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'liberty.edu',
        'latitude': 37.353046,
        'longitude': -79.176956,
        'weight': 85,
    },
    '2974': {
        'id': 2974,
        'idExtended': '2974',
        'name': 'Southern New Hampshire University',
        'city': 'Manchester',
        'state': 'NH',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'snhu.edu',
        'latitude': 43.04077,
        'longitude': -71.453186,
        'weight': 84,
    },
    '1356': {
        'id': 1356,
        'idExtended': '1356',
        'name': 'Grand Canyon University',
        'city': 'Phoenix',
        'state': 'AZ',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'gcu.edu',
        'latitude': 33.510353,
        'longitude': -112.11568,
        'weight': 83,
    },
    '3776': {
        'id': 3776,
        'idExtended': '3776',
        'name': 'Utah Valley University',
        'city': 'Orem',
        'state': 'UT',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'uvu.edu',
        'latitude': 40.27883,
        'longitude': -111.715195,
        'weight': 80,
    },
}

# Default school
DEFAULT_SCHOOL_ID = '2565'


def pick_school_id() -> str:
    """Return the school to submit.

    ``SHEERID_SCHOOL_ID`` wins when set. Otherwise weighted random selection
    from SCHOOLS (higher weight = more frequent).
    """
    import os
    import random

    forced = (os.getenv("SHEERID_SCHOOL_ID") or "").strip()
    if forced in SCHOOLS:
        return forced
    weights = [SCHOOLS[sid].get("weight", 50) for sid in SCHOOLS]
    return random.choices(list(SCHOOLS), weights=weights, k=1)[0]


def referer_url(program_id: str, verification_id: str) -> str:
    """Return the offer URL SheerID reports as the page that sent the form.

    The UTM parameters in ``DEFAULT_UTM_PARAMS`` are part of the real offer
    page URL, so they are kept in the referer.
    """
    from urllib.parse import urlencode

    query = {"verificationId": verification_id, **DEFAULT_UTM_PARAMS}
    return f"{SHEERID_BASE_URL}/verify/{program_id}/?{urlencode(query)}"

# Default UTM tracking parameters
# Automatically appended when missing from the URL
DEFAULT_UTM_PARAMS = {
    'utm_source': 'gemini',
    'utm_medium': 'paid_media',
    'utm_campaign': 'students_pmax_bts-slap'
}

# CAPTCHA settings (for SheerID 2026 update)
# NOTE: the effective values now come from the global .env configuration
# (CAPTCHA_SERVICE / CAPTCHA_API_KEY / CAPSOLVER_API_KEY / SHEERID_CAPTCHA_SITEKEY)
# and can be overridden per platform - see utils/captcha_solver.py
CAPTCHA_SERVICE = ''
CAPTCHA_API_KEY = ''
CAPTCHA_SOLVE_TIMEOUT = 120
SHEERID_CAPTCHA_SITEKEY = ''
SHEERID_CAPTCHA_PAGE_URL = 'https://services.sheerid.com/verify/'
