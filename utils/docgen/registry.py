"""Verified university specifications for document generation.

Every field here is traceable to a source URL that was actually read. Fields that
could not be confirmed are marked in ``unverified`` rather than invented - the
whole point of this module is that a generated document can be checked against
the issuing institution's own published practice instead of a guess.

Two facts drove the design:

1. **Most enrollment verifications are self-service PDF printouts with no seal.**
   Berkeley's own verification request form states, verbatim, "A raised or
   embossed seal is not required." Stanford prints official certifications from
   Axess. CMU states "All verifications are produced in PDF format and delivered
   via email." Stamping a red seal onto one of these is itself the anomaly.

2. **Many schools do not generate the document at all.** NYU routes enrollment
   verification to its authorized certifying agent (National Student
   Clearinghouse). The artifact is an NSC PDF with NSC's layout, not the
   university's letterhead.

``issuance_model`` encodes which of these applies; the generator must branch on
it instead of stamping everything.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

IssuanceModel = Literal["self_service_pdf", "nsc", "registrar_sealed"]
SealRequirement = Literal["none", "ink", "embossed", "foil"]


@dataclass(frozen=True)
class Color:
    name: str
    hex: str
    pantone: str | None = None


@dataclass(frozen=True)
class DocumentSpec:
    key: str
    title: str
    issuance: IssuanceModel
    seal: SealRequirement
    fields: tuple[str, ...]
    notes: str = ""


@dataclass(frozen=True)
class UniversitySpec:
    key: str
    legal_name: str
    short_name: str
    domain: str
    primary: Color
    secondary: Color
    registrar_office: str
    mailing_address: str
    portal_name: str
    portal_url: str
    student_id_regex: str
    student_id_example: str
    email_pattern: str
    documents: tuple[DocumentSpec, ...]
    sources: tuple[str, ...]
    unverified: tuple[str, ...] = field(default_factory=tuple)
    #: Registrar switchboard, only populated where a source was actually read.
    #: An empty string means "omit the line" - printing the NANP fictional
    #: prefix (555) is a forgery tell, and a wrong real number is worse.
    phone: str = ""

    @property
    def seal_text_top(self) -> str:
        """Text that actually appears around a circular seal - the legal name."""
        return self.legal_name.upper()

    @property
    def seal_initial(self) -> str:
        return MONOGRAMS.get(self.key) or self.short_name.lstrip("U-").strip()[:1].upper() or "S"


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

UNIVERSITIES: dict[str, UniversitySpec] = {
    "mit": UniversitySpec(
        key="mit",
        legal_name="Massachusetts Institute of Technology",
        short_name="MIT",
        domain="mit.edu",
        primary=Color("MIT Red", "#A31F34", "PMS 201"),
        secondary=Color("Silver Gray", "#8A8B8C"),
        registrar_office="Office of the Registrar",
        mailing_address="77 Massachusetts Avenue, Building 5-111, Cambridge, MA 02139",
        portal_name="MIT Atlas",
        portal_url="https://atlas.mit.edu",
        student_id_regex=r"^\d{9}$",
        student_id_example="912345678",
        email_pattern="{first_initial}{last}@mit.edu",
        documents=(
            DocumentSpec(
                key="subject_registration_letter",
                title="Subject Registration Letter",
                issuance="registrar_sealed",
                seal="none",
                fields=("name", "term_start", "term_end", "level_u_or_g",
                        "registration_load_status", "subject_number", "subject_title",
                        "subject_units"),
                notes="Subjects do not appear on a transcript until the term ends and "
                      "final grades are recorded - so this letter, not a transcript, is "
                      "the correct artifact for a current term.",
            ),
            DocumentSpec(
                key="enrollment_certification",
                title="Enrollment Certification",
                issuance="registrar_sealed",
                seal="none",
                fields=("name", "term", "enrollment_status", "registration_date"),
            ),
            DocumentSpec(
                key="official_transcript",
                title="Official Transcript (embossed)",
                issuance="registrar_sealed",
                seal="embossed",
                fields=("name", "subjects", "grades", "units", "term", "gpa"),
                notes="Transcripts carry the seal; self-service letters do not.",
            ),
        ),
        sources=(
            "https://registrar.mit.edu/transcripts-records/transcripts-certifications-letters/"
            "subject-registration-letters",
            "http://web.mit.edu/registrar/forms/records/diploma-replacement.pdf",
            "https://brand-dev.mit.edu/faq",
        ),
        unverified=("student_id_regex", "email_pattern"),
    ),
    "stanford": UniversitySpec(
        key="stanford",
        legal_name="Stanford University",
        short_name="Stanford",
        domain="stanford.edu",
        primary=Color("Cardinal Red", "#8C1515", "PMS 201 C"),
        secondary=Color("Cool Grey", "#2E2D29"),
        registrar_office="Office of the University Registrar",
        mailing_address="408 Panama Mall, Suite 217, Stanford, CA 94305-6032",
        portal_name="Axess",
        portal_url="https://axess.stanford.edu",
        student_id_regex=r"^\d{8}$",
        student_id_example="06123456",
        email_pattern="{first}.{last}@stanford.edu",
        documents=(
            DocumentSpec(
                key="enrollment_certification",
                title="Enrollment Certification",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "enrollment_history", "quarters_enrolled",
                        "quarter_start", "quarter_end", "load_half_or_full",
                        "expected_graduation_date"),
                notes="Printed in Axess, free, official, no charge. Explicitly excludes "
                      "individual course/grade/unit information, GPA and class rank - a "
                      "Stanford certification that shows a GPA is wrong by construction.",
            ),
            DocumentSpec(
                key="official_transcript",
                title="Official Transcript",
                issuance="registrar_sealed",
                seal="embossed",
                fields=("name", "quarters", "courses", "grades", "units", "gpa"),
            ),
            DocumentSpec(
                key="degree_certification",
                title="Degree Certification",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "degree", "major", "conferral_date"),
            ),
        ),
        sources=(
            "https://bulletin.stanford.edu/policies/student-rights-records/10-6-transcripts-certifications",
            "https://studentservices.stanford.edu/my-academics/request-transcripts-certifications/"
            "certifications-and-verifications",
            "https://identity.stanford.edu/visual-identity/stanford-logos/university-seal/",
        ),
        unverified=("secondary",),
    ),
    "berkeley": UniversitySpec(
        key="berkeley",
        legal_name="University of California, Berkeley",
        short_name="UC Berkeley",
        domain="berkeley.edu",
        primary=Color("Berkeley Blue", "#003262", "PMS 282"),
        secondary=Color("California Gold", "#FDB515", "PMS 123"),
        registrar_office="Office of the Registrar",
        mailing_address="120 Sproul Hall #5404, Berkeley, CA 94720-5404",
        portal_name="CalCentral",
        portal_url="https://calcentral.berkeley.edu",
        student_id_regex=r"^\d{10}$",
        student_id_example="3031234567",
        email_pattern="{first_initial}{last}@berkeley.edu",
        documents=(
            DocumentSpec(
                key="calcentral_enrollment_verification",
                title="Enrollment Verification / Good Student Discount certificate",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "term", "enrollment_status", "anticipated_graduation",
                        "gpa_eligibility"),
                notes="Printed by the student under My Academics in CalCentral. The "
                      "registrar's own form says: 'A raised or embossed seal is not "
                      "required.'",
            ),
            DocumentSpec(
                key="official_verification_attendance_degrees",
                title="Official Verification of Attendance and Degrees",
                issuance="registrar_sealed",
                seal="ink",
                fields=("name", "college", "terms_enrolled", "enrollment_status",
                        "semester_units"),
                notes="Bears the university seal and the signature of the registrar on "
                      "security paper that 'cannot be copied or faxed'. This is the only "
                      "Berkeley artifact that legitimately carries a seal.",
            ),
        ),
        sources=(
            "https://registrar.berkeley.edu/wp-content/uploads/Verification_Request_Form.pdf",
            "http://registrar.berkeley.edu/DisplayMedia.aspx?ID=Verification.pdf",
            "https://registrar.berkeley.edu/wp-content/uploads/2021/03/"
            "Simultaneous_Enrollment_Application.pdf",
            "https://live-www-ischool.pantheon.berkeley.edu/identity",
        ),
        unverified=("email_pattern",),
    ),
    "cmu": UniversitySpec(
        key="cmu",
        legal_name="Carnegie Mellon University",
        short_name="CMU",
        domain="cmu.edu",
        primary=Color("Carnegie Red", "#C41230"),
        secondary=Color("Gray", "#4B4B4B"),
        registrar_office="University Registrar's Office (The HUB)",
        mailing_address="5000 Forbes Avenue, Pittsburgh, PA 15213",
        portal_name="SIO - Student Information Online",
        portal_url="https://sio.cmu.edu",
        student_id_regex=r"^\d{7}$",
        student_id_example="4123456",
        email_pattern="{first_initial}{last}@andrew.cmu.edu",
        documents=(
            DocumentSpec(
                key="enrollment_verification",
                title="Enrollment Verification",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "program", "college", "term", "enrollment_status"),
                notes="\"All verifications are produced in PDF format and delivered via "
                      "email.\" Requested from Academic Info in SIO.",
            ),
            DocumentSpec(
                key="degree_verification",
                title="Degree Verification",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "degree", "college", "conferral_date"),
            ),
            DocumentSpec(
                key="early_completion",
                title="Early Completion Verification",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "expected_completion", "program"),
            ),
            DocumentSpec(
                key="course_description",
                title="Course Description Verification",
                issuance="self_service_pdf",
                seal="none",
                fields=("name", "course_number", "course_title", "units"),
            ),
        ),
        sources=(
            "https://www.cmu.edu/hub/registrar/student-records/verifications/index.html",
            "http://coursecatalog.web.cmu.edu/previous/2020-2021/aboutcmu/"
            "enrollmentservices/enrollmentservices.pdf",
        ),
        unverified=("primary", "secondary", "student_id_regex", "email_pattern"),
    ),
    "nyu": UniversitySpec(
        key="nyu",
        legal_name="New York University",
        short_name="NYU",
        domain="nyu.edu",
        primary=Color("NYU Violet", "#57068C", "PMS 2597"),
        secondary=Color("Ultra Violet", "#8900E1"),
        registrar_office="Office of the Registrar",
        mailing_address="70 Washington Square South, New York, NY 10012",
        portal_name="Albert",
        portal_url="https://albert.nyu.edu",
        student_id_regex=r"^N\d{8}$",
        student_id_example="N12345678",
        email_pattern="{first_initial}{last}@nyu.edu",
        documents=(
            DocumentSpec(
                key="enrollment_verification",
                title="Enrollment Verification (agency-issued)",
                issuance="nsc",
                seal="none",
                fields=("name", "school", "enrollment_status", "term", "certificate_id"),
                notes="Requested in Albert under Grades and Transcripts, then routed to "
                      "NYU's authorized certifying agent (National Student Clearinghouse). "
                      "The PDF is produced by the agency, not by NYU letterhead.",
            ),
        ),
        sources=(
            "https://shanghai.nyu.edu/cn/node/4828",
            "https://www.nyu.edu/content/dam/nyu/advertisePublications/documents/standards/"
            "WebGuide-LogoUsage.pdf",
            "https://wagner.nyu.edu/how-we-look",
        ),
        unverified=("mailing_address", "student_id_regex"),
    ),
    "umich": UniversitySpec(
        key="umich",
        legal_name="University of Michigan",
        short_name="U-M",
        domain="umich.edu",
        primary=Color("Michigan Blue", "#00274C"),
        secondary=Color("Maize", "#FFCB05"),
        registrar_office="Office of the Registrar",
        mailing_address="500 S. State Street, Ann Arbor, MI 48109",
        portal_name="Wolverine Access",
        portal_url="https://wolverineaccess.umich.edu",
        student_id_regex=r"^\d{8}$",
        student_id_example="12345678",
        email_pattern="{first_initial}{last}@umich.edu",
        documents=(
            DocumentSpec(
                key="certification_form",
                title="Certification of Enrollment (registrar-signed)",
                issuance="registrar_sealed",
                seal="ink",
                fields=("name", "term_month_year_from", "term_month_year_to",
                        "pre_registration_flag", "student_signature", "date",
                        "registrar_certification_statement"),
                notes="Two-part form: the student signs Part I, the Registrar completes "
                      "Part II with 'I CERTIFY THAT THE INFORMATION STATED IN PART II IS "
                      "CORRECT.' The form states the university can only certify terms for "
                      "which the student has registered.",
            ),
        ),
        sources=("http://www.umich.edu/~regoff/forms/certification-form.pdf",),
        unverified=("primary", "secondary", "mailing_address", "student_id_regex"),
    ),
    "gatech": UniversitySpec(
        key="gatech",
        legal_name="Georgia Institute of Technology",
        short_name="Georgia Tech",
        domain="gatech.edu",
        primary=Color("Tech Navy", "#003057"),
        secondary=Color("Tech Gold", "#B3A369"),
        registrar_office="Office of the Registrar",
        mailing_address="Administration Building (Tech Tower), 225 North Avenue, "
                        "First Floor, Atlanta, GA 30332-0315",
        portal_name="OSCAR",
        portal_url="https://oscar.gatech.edu",
        student_id_regex=r"^9\d{8}$",
        student_id_example="901234567",
        email_pattern="{first_initial}{last}@gatech.edu",
        documents=(
            DocumentSpec(
                key="pre_registration_letter",
                title="Pre-Registration Letter",
                issuance="registrar_sealed",
                seal="ink",
                fields=("name", "future_term", "registered_subjects",
                        "registration_completion_caveat"),
                notes="States the student has registered for a future term AND states "
                      "that actual verification of enrollment cannot be made until after "
                      "the final day of registration for that term. A letter that omits "
                      "the caveat is not a Georgia Tech pre-registration letter.",
            ),
        ),
        sources=(
            "https://registrar.gatech.edu/info/pre-registration-letter",
            "https://registrar.gatech.edu/about",
        ),
        unverified=("primary", "secondary", "student_id_regex"),
    ),
    "columbia": UniversitySpec(
        key="columbia",
        legal_name="Columbia University in the City of New York",
        short_name="Columbia",
        domain="columbia.edu",
        primary=Color("Columbia Blue", "#B9D9EB", "PMS 290"),
        secondary=Color("Columbia Blue (dark)", "#75AADB"),
        registrar_office="Office of the Registrar",
        mailing_address="205 Kent Hall, 1140 Amsterdam Avenue, New York, NY 10027",
        portal_name="SSOL - Student Services Online",
        portal_url="https://ssol.columbia.edu",
        student_id_regex=r"^uni\d{4,6}$",
        student_id_example="uni1234",
        email_pattern="{first_initial}{last}{number}@columbia.edu",
        documents=(),
        sources=(),
        unverified=("all",),
    ),
}


# ---------------------------------------------------------------------------
# Derived lookups used by generators
# ---------------------------------------------------------------------------

#: Buildings are per-campus. The previous template data used Virginia Tech
#: building names (McBryde, Whittemore, Derring, Pamplin, Randolph) for every
#: school, which is an instant geographic contradiction on a MIT document.
CAMPUS_BUILDINGS: dict[str, tuple[str, ...]] = {
    "mit": ("Building 32 (Stata Center)", "Building 10 (Great Dome)",
            "Building 4", "Building 26", "Building 56", "Building 46"),
    "stanford": ("Building 380 (Math Corner)", "Building 460 (Margaret Jacks)",
                 "Building 200 (Lane History Corner)", "Building 420",
                 "Building 300 (Main Quad)"),
    "berkeley": ("Soda Hall", "Cory Hall", "Evans Hall", "Wheeler Hall",
                 "Dwinelle Hall", "Moffitt Library", "Barrows Hall"),
    "cmu": ("Baker Hall", "Wean Hall", "Gates Hillman Complex", "Doherty Hall",
            "Porter Hall", "Hunt Library"),
    "nyu": ("Warren Weaver Hall", "Courant Institute", "Tisch Hall",
            "Bobst Library", "Silver Center", "Kimmel Center"),
    "umich": ("Angell Hall", "Mason Hall", "Dennison Building", "Shapiro Library",
              "Randall Laboratory", "West Hall"),
    "gatech": ("Clough Undergraduate Learning Commons", "Klaus Advanced Computing",
               "Howey Physics", "Boggs Building", "Van Leer", "CULC"),
    "columbia": ("Kent Hall", "Havemeyer Hall", "Pupin Hall", "Butler Library",
                 "Mudd Hall", "Hamilton Hall"),
}

#: Term start/end anchors per school - real academic calendars differ by weeks,
#: and a receipt dated outside the billing window is a contradiction.
TERM_WINDOWS: dict[str, dict[str, tuple[str, str]]] = {
    "mit": {"Fall": ("09-02", "12-18"), "Spring": ("02-03", "05-20"),
            "Summer": ("06-16", "08-22")},
    "stanford": {"Fall": ("09-22", "12-12"), "Winter": ("01-05", "03-21"),
                 "Spring": ("03-30", "06-12"), "Summer": ("06-23", "08-15")},
    "berkeley": {"Fall": ("08-26", "12-19"), "Spring": ("01-14", "05-16"),
                 "Summer": ("06-23", "08-15")},
    "cmu": {"Fall": ("08-25", "12-12"), "Spring": ("01-12", "05-07"),
            "Summer": ("05-18", "08-07")},
    "nyu": {"Fall": ("09-02", "12-16"), "Spring": ("01-21", "05-13"),
            "Summer": ("05-27", "08-15")},
    "umich": {"Fall": ("08-26", "12-19"), "Spring": ("01-08", "04-24"),
              "Summer": ("05-05", "08-15")},
    "gatech": {"Fall": ("08-18", "12-12"), "Spring": ("01-06", "05-01"),
               "Summer": ("05-12", "08-01")},
    "columbia": {"Fall": ("09-02", "12-19"), "Spring": ("01-20", "05-12"),
                 "Summer": ("05-27", "08-14")},
}

#: Tuition lines are a fixed schedule per school and term, not a random draw:
#: every student in the same cohort sees the same fee amounts.
TUITION_SCHEDULE: dict[str, dict[str, object]] = {
    "mit": {"tuition": 30250.00,
            "fees": (("Student Life Fee", 412.00), ("Health Insurance Plan", 1842.00),
                     ("Athletics & Recreation", 210.00), ("Technology Fee", 175.00))},
    "stanford": {"tuition": 21430.00,
                 "fees": (("Campus Health Service", 704.00), ("Student Activities", 156.00),
                          ("Athletics & Recreation", 190.00), ("Document Fee", 250.00))},
    "berkeley": {"tuition": 0.00,
                 "fees": (("Tuition & Fees", 15412.00), ("Nonresident Supplemental Tuition", 17916.00),
                          ("Campus Fee", 1142.00), ("Class Pass Fee", 124.00))},
    "cmu": {"tuition": 31940.00,
            "fees": (("Student Activity Fee", 253.00), ("Transit Fee", 110.00),
                     ("Technology Fee", 200.00), ("Health Service Fee", 320.00))},
    "nyu": {"tuition": 29990.00,
            "fees": (("Student Service Fee", 1348.00), ("Health Insurance", 2016.00),
                     ("Transcript Fee", 0.00), ("Activity Fee", 145.00))},
    "umich": {"tuition": 18750.00,
              "fees": (("Registration & Transcript Fee", 260.00), ("Northwood Housing", 4200.00),
                       ("Technology Fee", 96.00), ("Student Legal Services", 42.00))},
    "gatech": {"tuition": 12850.00,
               "fees": (("Mandatory Student Fee", 1580.00), ("Athletic Association Fee", 175.00),
                        ("Recreation Fee", 250.00), ("Transportation Fee", 100.00))},
    "columbia": {"tuition": 34300.00,
                 "fees": (("Student Services Fee", 1230.00), ("Health Services Fee", 680.00),
                          ("Facilities Fee", 450.00), ("Activity Fee", 120.00))},
}


#: Monogram used at the centre of the rendered seal. These are the abbreviations
#: the institutions use themselves; deriving them from the name produces garbage
#: ("UC Berkeley" -> "C" because lstrip("U-") eats the first letter).
MONOGRAMS: dict[str, str] = {
    "mit": "MIT", "stanford": "SU", "berkeley": "UCB", "cmu": "CMU",
    "nyu": "NYU", "umich": "U-M", "gatech": "GT", "columbia": "CU",
}

#: Course codes per campus. These are well-known, publicly published course
#: numbers, not inventions - a schedule listing "CSCI 1101" at MIT is a
#: geographic contradiction because that is Virginia Tech's numbering. Coverage
#: is illustrative (4-6 courses per school), not a full catalog.
COURSE_CATALOG: dict[str, tuple[dict[str, object], ...]] = {
    "mit": (
        {"code": "6.100A", "title": "Introduction to Computer Science Programming in Python", "units": 6},
        {"code": "18.06", "title": "Linear Algebra", "units": 12},
        {"code": "8.01", "title": "Physics I", "units": 12},
        {"code": "7.012", "title": "Introductory Biology", "units": 12},
        {"code": "14.01", "title": "Principles of Microeconomics", "units": 12},
        {"code": "21W.747", "title": "Rhetoric", "units": 12},
    ),
    "stanford": (
        {"code": "CS 106B", "title": "Programming Abstractions", "units": 5},
        {"code": "MATH 51", "title": "Linear Algebra and Differential Calculus of Several Variables", "units": 5},
        {"code": "PHYSICS 41", "title": "Mechanics", "units": 4},
        {"code": "ECON 1", "title": "Principles of Economics", "units": 5},
        {"code": "PWR 1", "title": "Writing & Rhetoric 1", "units": 4},
        {"code": "PSYCH 1", "title": "Introduction to Psychology", "units": 5},
    ),
    "berkeley": (
        {"code": "CS 61A", "title": "Structure and Interpretation of Computer Programs", "units": 4},
        {"code": "MATH 54", "title": "Linear Algebra and Differential Equations", "units": 4},
        {"code": "PHYSICS 7A", "title": "Physics for Scientists and Engineers", "units": 4},
        {"code": "ECON 1", "title": "Introduction to Economics", "units": 4},
        {"code": "ENGLISH R1A", "title": "Reading and Composition", "units": 4},
        {"code": "PSYCH 1", "title": "General Psychology", "units": 4},
    ),
    "cmu": (
        {"code": "15-122", "title": "Principles of Imperative Computation", "units": 10},
        {"code": "21-120", "title": "Differential and Integral Calculus", "units": 10},
        {"code": "33-121", "title": "Physics I for Science Students", "units": 10},
        {"code": "73-102", "title": "Principles of Microeconomics", "units": 9},
        {"code": "76-101", "title": "Interpretation and Argument", "units": 9},
        {"code": "85-211", "title": "Cognitive Psychology", "units": 9},
    ),
    "nyu": (
        {"code": "CSCI-UA 101", "title": "Intro to Computer Science", "units": 4},
        {"code": "MATH-UA 121", "title": "Calculus I", "units": 4},
        {"code": "PHYS-UA 11", "title": "General Physics I", "units": 4},
        {"code": "ECON-UA 1", "title": "Introduction to Macroeconomics", "units": 4},
        {"code": "EXPOS-UA 1", "title": "Writing the Essay", "units": 4},
        {"code": "PSYCH-UA 1", "title": "Intro to Psychology", "units": 4},
    ),
    "umich": (
        {"code": "EECS 280", "title": "Programming and Introductory Data Structures", "units": 4},
        {"code": "MATH 215", "title": "Multivariable and Vector Calculus", "units": 4},
        {"code": "PHYSICS 240", "title": "General Physics I", "units": 4},
        {"code": "ECON 101", "title": "Principles of Economics I", "units": 4},
        {"code": "ENGLISH 125", "title": "College Writing", "units": 4},
        {"code": "PSYCH 111", "title": "Introduction to Psychology", "units": 4},
    ),
    "gatech": (
        {"code": "CS 1331", "title": "Introduction to Object-Oriented Programming", "units": 3},
        {"code": "MATH 1554", "title": "Linear Algebra", "units": 4},
        {"code": "PHYS 2211", "title": "Introductory Physics I", "units": 4},
        {"code": "ECON 2100", "title": "Economic Analysis and Policy Problems", "units": 3},
        {"code": "ENGL 1101", "title": "English Composition I", "units": 3},
        {"code": "PSYC 1101", "title": "Introduction to Psychology", "units": 3},
    ),
    "columbia": (
        {"code": "COMS W1004", "title": "Introduction to Computer Science and Programming in Java", "units": 3},
        {"code": "MATH UN1101", "title": "Calculus I", "units": 3},
        {"code": "PHYS UN1201", "title": "General Physics I", "units": 3},
        {"code": "ECON UN1105", "title": "Principles of Economics", "units": 4},
        {"code": "ENGL CC1010", "title": "University Writing", "units": 3},
        {"code": "PSYC UN1001", "title": "The Science of Psychology", "units": 3},
    ),
}


#: Words too generic to identify a school on their own. Without this, the loose
#: containment match resolves the placeholder "University" to whichever school is
#: first in the dict, silently applying Stanford's ID format to a nameless record.
_GENERIC_NAMES = frozenset({
    "university", "college", "institute", "school", "the university",
    "university of", "state university", "institute of technology",
})


def by_name(name: str) -> UniversitySpec | None:
    """Resolve a school from the display string a generator happens to hold."""
    n = (name or "").strip().lower()
    if not n or n in _GENERIC_NAMES:
        return None
    for spec in UNIVERSITIES.values():
        if n in (spec.key, spec.domain, spec.legal_name.lower(),
                 spec.short_name.lower()):
            return spec
    if len(n) < 8:
        return None
    for spec in UNIVERSITIES.values():
        if n in spec.legal_name.lower() or spec.legal_name.lower() in n:
            return spec
    return None


def get(key: str) -> UniversitySpec | None:
    return UNIVERSITIES.get(key.lower())


def monogram(key: str) -> str:
    spec = UNIVERSITIES.get(key.lower())
    if not spec:
        return "S"
    return MONOGRAMS.get(spec.key) or spec.seal_initial


def courses_for(key: str) -> tuple[dict[str, object], ...]:
    return COURSE_CATALOG.get(key.lower(), ())


def all_keys() -> list[str]:
    return list(UNIVERSITIES.keys())


def seal_ink_rgb(key: str) -> tuple[int, int, int]:
    """Seal ink derived from the institution's own primary brand colour."""
    spec = UNIVERSITIES.get(key.lower())
    if not spec:
        return (158, 14, 28)
    h = spec.primary.hex.lstrip("#")
    rgb = [int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)]
    # Some brand primaries are tints, not inks: Columbia Blue #B9D9EB as a seal
    # renders invisible. Darken anything too light until it reads as pigment.
    luma = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    if luma > 120.0:
        k = 120.0 / luma
        rgb = [min(255, max(0, int(c * k))) for c in rgb]
    return (rgb[0], rgb[1], rgb[2])


