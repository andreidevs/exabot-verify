"""Tests for the temporary inbox that finishes SheerID's email loop."""
import unittest
from unittest import mock

from utils import temp_email
from utils.sheerid_base import BaseSheerIDVerifier, SheerIDStepError

VERIFICATION_ID = "6b1872aa084e8d6f2a09343e"
PROGRAM_ID = "67c8c14f5f17a83b745e3f82"


class FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class FakeClient:
    """Minimal stand-in for httpx.Client used by the Guerrilla Mail inbox."""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.requests = []

    def get(self, url, params=None):
        self.requests.append(params or {})
        return FakeResponse(self.payloads.pop(0))


class TokenParsingTests(unittest.TestCase):
    def test_token_from_the_emailed_link(self):
        body = (
            "Verify your status: "
            "https://services.sheerid.com/verify/%s/?emailToken=98f7a6b5 "
            "Open this link to continue." % PROGRAM_ID
        )
        self.assertEqual(temp_email.extract_email_token(body), "98f7a6b5")

    def test_token_from_a_plain_code(self):
        self.assertEqual(
            temp_email.extract_email_token("Your SheerID code is 123456"),
            "123456",
        )

    def test_token_copied_alone(self):
        # A user may paste only the token, with no link around it.
        self.assertEqual(temp_email.extract_email_token("  98f7a6b5c4  "), "98f7a6b5c4")
        self.assertEqual(temp_email.extract_email_token("`98f7a6b5c4`"), "98f7a6b5c4")

    def test_no_token(self):
        self.assertIsNone(temp_email.extract_email_token("no code here"))
        self.assertIsNone(temp_email.extract_email_token(""))

    def test_full_link_is_kept_for_the_browser(self):
        body = (
            "<a href=\"https://services.sheerid.com/verify/%s/"
            "?verificationId=abc&amp;emailToken=98f7a6b5\">Verify</a>" % PROGRAM_ID
        )
        self.assertEqual(
            temp_email.extract_email_link(body),
            "https://services.sheerid.com/verify/%s/?verificationId=abc&emailToken=98f7a6b5"
            % PROGRAM_ID,
        )
        self.assertIsNone(temp_email.extract_email_link("no link here"))


class GuerrillaInboxTests(unittest.TestCase):
    def test_message_body_carries_the_token(self):
        client = FakeClient(
            [
                {
                    "count": "1",
                    "list": [
                        {
                            "mail_id": 2,
                            "mail_from": "verify@sheerid.com",
                            "mail_subject": "Complete your SheerID verification",
                            "mail_body": (
                                "Open https://services.sheerid.com/verify/%s/"
                                "?emailToken=abc123def456 to finish" % PROGRAM_ID
                            ),
                        }
                    ],
                }
            ]
        )
        inbox = temp_email.GuerrillaMailInbox("jordan.lee482@sharklasers.com", "sid", client)
        token = inbox.wait_for_token(timeout=1, interval=0)
        self.assertEqual(token, "abc123def456")
        # The browser needs the whole link, not only the token.
        self.assertTrue(inbox.last_link.endswith("?emailToken=abc123def456"))
        self.assertEqual(client.requests[0]["f"], "check_email")

    def test_short_excerpt_is_completed_from_the_full_message(self):
        client = FakeClient(
            [
                {
                    "count": "1",
                    "list": [
                        {
                            "mail_id": 7,
                            "mail_from": "verify@sheerid.com",
                            "mail_subject": "Complete your SheerID verification",
                            "mail_excerpt": "Open the link in this message...",
                        }
                    ],
                },
                {
                    "mail_id": 7,
                    "mail_body": (
                        "Open https://services.sheerid.com/verify/%s/"
                        "?emailToken=fedcba987 to finish" % PROGRAM_ID
                    ),
                },
            ]
        )
        inbox = temp_email.GuerrillaMailInbox("a@sharklasers.com", "sid", client)

        self.assertEqual(inbox.wait_for_token(timeout=1, interval=0), "fedcba987")
        self.assertEqual(client.requests[1]["f"], "fetch_email")
        self.assertEqual(client.requests[1]["email_id"], "7")

    def test_unrelated_mail_is_ignored(self):
        client = FakeClient(
            [
                {
                    "count": "1",
                    "list": [
                        {
                            "mail_id": 1,
                            "mail_from": "news@example.com",
                            "mail_subject": "Weekly news",
                            "mail_body": "Nothing to do with verification",
                        }
                    ],
                }
            ]
        )
        inbox = temp_email.GuerrillaMailInbox("a@sharklasers.com", "sid", client)
        self.assertIsNone(inbox.wait_for_token(timeout=0, interval=0))

    def test_wait_reports_progress_to_the_caller(self):
        client = FakeClient([{"count": "0", "list": []}, {"count": "0", "list": []}])
        inbox = temp_email.GuerrillaMailInbox("a@sharklasers.com", "sid", client)
        seen = []

        with mock.patch.object(temp_email, "WAIT_REPORT_SECONDS", 0):
            inbox.wait_for_token(
                timeout=0.05, interval=0.01, on_wait=lambda e, t: seen.append((e, t))
            )

        self.assertTrue(seen)
        self.assertEqual(seen[0][1], 0)

    def test_create_inbox_returns_none_when_disabled(self):
        with mock.patch.dict("os.environ", {"TEMP_EMAIL_ENABLED": "0"}):
            self.assertIsNone(temp_email.create_inbox("A", "B"))


