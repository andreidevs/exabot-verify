"""SheerID Student Verifier - Gemini One Pro."""
import logging
import os
from typing import Dict, Optional

from utils.captcha_solver import CaptchaSolver, get_solver
from utils.platforms import get_program_id
from utils.sheerid_base import BaseSheerIDVerifier
from utils import doc_forensics
from utils import temp_email
from utils.docgen import package as doc_package

from . import config
from .name_generator import NameGenerator, generate_birth_date
from .img_generator import generate_image

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# CAPTCHA solvers are created lazily per platform (see utils.captcha_solver)


def generate_school_email(first_name: str, last_name: str, domain: str) -> str:
    """Generate a realistic email matching the selected university domain."""
    import random
    num = random.randint(10, 999)
    patterns = [
        f"{first_name.lower()}.{last_name.lower()}{num}@{domain}",
        f"{first_name.lower()}{last_name.lower()}{num}@{domain}",
        f"{first_name[0].lower()}{last_name.lower()}{num}@{domain}",
    ]
    return random.choice(patterns)


class SheerIDVerifier(BaseSheerIDVerifier):
    """SheerID student identity verifier for Gemini One Pro."""

    PLATFORM_KEY = "one"

    def __init__(self, verification_id: str):
        super().__init__(
            verification_id=verification_id,
            program_id=get_program_id(self.PLATFORM_KEY),
            base_url=config.SHEERID_BASE_URL,
            my_sheerid_url=config.MY_SHEERID_URL,
            captcha_solver=get_solver(self.PLATFORM_KEY),
        )

        # Choose the school early so proxy geo and browser timezone match it.
        try:
            if hasattr(config, "pick_school_id"):
                school_id = config.pick_school_id()
            else:
                school_id = getattr(config, "DEFAULT_SCHOOL_ID", None)
            school = (config.SCHOOLS.get(school_id) or {}) if school_id else {}
            self._early_school_id = school_id
            state = school.get("state") or ""
            if state:
                self.set_target_state(state)
                logger.info(
                    "Early geo target from school %s: state=%s",
                    school.get("name") or school_id,
                    state.upper(),
                )
        except Exception as exc:
            logger.warning("Could not set early school geo target: %s", exc)

        self._display_url = config.referer_url(self.program_id, self.verification_id)

    def verify(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        birth_date: Optional[str] = None,
        school_id: Optional[str] = None,
        captcha_token: Optional[str] = None,
    ) -> Dict:
        """Execute the full Gemini One Pro verification flow.

        Args:
            first_name: Student first name (auto-generated if not provided)
            last_name: Student last name (auto-generated if not provided)
            email: Student email (auto-generated if not provided)
            birth_date: Birth date YYYY-MM-DD (auto-generated if not provided)
            school_id: School ID (uses default if not provided)
            captcha_token: hCaptcha / Turnstile token required by SheerID 2026 API.

        Returns:
            Dict with verification result
        """
        try:
            if captcha_token:
                self.set_captcha_token(captcha_token)

            current_step = "initial"

            if not first_name or not last_name:
                name = NameGenerator.generate()
                first_name = name["first_name"]
                last_name = name["last_name"]

            school_id = school_id or getattr(self, '_early_school_id', None) or config.pick_school_id()
            school = config.SCHOOLS[school_id]
            state = school.get("state") or ""
            if state and hasattr(self, "set_target_state"):
                self.set_target_state(state)
                logger.info("Proxy geo target set to school state: %s", state.upper())

            email_from_inbox = False
            if not email:
                # Default is a temporary inbox the bot can read. A school-domain
                # address has no mailbox, and these programs refuse both the
                # emailLoop cancel and the override, so the confirmation is
                # lost. Set SHEERID_EMAIL_MODE=school only if you can read the
                # university mailbox.
                mode = (os.getenv("SHEERID_EMAIL_MODE") or "inbox").strip().lower()
                if mode != "school" and temp_email.is_enabled():
                    email = self.prepare_email_inbox(first_name, last_name)
                    email_from_inbox = bool(email)
                if not email:
                    domain = school.get("domain") or "illinois.edu"
                    email = generate_school_email(first_name, last_name, domain)
                    logger.info("Using a school-domain email: %s", email)
            if not birth_date:
                birth_date = generate_birth_date()

            logger.info("Student info: %s %s", first_name, last_name)
            logger.info("Email: %s", email)
            logger.info("School: %s", school["name"])
            logger.info("Birth date: %s", birth_date)
            logger.info("Verification ID: %s", self.verification_id)

            # Step 1: Generate the locale-aware document package. Falls back
            # to a single ID card when the package build fails.
            logger.info("Step 1/4: Generating document package...")
            try:
                documents, student_info = doc_package.build_package(
                    first_name,
                    last_name,
                    birth_date,
                    school_id=school_id,
                    school_name=school.get("name"),
                    email=email,
                )
                logger.info(
                    "Package: %d document(s), student ID %s",
                    len(documents), student_info.student_id,
                )
            except Exception as package_error:  # noqa: BLE001
                logger.warning(
                    "Document package failed (%s); falling back to a single ID card",
                    package_error,
                )
                documents = [
                    (generate_image(first_name, last_name, school_id),
                     "student_card.png", "image/png")
                ]
                student_info = None

            # Pre-upload forensics (advisory): container, ink and identity
            # checks mirroring SheerID's intake rules. Never blocks a submit.
            doc_report = doc_forensics.inspect_package(
                documents,
                identity={
                    "first_name": first_name,
                    "last_name": last_name,
                    "email": email,
                    "birth_date": birth_date,
                    "school_domain": None if email_from_inbox else school.get("domain"),
                },
            )
            doc_forensics.log_report(doc_report)

            # Step 2: Submit student personal info
            logger.info("Step 2/4: Submitting student information...")
            step2_body = {
                "firstName": first_name,
                "lastName": last_name,
                "birthDate": birth_date,
                "email": email,
                "phoneNumber": "",
                "organization": {
                    "id": int(school_id),
                    "idExtended": school["idExtended"],
                    "name": school["name"],
                },
                "locale": "en-US",
                "metadata": self._prepare_captcha(
                    {
                        "marketConsentValue": False,
                        "refererUrl": config.referer_url(
                            self.program_id, self.verification_id
                        ),
                        "verificationId": self.verification_id,
                        "flags": (
                            '{"collect-info-step-email-first":"default",'
                            '"doc-upload-considerations":"default",'
                            '"doc-upload-may24":"default",'
                            '"doc-upload-redesign-use-legacy-message-keys":false,'
                            '"docUpload-assertion-checklist":"default",'
                            '"font-size":"default",'
                            '"include-cvec-field-france-student":"not-labeled-optional"}'
                        ),
                        "submissionOptIn": (
                            "By submitting the personal information above, I acknowledge that "
                            "my personal information is being collected under the privacy policy "
                            "of the business from which I am seeking a discount"
                        ),
                    }
                ),
                **self._captcha_body_fields(),
            }

            # The step is confirmed against SheerID first; a dead or expired
            # link is replaced by a fresh verification for the same program.
            step2_data, step2_status = self.submit_collect_step(
                "collectStudentPersonalInfo", step2_body
            )
            self._check_step_error(step2_data, "Step 2")

            logger.info("Step 2 completed: %s", step2_data.get("currentStep"))
            current_step = step2_data.get("currentStep", current_step)

            # Step 3: Skip SSO if needed
            if current_step in ["sso", "collectStudentPersonalInfo"]:
                logger.info("Step 3/4: Skipping SSO verification...")
                step3_data, _ = self._request(
                    "DELETE",
                    (
                        f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                        f"{self.verification_id}/step/sso"
                    ),
                )
                logger.info("Step 3 completed: %s", step3_data.get("currentStep"))
                current_step = step3_data.get("currentStep", current_step)

            # Step 4: Upload document and complete
            logger.info("Step 4/4: Requesting upload URL and submitting document...")
            current_step = self._advance_to_document_upload(current_step)
            if current_step in ("pending", "success"):
                result = self._submission_result({"currentStep": current_step})
                result["doc_forensics"] = doc_report
                return result

            upload_slots, submission_url = self._initiate_document_upload(
                [
                    self._document_descriptor(file_name, mime_type, content)
                    for content, file_name, mime_type in documents
                ]
            )
            logger.info("Upload URLs obtained successfully")
            self._upload_documents(upload_slots, [content for content, _, _ in documents])
            logger.info("%d document(s) uploaded successfully", len(documents))

            step6_data = self._complete_document_upload(submission_url)
            logger.info(
                "Document submission completed: %s", step6_data.get("currentStep")
            )
            result = self._submission_result(step6_data)
            result["doc_forensics"] = doc_report
            return result

        except Exception as e:
            logger.error("Verification failed: %s", e)
            return self._verification_failure(e)


def main():
    """Command-line interface."""
    import sys

    print("=" * 60)
    print("SheerID Student Identity Verification Tool - Gemini One Pro")
    print("=" * 60)
    print()

    if len(sys.argv) > 1:
        url = sys.argv[1]
    else:
        url = input("Enter SheerID verification URL: ").strip()

    if not url:
        print("Error: No URL provided")
        sys.exit(1)

    verification_id = SheerIDVerifier.parse_verification_id(url)
    if not verification_id:
        print("Error: Invalid verification ID format")
        sys.exit(1)

    print(f"Parsed verification ID: {verification_id}")
    print()

    with SheerIDVerifier(verification_id) as verifier:
        result = verifier.verify()

    print()
    print("=" * 60)
    print("Verification Result:")
    print("=" * 60)
    print(f"Status: {'Success' if result['success'] else 'Failed'}")
    print(f"Message: {result['message']}")
    if result.get("redirect_url"):
        print(f"Redirect URL: {result['redirect_url']}")
    print("=" * 60)

    return 0 if result["success"] else 1


if __name__ == "__main__":
    exit(main())