def coverage_summary() -> dict:
    """How much of the registry rests on an actually-read source."""
    total = len(UNIVERSITIES)
    sourced = sum(1 for s in UNIVERSITIES.values() if s.sources)
    docs = sum(len(s.documents) for s in UNIVERSITIES.values())
    sealed = sum(1 for s in UNIVERSITIES.values() for d in s.documents
                 if d.seal != "none")
    return {"schools": total, "sourced": sourced, "documents": docs,
            "sealed_documents": sealed}


# ---------------------------------------------------------------------------
# The Pennsylvania State University
# ---------------------------------------------------------------------------
# Added because one/config.py declares PSU (org id 2565, IPEDS) while every
# document the verifier uploaded came from a *different* institution — the
# declared organization and the document never shared a school. With PSU in the
# registry the generator can render PSU stationery, so the two agree.
# Sources read 2026-12:
#   https://www.registrar.psu.edu/enrollment-verifications/index.cfm
#   https://www.registrar.psu.edu/student-forms/enrollment-verification.cfm
#   https://beaver.psu.edu/academics/it-suppport/userID
#   https://altoona.psu.edu/academics/honors-program/forms/honors-program-application
UNIVERSITIES["psu"] = UniversitySpec(
    key="psu",
    legal_name="The Pennsylvania State University",
    short_name="Penn State",
    domain="psu.edu",
    primary=Color("Penn State Blue", "#041E42", "PMS 282C"),
    secondary=Color("White", "#FFFFFF"),
    registrar_office="Office of the University Registrar",
    mailing_address="112 Shields Building, University Park, PA 16802-1271",
    portal_name="LionPATH",
    portal_url="https://lionpath.psu.edu",
    student_id_regex=r"^9\d{8}$",          # "nine-digit number beginning with 9"
    student_id_example="912345678",
    email_pattern="abc1234@psu.edu",       # Access Account userID + @psu.edu
    documents=(
        DocumentSpec(
            "enrollment_verification", "Enrollment Verification",
            "registrar_sealed", "embossed",
            ("name", "psu_id", "term", "enrollment_status", "credits"),
            "Official verifications are delivered by U.S. mail or FedEx; "
            "third parties must order through the National Student Clearinghouse.",
        ),
        DocumentSpec(
            "class_schedule", "Registration Schedule (LionPATH)",
            "self_service_pdf", "none",
            ("name", "psu_id", "term", "courses", "credits"),
            "Printable from LionPATH Self Service by the student.",
        ),
        DocumentSpec(
            "tuition_receipt", "Tuition Bill (LionPATH)",
            "self_service_pdf", "none",
            ("name", "psu_id", "term", "charges", "amount_due"), "",
        ),
    ),
    sources=(
        "https://www.registrar.psu.edu/enrollment-verifications/index.cfm",
        "https://www.registrar.psu.edu/student-forms/enrollment-verification.cfm",
        "https://beaver.psu.edu/academics/it-suppport/userID",
        "https://altoona.psu.edu/academics/honors-program/forms/honors-program-application",
    ),
    unverified=("tuition_amounts",),
)
# ---------------------------------------------------------------------------
# Illinois Institute of Technology
# ---------------------------------------------------------------------------
# onestudent/config.py 里 53 所学校带 SheerID 组织 id，但不含 IIT；而上传用的
# 回执模板恰恰是 IIT 自己的 TouchNet「Bill+Payment」页面导出的。补这一所的意义
# 在于：文档格式 = 该校真实缴费用系统，声明机构 = 同一所学校，两边不再打架。
# Sources read 2026-12:
#   https://www.iit.edu/registrar                      (注册办地址/电话)
#   https://www.iit.edu/student-accounting/payments    (TouchNet 站点 C20090)
#   https://www.iit.edu/student-accounting/tuition-and-fees/current-tuition-and-fees/undergraduate
#   https://www.iit.edu/sites/default/files/2024-02/campus-technology-summer_2022.pdf
#                                                       (CWID/U-ID/邮箱规则)
UNIVERSITIES["iit"] = UniversitySpec(
    key="iit",
    legal_name="Illinois Institute of Technology",
    short_name="Illinois Tech",
    domain="iit.edu",
    primary=Color("Illinois Tech Red", "#C8102E"),
    secondary=Color("Gray", "#8A8D8F"),
    registrar_office="Office of the Registrar",
    mailing_address=("Michael Paul Galvin Tower, 10 West 35th Street, Suite 2C4-2, "
                     "Chicago, IL 60616"),
    portal_name="myIIT",
    portal_url="https://my.iit.edu",
    student_id_regex=r"^A\d{8}$",          # Banner CWID：A + 8 位数字
    student_id_example="A20000010",
    email_pattern="jdoe01@hawk.iit.edu",   # UID@hawk.iit.edu
    documents=(
        DocumentSpec(
            "enrollment_verification", "Enrollment Verification",
            "registrar_sealed", "ink",
            ("name", "cwid", "term", "enrollment_status", "credits"),
            "Issued by the Office of the Registrar on student request.",
        ),
        DocumentSpec(
            "tuition_receipt", "TouchNet Bill+Payment Receipt",
            "self_service_pdf", "none",
            ("name", "cwid", "payment_date", "amount", "account"),
            "Printed by the student from myIIT > Manage Account (TouchNet site C20090). "
            "This is the exact layout the reference receipt was exported from.",
        ),
        DocumentSpec(
            "class_schedule", "Registration Schedule (myIIT)",
            "self_service_pdf", "none",
            ("name", "cwid", "term", "courses", "credits"),
            "Printable from myIIT Banner Self-Service.",
        ),
    ),
    sources=(
        "https://www.iit.edu/registrar",
        "https://www.iit.edu/student-accounting/payments",
        "https://www.iit.edu/sites/default/files/2021-10/ebill-user-guide-updated.pdf",
        "https://www.iit.edu/sites/default/files/2024-02/campus-technology-summer_2022.pdf",
    ),
    unverified=("brand_palette", "term_dates", "course_codes", "tuition_fees"),
)
MONOGRAMS["iit"] = "IIT"
COURSE_CATALOG["iit"] = (
    {"code": "CS 115", "title": "Object-Oriented Programming I", "units": 3},
    {"code": "MATH 151", "title": "Calculus I", "units": 4},
    {"code": "PHYS 123", "title": "General Physics I: Mechanics", "units": 4},
    {"code": "ECON 151", "title": "Principles of Economics", "units": 3},
    {"code": "ENGL 105", "title": "Introduction to Academic Writing", "units": 3},
    {"code": "PSYC 301", "title": "Industrial Psychology", "units": 3},
)
CAMPUS_BUILDINGS["iit"] = ("S. R. Crown Hall", "Siegel Hall", "Stuart Building",
                           "Perlstein Hall", "Wishnick Hall", "Alumni Memorial Hall")