class MailTmFakeResponse:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


class MailTmFakeClient:
    """Минимальная имитация httpx.Client для тестирования MailTmInbox."""

    def __init__(self, get_responses=None, post_responses=None):
        self.get_responses = list(get_responses or [])
        self.post_responses = list(post_responses or [])
        self.get_calls = []
        self.post_calls = []
        self.closed = False

    def get(self, url, headers=None):
        self.get_calls.append((url, headers))
        resp = self.get_responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp

    def post(self, url, json=None, headers=None):
        self.post_calls.append((url, json, headers))
        resp = self.post_responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp

    def close(self):
        self.closed = True


class MailTmInboxTests(unittest.TestCase):
    def test_create_parses_hydra_domains_and_uses_normalized_address_for_token(self):
        fake_client = MailTmFakeClient(
            get_responses=[
                MailTmFakeResponse(
                    {
                        "hydra:member": [
                            {"domain": "old.example", "isActive": False},
                            {"domain": "euploading.com", "isActive": True, "isPrivate": False},
                        ]
                    }
                )
            ],
            post_responses=[
                # Сервер нормализовал адрес в ответе /accounts.
                MailTmFakeResponse({"address": "normalized@euploading.com"}, status_code=201),
                MailTmFakeResponse({"token": "jwt-token-123"}, status_code=200),
            ],
        )
        with mock.patch.object(temp_email.httpx, "Client", return_value=fake_client):
            inbox = temp_email.MailTmInbox.create("Alex", "O'Brien")

        self.assertEqual(inbox.address, "normalized@euploading.com")
        self.assertEqual(inbox.provider, "mailtm")
        # В /accounts ушёл очищенный адрес без точек и апострофов.
        account_url, account_body, _ = fake_client.post_calls[0]
        self.assertTrue(account_url.endswith("/accounts"))
        self.assertTrue(account_body["address"].startswith("alexobrien"))
        self.assertTrue(account_body["address"].endswith("@euploading.com"))
        # В /token ушёл именно нормализованный адрес из ответа /accounts.
        token_url, token_body, _ = fake_client.post_calls[1]
        self.assertTrue(token_url.endswith("/token"))
        self.assertEqual(token_body["address"], "normalized@euploading.com")
        self.assertFalse(fake_client.closed)

    def test_create_retries_once_on_422_collision(self):
        fake_client = MailTmFakeClient(
            get_responses=[MailTmFakeResponse([{"domain": "euploading.com", "isActive": True}])],
            post_responses=[
                MailTmFakeResponse({"detail": "address already used"}, status_code=422),
                MailTmFakeResponse({"address": "alexross9999@euploading.com"}, status_code=201),
                MailTmFakeResponse({"token": "jwt-retry"}, status_code=200),
            ],
        )
        with mock.patch.object(temp_email.httpx, "Client", return_value=fake_client):
            inbox = temp_email.MailTmInbox.create("Alex", "Ross")

        self.assertEqual(inbox.address, "alexross9999@euploading.com")
        self.assertEqual(len(fake_client.post_calls), 3)

    def test_create_closes_client_on_error(self):
        fake_client = MailTmFakeClient(get_responses=[RuntimeError("network down")])
        with mock.patch.object(temp_email.httpx, "Client", return_value=fake_client):
            with self.assertRaises(RuntimeError):
                temp_email.MailTmInbox.create("Alex", "Ross")
        self.assertTrue(fake_client.closed)

    def test_messages_handles_html_list_and_extracts_link(self):
        fake_client = MailTmFakeClient(
            get_responses=[
                MailTmFakeResponse({"hydra:member": [{"id": "msg-1"}]}),
                MailTmFakeResponse(
                    {
                        "id": "msg-1",
                        "from": {"address": "verify@sheerid.com"},
                        "subject": "Verify your email",
                        "text": "",
                        "html": [
                            "<p>Click below:</p>",
                            f'<a href="https://services.sheerid.com/verify/{PROGRAM_ID}/?emailToken=tokHtmlList99">Verify</a>',
                        ],
                    }
                ),
            ]
        )
        inbox = temp_email.MailTmInbox("alex@euploading.com", "pw", "jwt", fake_client)
        token = inbox.wait_for_token(timeout=1, interval=0)
        self.assertEqual(token, "tokHtmlList99")
        self.assertIn("emailToken=tokHtmlList99", inbox.last_link)

    def test_provider_fallback_prefers_guerrilla_before_mailgw(self):
        tried = []

        def fake_mailtm(first, last, api_base=temp_email.MAILTM_API, provider_label=None):
            tried.append(provider_label or api_base)
            raise RuntimeError("down")

        sentinel = mock.Mock(address="fallback@sharklasers.com")

        def fake_guerrilla(first, last):
            tried.append("guerrilla")
            return sentinel

        with mock.patch.dict(
            "os.environ", {"TEMP_EMAIL_ENABLED": "1", "TEMP_EMAIL_PROVIDER": "mailtm"}
        ), mock.patch.object(
            temp_email.MailTmInbox, "create", side_effect=fake_mailtm
        ), mock.patch.object(
            temp_email.GuerrillaMailInbox, "create", side_effect=fake_guerrilla
        ):
            inbox = temp_email.create_inbox("Alex", "Ross")

        self.assertIs(inbox, sentinel)
        self.assertEqual(tried, ["mailtm", "guerrilla"])

    def test_proxy_is_disabled_by_default_for_temp_email(self):
        with mock.patch.dict(
            "os.environ",
            {"SHEERID_PROXY": "http://user:pass@127.0.0.1:8080", "TEMP_EMAIL_USE_PROXY": ""},
            clear=False,
        ):
            self.assertEqual(temp_email._proxy_kwargs(), {})

        with mock.patch.dict(
            "os.environ",
            {"SHEERID_PROXY": "http://user:pass@127.0.0.1:8080", "TEMP_EMAIL_USE_PROXY": "1"},
            clear=False,
        ):
            self.assertEqual(
                temp_email._proxy_kwargs(),
                {"proxy": "http://user:pass@127.0.0.1:8080"},
            )


