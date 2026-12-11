"""SheerID Student Verifier - YouTube Student Premium."""
import logging
import time
from typing import Dict, Optional

from utils.captcha_solver import CaptchaSolver, get_solver
from utils.platforms import get_program_id
from utils.sheerid_base import BaseSheerIDVerifier

from . import config
from .name_generator import NameGenerator, generate_email, generate_birth_date
from .img_generator import generate_psu_email, generate_image

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# CAPTCHA solvers are created lazily per platform (see utils.captcha_solver)


class SheerIDVerifier(BaseSheerIDVerifier):
    """SheerID student identity verifier for YouTube Student Premium."""

    PLATFORM_KEY = "youtube"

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


    def verify(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        birth_date: Optional[str] = None,
        school_id: Optional[str] = None,
        poll_for_result: bool = False,
        max_poll_wait: int = 60,
        poll_interval: int = 10,
        captcha_token: Optional[str] = None,
    ) -> Dict:
        """Execute the full YouTube Student Premium verification flow.

        Args:
            captcha_token: hCaptcha / Turnstile token required by SheerID 2026 API.
            poll_for_result: Whether to poll SheerID for final result.
            max_poll_wait: Maximum seconds to wait for result.
            poll_interval: Seconds between poll attempts.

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

            school_id = school_id or getattr(self, '_early_school_id', None) or config.DEFAULT_SCHOOL_ID
            school = config.SCHOOLS[school_id]
            state = school.get("state") or ""
            if state and hasattr(self, "set_target_state"):
                self.set_target_state(state)
                logger.info("Proxy geo target set to school state: %s", state.upper())

            if not email:
                email = self.prepare_email_inbox(
                    first_name, last_name
                ) or generate_psu_email(first_name, last_name)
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
                        "refererUrl": (
                            f"{config.SHEERID_BASE_URL}/verify/{self.program_id}/"
                            f"?verificationId={self.verification_id}"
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
            final_status = step6_data

            result = self._submission_result(final_status)

            # Optional: poll SheerID for final result
            if poll_for_result and result["pending"]:
                logger.info("Polling for verification result (max %ds)...", max_poll_wait)
                polled = self._poll_for_result(max_poll_wait, poll_interval)
                if polled:
                    result["success"] = polled.get("success", False)
                    result["pending"] = polled.get("pending", True)
                    result["message"] = polled.get("message", result["message"])
                    result["reward_code"] = polled.get("reward_code")
                    result["status"] = polled.get("status", final_status)

            return result

        except Exception as e:
            logger.error("Verification failed: %s", e)
            return self._verification_failure(e)

    def _poll_for_result(
        self, max_wait: int, interval: int
    ) -> Optional[Dict]:
        """Poll my.sheerid.com for the final verification result."""
        start_time = time.time()
        while True:
            elapsed = int(time.time() - start_time)
            if elapsed >= max_wait:
                logger.info("Polling timed out after %ds", elapsed)
                return None

            try:
                status_data, status_code = self.fetch_verification_status(
                    self.verification_id
                )
                if status_code == 200 and isinstance(status_data, dict):
                    current_step = status_data.get("currentStep")
                    reward_code = self.extract_reward_code(status_data)

                    if current_step == "success" and not self._error_ids(status_data):
                        return {
                            "success": True,
                            "pending": False,
                            "message": "Verification approved",
                            "reward_code": reward_code,
                            "status": status_data,
                        }
                    elif current_step == "error" or self._error_ids(status_data):
                        error_ids = self._error_ids(status_data)
                        return {
                            "success": False,
                            "pending": False,
                            "message": f"Verification failed: {', '.join(error_ids) if error_ids else 'Unknown error'}",
                            "status": status_data,
                        }
            except Exception as e:
                logger.warning("Polling error: %s", e)

            time.sleep(interval)


def main():
    """Command-line interface."""
    import sys

    print("=" * 60)
    print("SheerID Student Identity Verification Tool - YouTube Student Premium")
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
    if result.get("reward_code"):
        print(f"Reward Code: {result['reward_code']}")
    print("=" * 60)

    return 0 if result["success"] else 1


if __name__ == "__main__":
    exit(main())
