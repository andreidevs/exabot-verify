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
    # High-success public universities
    '3499': {
        'id': 3499,
        'idExtended': '3499',
        'name': 'University of California, Los Angeles',
        'city': 'Los Angeles',
        'state': 'CA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'ucla.edu',
        'weight': 98,
    },
    '2548': {
        'id': 2548,
        'idExtended': '2548',
        'name': 'University of Florida',
        'city': 'Gainesville',
        'state': 'FL',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'ufl.edu',
        'weight': 95,
    },
    '2552': {
        'id': 2552,
        'idExtended': '2552',
        'name': 'The Ohio State University',
        'city': 'Columbus',
        'state': 'OH',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'osu.edu',
        'weight': 94,
    },
    '2576': {
        'id': 2576,
        'idExtended': '2576',
        'name': 'Purdue University',
        'city': 'West Lafayette',
        'state': 'IN',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'purdue.edu',
        'weight': 93,
    },
    '2530': {
        'id': 2530,
        'idExtended': '2530',
        'name': 'University of Arizona',
        'city': 'Tucson',
        'state': 'AZ',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'arizona.edu',
        'weight': 92,
    },
    '2544': {
        'id': 2544,
        'idExtended': '2544',
        'name': 'University of Illinois Urbana-Champaign',
        'city': 'Champaign',
        'state': 'IL',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'illinois.edu',
        'weight': 91,
    },
    '2546': {
        'id': 2546,
        'idExtended': '2546',
        'name': 'Michigan State University',
        'city': 'East Lansing',
        'state': 'MI',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'msu.edu',
        'weight': 90,
    },
    '2550': {
        'id': 2550,
        'idExtended': '2550',
        'name': 'University of Michigan',
        'city': 'Ann Arbor',
        'state': 'MI',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'umich.edu',
        'weight': 88,
    },
    '2560': {
        'id': 2560,
        'idExtended': '2560',
        'name': 'University of Texas at Austin',
        'city': 'Austin',
        'state': 'TX',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'utexas.edu',
        'weight': 87,
    },
    # Online / high-volume friendly
    '1224': {
        'id': 1224,
        'idExtended': '1224',
        'name': 'Liberty University',
        'city': 'Lynchburg',
        'state': 'VA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'liberty.edu',
        'weight': 85,
    },
    '8326': {
        'id': 8326,
        'idExtended': '8326',
        'name': 'Southern New Hampshire University',
        'city': 'Manchester',
        'state': 'NH',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'snhu.edu',
        'weight': 84,
    },
    '5069': {
        'id': 5069,
        'idExtended': '5069',
        'name': 'Grand Canyon University',
        'city': 'Phoenix',
        'state': 'AZ',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'gcu.edu',
        'weight': 83,
    },
    '14216': {
        'id': 14216,
        'idExtended': '14216',
        'name': 'Utah Valley University',
        'city': 'Orem',
        'state': 'UT',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'uvu.edu',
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