class EmailLoopCompletionTests(unittest.TestCase):
    def _verifier(self):
        verifier = BaseSheerIDVerifier(
            verification_id=VERIFICATION_ID, program_id=PROGRAM_ID
        )
        verifier._new_attempt()
        verifier._http_client.close = lambda: None
        return verifier

    def test_emailed_token_is_submitted(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = "987654"
        calls = []

        def fake_request(method, url, body=None, timeout=None):
            calls.append((method, url, body))
            return (
                {"verificationId": VERIFICATION_ID, "currentStep": "docUpload", "errorIds": []},
                200,
            )

        verifier._request = fake_request
        data = verifier._complete_email_loop()
        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(calls, [
            (
                "POST",
                f"https://services.sheerid.com/rest/v2/verification/{VERIFICATION_ID}"
                "/step/emailLoop",
                {"emailToken": "987654"},
            )
        ])

    def test_closed_verification_stops_the_cancel_at_once(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = None
        verifier._verification_state = mock.Mock(
            return_value=(
                {
                    "verificationId": VERIFICATION_ID,
                    "currentStep": "error",
                    "errorIds": ["invalidStep"],
                },
                200,
            )
        )
        calls = []
        verifier._request = lambda *args, **kwargs: calls.append(args) or (
            {"currentStep": "error", "errorIds": ["invalidStep"]},
            400,
        )

        with self.assertRaises(SheerIDStepError):
            verifier._complete_email_loop()

        # One cancel, then the state read says error: no further attempts.
        self.assertEqual(len(calls), 1)

    def test_no_message_falls_back_to_the_cancel(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = None
        verifier._skip_email_loop = mock.Mock(return_value={"currentStep": "docUpload"})
        verifier._complete_email_loop()
        verifier._skip_email_loop.assert_called_once_with()

    def test_rejected_token_reports_the_reason(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = "000000"

        def fake_request(method, url, body=None, timeout=None):
            return (
                {
                    "verificationId": VERIFICATION_ID,
                    "currentStep": "error",
                    "errorIds": ["invalidEmailLoopToken"],
                },
                400,
            )

        verifier._request = fake_request
        with self.assertRaises(SheerIDStepError) as caught:
            verifier._complete_email_loop()
        self.assertIn("invalidEmailLoopToken", str(caught.exception))
        self.assertEqual(caught.exception.http_status, 400)

    def test_resend_reports_a_sent_email(self):
        verifier = self._verifier()
        verifier._request = lambda *args, **kwargs: ({"currentStep": "emailLoop"}, 204)
        self.assertEqual(verifier.resend_email_loop_token(), 204)

    def test_resend_reports_the_attempt_limit(self):
        verifier = self._verifier()
        verifier._request = lambda *args, **kwargs: (
            {"currentStep": "error", "errorIds": ["maxEmailLoopAttemptsExceeded"]},
            429,
        )
        self.assertEqual(verifier.resend_email_loop_token(), 429)

    def test_resend_uses_sheerids_retry_endpoint(self):
        verifier = self._verifier()
        calls = []

        def fake_request(method, url, body=None, timeout=None):
            calls.append((method, url))
            return ({"currentStep": "emailLoop"}, 204)

        verifier._request = fake_request
        verifier.resend_email_loop_token()
        self.assertEqual(
            calls,
            [
                (
                    "GET",
                    f"https://services.sheerid.com/rest/v2/verification/"
                    f"{VERIFICATION_ID}/step/emailLoop/retry",
                )
            ],
        )

    def test_collect_step_uses_the_inbox(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock(address="student@example.com")
        verifier._email_submitted_now = False
        verifier._verification_state = lambda: (
            {"verificationId": VERIFICATION_ID, "currentStep": "collectStudentPersonalInfo", "errorIds": []},
            200,
        )
        verifier._request = lambda *args, **kwargs: (
            {"verificationId": VERIFICATION_ID, "currentStep": "emailLoop", "errorIds": []},
            200,
        )
        verifier._complete_email_loop = mock.Mock(
            return_value={"verificationId": VERIFICATION_ID, "currentStep": "docUpload"}
        )
        verifier._skip_email_loop = mock.Mock()

        data, _ = verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertEqual(data["currentStep"], "docUpload")
        verifier._complete_email_loop.assert_called_once_with()
        verifier._skip_email_loop.assert_not_called()

    def test_collect_step_with_manual_email_token_provider_asks_user_directly(self):
        verifier = self._verifier()
        verifier.inbox = None
        verifier.email_token_provider = mock.Mock(return_value="248144")
        verifier._verification_state = lambda: (
            {"verificationId": VERIFICATION_ID, "currentStep": "collectStudentPersonalInfo", "errorIds": []},
            200,
        )
        verifier._request = lambda *args, **kwargs: (
            {"verificationId": VERIFICATION_ID, "currentStep": "emailLoop", "errorIds": []},
            200,
        )
        verifier._complete_email_loop = mock.Mock(
            return_value={"verificationId": VERIFICATION_ID, "currentStep": "docUpload"}
        )
        verifier._skip_email_loop = mock.Mock()
        verifier.prepare_email_inbox = mock.Mock()

        data, _ = verifier.submit_collect_step(
            "collectStudentPersonalInfo", {"firstName": "A", "email": "real@gmail.com"}
        )

        self.assertEqual(data["currentStep"], "docUpload")
        verifier._complete_email_loop.assert_called_once_with()
        verifier._skip_email_loop.assert_not_called()
        verifier.prepare_email_inbox.assert_not_called()

    def test_link_already_at_the_loop_still_cancels(self):
        verifier = self._verifier()
        verifier._verification_state = lambda: (
            {"verificationId": VERIFICATION_ID, "currentStep": "emailLoop", "errorIds": []},
            200,
        )
        verifier._skip_email_loop = mock.Mock(return_value={"currentStep": "docUpload"})
        verifier._complete_email_loop = mock.Mock()

        data, _ = verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertEqual(data["currentStep"], "docUpload")
        verifier._skip_email_loop.assert_called_once_with()
        verifier._complete_email_loop.assert_not_called()


class FakeImapConnection:
    """Лёгкая имитация imaplib.IMAP4_SSL для модульного тестирования ImapInbox."""

    def __init__(self, folders_data, *, fail_noop=False, abort_first_search=False):
        # folders_data: {"INBOX": {uid: raw_bytes, ...}, '"[Gmail]/Spam"': {...}}
        self.folders_data = folders_data
        self.fail_noop = fail_noop
        self.abort_first_search = abort_first_search
        self.selected = None
        self.selected_readonly = None
        self.logged_out = False
        self.fetch_specs = []
        self.selected_names = []

    def noop(self):
        if self.fail_noop:
            raise OSError("connection dropped")
        return "OK", [b"Success"]

    def select(self, mailbox, readonly=False):
        self.selected_names.append(mailbox)
        if mailbox in self.folders_data:
            self.selected = mailbox
            self.selected_readonly = readonly
            return "OK", [str(len(self.folders_data[mailbox])).encode("ascii")]
        return "NO", [b"Mailbox does not exist"]

    def uid(self, command, *args):
        cmd = command.upper()
        folder = self.folders_data.get(self.selected, {})
        if cmd == "SEARCH":
            if self.abort_first_search:
                self.abort_first_search = False
                raise OSError("EOF occurred")
            uids = sorted(folder.keys())
            payload = " ".join(str(u) for u in uids).encode("ascii")
            return "OK", [payload]
        if cmd == "FETCH":
            uid = int(args[0])
            spec = args[1]
            self.fetch_specs.append(spec)
            raw = folder.get(uid)
            if raw is None:
                return "NO", []
            return "OK", [(b"1 (RFC822)", raw), b")"]
        return "BAD", []

    def logout(self):
        self.logged_out = True
        return "BYE", [b"Logging out"]


def _raw_email(
    *,
    sender="verify@sheerid.com",
    to="student+tag1@gmail.com",
    subject="Get verified for Google One",
    html_body="",
    text_body="",
    extra_headers=None,
) -> bytes:
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    if html_body and text_body:
        msg = MIMEMultipart("alternative")
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))
    elif html_body:
        msg = MIMEText(html_body, "html", "utf-8")
    else:
        msg = MIMEText(text_body or "", "plain", "utf-8")
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    for k, v in (extra_headers or {}).items():
        msg[k] = v
    return msg.as_bytes()


class ImapInboxTests(unittest.TestCase):
    def test_infer_host_for_common_providers(self):
        self.assertEqual(temp_email._infer_imap_host("user@gmail.com"), "imap.gmail.com")
        self.assertEqual(
            temp_email._infer_imap_host("user@outlook.com"), "outlook.office365.com"
        )
        self.assertEqual(temp_email._infer_imap_host("user@yandex.ru"), "imap.yandex.ru")
        self.assertEqual(temp_email._infer_imap_host("user@custom.example"), "")

    def test_build_address_modes(self):
        addr, match, mode = temp_email.ImapInbox.build_address(
            user="mybox@gmail.com", first_name="Ada", last_name="Lovelace", mode="plus"
        )
        self.assertEqual(mode, "plus")
        self.assertTrue(match)
        self.assertTrue(addr.startswith("mybox+ada"))
        self.assertTrue(addr.endswith("@gmail.com"))

        addr_c, match_c, mode_c = temp_email.ImapInbox.build_address(
            user="inbox@gmail.com",
            first_name="Ada",
            last_name="Lovelace",
            catchall_domain="students.example.com",
        )
        self.assertEqual(mode_c, "catchall")
        self.assertTrue(match_c)
        self.assertTrue(addr_c.startswith("ada.lovelace"))
        self.assertTrue(addr_c.endswith("@students.example.com"))

        addr_b, match_b, mode_b = temp_email.ImapInbox.build_address(
            user="mybox@gmail.com", mode="base"
        )
        self.assertEqual((addr_b, match_b, mode_b), ("mybox@gmail.com", False, "base"))

    def test_ignores_old_messages_and_filters_by_recipient_across_folders(self):
        old_mail = _raw_email(
            to="mybox+tagA@gmail.com",
            text_body=f"https://services.sheerid.com/verify/{PROGRAM_ID}/?emailToken=oldtoken999",
        )
        other_session_mail = _raw_email(
            to="mybox+other@gmail.com",
            text_body=f"https://services.sheerid.com/verify/{PROGRAM_ID}/?emailToken=wrongtok888",
        )
        target_mail = _raw_email(
            to="mybox+tagA@gmail.com",
            text_body="Plain fallback without link",
            html_body=(
                f'<a href="https://services.sheerid.com/verify/{PROGRAM_ID}/'
                f'?verificationId={VERIFICATION_ID}&amp;emailToken=freshTok777">Verify</a>'
            ),
        )
        folders = {
            "INBOX": {10: old_mail},
            '"[Gmail]/Spam"': {},
        }
        conn = FakeImapConnection(folders)
        inbox = temp_email.ImapInbox(
            "mybox+tagA@gmail.com",
            host="imap.gmail.com",
            port=993,
            user="mybox@gmail.com",
            password="app-password",
            folders=("INBOX", "[Gmail]/Spam"),
            match_recipient=True,
            mark_seen=False,
            conn_factory=lambda: conn,
        )
        inbox._capture_baseline()
        self.assertEqual(inbox._last_uid["INBOX"], 10)
        # Старое письмо до старта не должно подхватываться.
        self.assertIsNone(inbox.wait_for_token(timeout=0, interval=0))

        # Приходят письмо для другой сессии в INBOX и наше письмо в [Gmail]/Spam.
        folders["INBOX"][11] = other_session_mail
        folders['"[Gmail]/Spam"'][5] = target_mail

        token = inbox.wait_for_token(timeout=1, interval=0)
        self.assertEqual(token, "freshTok777")
        self.assertIn("emailToken=freshTok777", inbox.last_link)
        self.assertTrue(all(spec == "(BODY.PEEK[])" for spec in conn.fetch_specs))
        self.assertTrue(conn.selected_readonly)
        inbox.close()
        self.assertTrue(conn.logged_out)

    def test_reconnects_after_connection_drop(self):
        mail = _raw_email(
            to="mybox@gmail.com",
            text_body=f"https://services.sheerid.com/verify/{PROGRAM_ID}/?emailToken=reconn1234",
        )
        folders = {"INBOX": {}}
        conns = [
            FakeImapConnection(folders),
            FakeImapConnection(folders),
        ]
        created = []

        def factory():
            c = conns.pop(0)
            created.append(c)
            return c

        inbox = temp_email.ImapInbox(
            "mybox@gmail.com",
            host="imap.gmail.com",
            port=993,
            user="mybox@gmail.com",
            password="app-password",
            match_recipient=False,
            conn_factory=factory,
        )
        inbox._capture_baseline()
        # Имитируем разрыв соединения на первом опросе после baseline.
        created[0].abort_first_search = True
        folders["INBOX"][1] = mail
        # Первая попытка упадёт на abort_first_search, wait_for_token переподключится и прочитает письмо.
        token = inbox.wait_for_token(timeout=2, interval=0.01)
        self.assertEqual(token, "reconn1234")
        self.assertEqual(len(created), 2)
        self.assertTrue(created[0].logged_out)

    def test_create_inbox_imap_does_not_silently_fallback_by_default(self):
        with mock.patch.dict(
            "os.environ",
            {"TEMP_EMAIL_ENABLED": "1", "TEMP_EMAIL_PROVIDER": "imap"},
            clear=False,
        ), mock.patch.object(
            temp_email.ImapInbox, "create", side_effect=RuntimeError("auth failed")
        ), mock.patch.object(
            temp_email.GuerrillaMailInbox, "create"
        ) as guerrilla_mock:
            self.assertIsNone(temp_email.create_inbox("Ada", "Lovelace"))
            guerrilla_mock.assert_not_called()

    def test_verifier_close_closes_imap_inbox(self):
        verifier = BaseSheerIDVerifier(
            verification_id=VERIFICATION_ID, program_id=PROGRAM_ID
        )
        closed = []
        verifier.inbox = mock.Mock()
        verifier.inbox.close.side_effect = lambda: closed.append(True)
        verifier.close()
        self.assertEqual(closed, [True])
        self.assertIsNone(verifier.inbox)


if __name__ == "__main__":
    unittest.main()