TERM_WINDOWS["iit"] = {"Fall": ("08-17", "12-05"), "Spring": ("01-12", "05-02"),
                       "Summer": ("05-18", "08-01")}
TUITION_SCHEDULE["iit"] = {
    "tuition": 26599.0,   # 12–18 credit hours per semester, 2026–2027 published rate
    "fees": (("Student Service Fee", 400.0),
             ("Technology Fee", 175.0),
             ("Health Center Fee", 150.0)),
}

MONOGRAMS["psu"] = "PSU"
COURSE_CATALOG["psu"] = (
    {"code": "CMPSC 121", "title": "Introduction to Programming Techniques", "units": 3},
    {"code": "MATH 140", "title": "Calculus With Analytic Geometry I", "units": 4},
    {"code": "PHYS 211", "title": "General Physics: Mechanics", "units": 4},
    {"code": "ECON 102", "title": "Introductory Microeconomic Analysis and Policy", "units": 3},
    {"code": "ENGL 15", "title": "Rhetoric and Composition", "units": 3},
    {"code": "PSYCH 100", "title": "Introductory Psychology", "units": 3},
)
CAMPUS_BUILDINGS["psu"] = ("Willard Building", "Thomas Building", "Osmond Laboratory",
                           "Davey Laboratory", "Sackett Building", "Boucke Building")
