"""SheerID Teacher Verifier - Bolt.new Teacher."""
import logging
import random
from typing import Dict, Optional, Tuple

import httpx

from utils.captcha_solver import CaptchaSolver, get_solver
from utils.platforms import get_program_id
from utils.sheerid_base import BaseSheerIDVerifier

from . import config
from .name_generator import NameGenerator, generate_birth_date
from .img_generator import generate_images, generate_psu_email

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# CAPTCHA solvers are created lazily per platform (see utils.captcha_solver)


class SheerIDVerifier(BaseSheerIDVerifier):
    """SheerID teacher identity verifier for Bolt.new Teacher."""

    PLATFORM_KEY = "bolt"

    def __init__(
        self,
        install_page_url: str,
        verification_id: Optional[str] = None,
        captcha_solver: Optional[CaptchaSolver] = None,
    ):
        super().__init__(
            verification_id=verification_id,
            program_id=get_program_id(self.PLATFORM_KEY),
            base_url=config.SHEERID_BASE_URL,
            my_sheerid_url=config.MY_SHEERID_URL,
            captcha_solver=captcha_solver or get_solver(self.PLATFORM_KEY),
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

        self.install_page_url = self.normalize_url(install_page_url)
        self.external_user_id = self.parse_external_user_id(self.install_page_url)

    @staticmethod
    def normalize_url(url: str) -> str:
        """Normalize URL (kept as-is for compatibility)."""
        return url

    @staticmethod
    def parse_verification_id(url: str) -> Optional[str]:
        """Extract verificationId from a SheerID URL."""
        import re

        match = re.search(r"verificationId=([a-f0-9]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def parse_external_user_id(url: str) -> Optional[str]:
        """Extract externalUserId from a SheerID URL."""
        import re

        match = re.search(r"externalUserId=([^&]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    def create_verification(self) -> str:
        """Obtain a verificationId by letting SheerID create it in the browser."""
        from utils import sheerid_browser

        browser = sheerid_browser.open_ctx(
            "pending", self.install_page_url, headless=False, proxy=self.proxy
        )
        browser.open()
        vid = browser.extract_verification_id()
        if not vid:
            browser.close()
            raise Exception("Verification creation failed: no verificationId in page")
        self.verification_id = vid
        browser.verification_id = vid
        if self.program_id:
            self._display_url = (
                f"{self.base_url}/verify/{self.program_id}/?verificationId={vid}"
            )
            browser.url = self._display_url
        elif getattr(browser, "page", None) is not None and getattr(browser.page, "url", ""):
            browser.url = browser.page.url
        self._browser = browser
        self._browser_required = True
        self._browser_ua = browser.user_agent
        import hashlib, secrets

        identity = browser.read_identity()
        nonce = secrets.token_hex(16)
        trace_id = hashlib.sha256(nonce.encode() + b"trace").hexdigest()[:32]
        from utils.sheerid_headers import BrowserProfile

        self.profile = BrowserProfile(
            user_agent=identity["user_agent"],
            accept_language=identity["accept_language"],
            sec_ch_ua=identity["sec_ch_ua"],
            sec_ch_ua_platform=identity["sec_ch_ua_platform"],
            nonce=nonce,
            trace_id=trace_id,
        )
        self._browser_ua = self.profile.user_agent
        self._attempt_start_ua = self.profile.user_agent
        logger.info("Obtained verificationId: %s", self.verification_id)
        return self.verification_id

    def verify(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        birth_date: Optional[str] = None,
        school_id: Optional[str] = None,
        captcha_token: Optional[str] = None,
    ) -> Dict:
        """Execute the full teacher verification flow.

        Args:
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
            if not self.external_user_id:
                self.external_user_id = str(random.randint(1000000, 9999999))

            if not self.verification_id:
                logger.info("Requesting new verificationId ...")
                self.create_verification()

            logger.info("Teacher info: %s %s", first_name, last_name)
            logger.info("Email: %s", email)
            logger.info("School: %s", school["name"])
            logger.info("Birth date: %s", birth_date)
            logger.info("Verification ID: %s", self.verification_id)

            # Step 1: Generate teacher ID card and employment letter
            logger.info("Step 1/5: Generating teacher ID document PNGs...")
            assets = generate_images(first_name, last_name, school_id)
            for asset in assets:
                logger.info(
                    "  - %s size: %.2f KB",
                    asset["file_name"],
                    len(asset["data"]) / 1024,
                )

            # Step 2: Submit teacher personal info
            logger.info("Step 2/5: Submitting teacher information...")
            step2_body = {
                "firstName": first_name,
                "lastName": last_name,
                "birthDate": "",
                "email": email,
                "phoneNumber": "",
                "organization": {
                    "id": int(school_id),
                    "idExtended": school["idExtended"],
                    "name": school["name"],
                },
                "externalUserId": self.external_user_id,
                "locale": "en-US",
                "metadata": self._prepare_captcha(
                    {
                        "marketConsentValue": True,
                        "refererUrl": self.install_page_url,
                        "externalUserId": self.external_user_id,
                        "flags": (
                            '{"doc-upload-considerations":"default",'
                            '"doc-upload-may24":"default",'
                            '"doc-upload-redesign-use-legacy-message-keys":false,'
                            '"docUpload-assertion-checklist":"default",'
                            '"include-cvec-field-france-student":"not-labeled-optional",'
                            '"org-search-overlay":"default",'
                            '"org-selected-display":"default"}'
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
                "collectTeacherPersonalInfo", step2_body
            )
            self._check_step_error(step2_data, "Step 2")

            logger.info("Step 2 completed: %s", step2_data.get("currentStep"))
            current_step = (
                step2_data.get("currentStep", current_step)
                if isinstance(step2_data, dict)
                else current_step
            )

            # Step 3: Skip SSO if needed
            if current_step in ["sso", "collectTeacherPersonalInfo"]:
                logger.info("Step 3/5: Skipping SSO verification...")
                step3_data, _ = self._request(
                    "DELETE",
                    (
                        f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                        f"{self.verification_id}/step/sso"
                    ),
                )
                logger.info("Step 3 completed: %s", step3_data.get("currentStep"))
                current_step = (
                    step3_data.get("currentStep", current_step)
                    if isinstance(step3_data, dict)
                    else current_step
                )

            # Step 4: Request upload URLs and upload documents
            logger.info("Step 4/5: Requesting upload URLs...")
            current_step = self._advance_to_document_upload(current_step)
            if current_step in ("pending", "success"):
                return self._submission_result({"currentStep": current_step})

            step4_files = [
                self._document_descriptor(
                    asset["file_name"], "image/png", asset["data"]
                )
                for asset in assets
            ]
            documents, submission_url = self._initiate_document_upload(step4_files)
            self._upload_documents(
                documents, [asset["data"] for asset in assets]
            )
            for asset in assets:
                logger.info("Uploaded %s", asset["file_name"])

            step6_data = self._complete_document_upload(submission_url)
            logger.info(
                "Document submission completed: %s", step6_data.get("currentStep")
            )

            # Fetch final status (includes rewardCode)
            final_status, status_code = self._request(
                "GET",
                f"{config.MY_SHEERID_URL}/rest/v2/verification/{self.verification_id}",
            )
            self._check_step_error(final_status, "Review status")
            if status_code != 200 or not isinstance(final_status, dict):
                # The status lookup did not confirm a new state. Keep the last
                # confirmed submission response rather than trusting an error body.
                final_status = step6_data
            reward_code = None
            if isinstance(final_status, dict):
                reward_code = final_status.get("rewardCode") or (
                    final_status.get("rewardData") or {}
                ).get("rewardCode")

            is_success = (
                isinstance(final_status, dict)
                and final_status.get("currentStep") == "success"
            )

            return {
                "success": True,
                "pending": not is_success,
                "message": (
                    "Verification succeeded" if is_success else "Document submitted, awaiting review"
                ),
                "verification_id": self.verification_id,
                "redirect_url": final_status.get("redirectUrl")
                if isinstance(final_status, dict)
                else None,
                "reward_code": reward_code,
                "status": final_status,
            }

        except Exception as e:
            logger.error("Verification failed: %s", e)
            return self._verification_failure(e)


def main():
    """Command-line interface."""
    import sys

    print("=" * 60)
    print("SheerID Teacher Identity Verification Tool - Bolt.new Teacher")
    print("=" * 60)
    print()

    if len(sys.argv) > 1:
        url = sys.argv[1]
    else:
        url = input(
            "Enter SheerID verification entry URL (with externalUserId): "
        ).strip()

    if not url:
        print("Error: No URL provided")
        sys.exit(1)

    verification_id = SheerIDVerifier.parse_verification_id(url)
    verifier = SheerIDVerifier(url, verification_id=verification_id)

    print(f"Using URL: {verifier.install_page_url}")
    if verifier.verification_id:
        print(f"Parsed verificationId: {verifier.verification_id}")
    if verifier.external_user_id:
        print(f"externalUserId: {verifier.external_user_id}")
    print()

    with verifier:
        result = verifier.verify()

    print()
    print("=" * 60)
    print("Verification Result:")
    print("=" * 60)
    print(f"Status: {'Success' if result['success'] else 'Failed'}")
    print(f"Message: {result['message']}")
    if result.get("reward_code"):
        print(f"Reward Code: {result['reward_code']}")
    if result.get("redirect_url"):
        print(f"Redirect URL: {result['redirect_url']}")
    print("=" * 60)

    return 0 if result["success"] else 1


if __name__ == "__main__":
    exit(main())
