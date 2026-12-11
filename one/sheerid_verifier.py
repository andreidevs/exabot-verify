"""SheerID Student Verifier - Gemini One Pro."""
import logging
import os
from typing import Dict, Optional

from utils.captcha_solver import CaptchaSolver, get_solver
from utils.platforms import get_program_id
from utils.sheerid_base import BaseSheerIDVerifier
from utils import temp_email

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

            school_id = school_id or config.pick_school_id()
            school = config.SCHOOLS[school_id]

            if not email:
                # Always prefer a university-domain address that matches the
                # selected organization (commit 25cf8a7). A temporary inbox is
                # opened later only if SheerID advances to emailLoop and
                # TEMP_EMAIL_ENABLED=1; the loop is then moved to the disposable
                # address the bot can read. This avoids submitting a known
                # disposable domain (e.g. @guerrillamailblock.com) up front,
                # which SheerID frequently rejects with fraudRulesReject.
                mode = (os.getenv("SHEERID_EMAIL_MODE") or "school").strip().lower()
                if mode == "inbox" and temp_email.is_enabled():
                    email = self.prepare_email_inbox(first_name, last_name)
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

            # Step 1: Generate student ID PNG
            logger.info("Step 1/4: Generating student ID PNG...")
            img_data = generate_image(first_name, last_name, school_id)
            file_size = len(img_data)
            logger.info("PNG size: %.2f KB", file_size / 1024)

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
                return self._submission_result({"currentStep": current_step})

            documents, submission_url = self._initiate_document_upload(
                [
                    self._document_descriptor(
                        "student_card.png", "image/png", img_data
                    )
                ]
            )
            logger.info("Upload URL obtained successfully")
            self._upload_documents(documents, [img_data])
            logger.info("Student ID uploaded successfully")

            step6_data = self._complete_document_upload(submission_url)
            logger.info(
                "Document submission completed: %s", step6_data.get("currentStep")
            )
            return self._submission_result(step6_data)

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