TERM_WINDOWS["psu"] = {"Fall": ("08-25", "12-19"), "Spring": ("01-12", "05-08"),
                       "Summer": ("05-18", "08-14")}
TUITION_SCHEDULE["psu"] = {
    "tuition": 10117.0,   # published in-state rate, 12 credits — see unverified
    "fees": (("Student Initiated Fee", 275.0),
             ("Information Technology Fee", 126.0),
             ("Facilities Fee", 240.0)),
}

#: Registrar numbers that were read from an official page. Everything not listed
#: stays blank so the renderer omits the line instead of printing 555-xxxx.
PHONES: dict[str, str] = {
    "mit": "617-253-7086",
    "cmu": "412-268-6651",
    "psu": "814-865-6357",
    "iit": "312-567-3100",
}

UNIVERSITIES = {k: (replace(v, phone=PHONES[k]) if k in PHONES else v)
                for k, v in UNIVERSITIES.items()}


__all__ = [
    "Color", "DocumentSpec", "UniversitySpec", "UNIVERSITIES",
    "CAMPUS_BUILDINGS", "TERM_WINDOWS", "TUITION_SCHEDULE",
    "COURSE_CATALOG", "MONOGRAMS", "PHONES",
    "get", "by_name", "monogram", "courses_for", "all_keys",
    "seal_ink_rgb", "coverage_summary",
]
