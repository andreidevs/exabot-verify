# SheerID intake forensics: terminal decisions, burned identities, document checks

Ported from the detection-engineering work in `fperera123/sheerid`
(`reports/sheerid_service_map.md`, `reports/defensive_playbook.md`,
`detection_engineering/sigma/forged_document_intake.yml`, `tools/doc_forensics.py`),
re-validated against this bot's flow (rendered PNG student card + CapSolver
Turnstile token, single document per submission).

## How SheerID decides (2026 intake stack)

The public page is SSR + a client-side JS state machine (`@sheerid/jslib`,
React); every decision is made server-side (JBoss RESTEasy). Observed layers,
in evaluation order:

| Layer | Trigger | Consequence |
| --- | --- | --- |
| L1 CAPTCHA | Cloudflare Turnstile on `collectStudentPersonalInfo` | `invalidCaptchaToken` (HTTP 400) without a token |
| L2 Fingerprinting | `useFingerprinting: true` in the step metadata | browser/UA/cookie mismatch → `fraudRulesReject` |
| L3 Feature flags | `_launchDarklyUserTargeting: true` | rules are **hot-switched server-side**; "it worked yesterday" proves nothing |
| L4 Identity rules | email + IP + fingerprint + name/birth-date combination | `fraudRulesReject` — decided **when the personal info is persisted**, ~30 s before the email link is even clicked |
| L5 Document rules | PDF/image forensics at `completeDocUpload` | `DOCUMENT_LIKELY_FRAUD`; second strike → `docReviewLimitExceeded` |
| L6 Program caps | per-user verification quota | `verificationLimitExceeded` |
| L7 Human review | borderline cases | `pending` with `estimatedReviewTime` |

Key operational consequence: **document quality cannot rescue a rejected
identity**, and identity quality cannot rescue a rejected document. The two
gates are scored independently, at different steps.

## Terminal error codes

`utils/sheerid_base.py` marks a `verificationId` as *burned* (no more retries
on it) when SheerID returns any of:

- `fraudRulesReject` — identity-level; the same name/email/IP/fingerprint
  combination will fail again. Start a fresh identity, not a fresh request.
- `verificationLimitExceeded` — per-user program cap; only a different account
  (or a later window) clears it.
- `docReviewLimitExceeded` — two `DOCUMENT_LIKELY_FRAUD` rejections on this
  verification; the document set is exhausted.

Non-terminal codes (`invalidCaptchaToken`, transient 5xx) keep the old
retry behaviour.

## Locale pitfall

The program whitelist accepts bare locale codes only: `?locale=ja` works,
`?locale=ja-JP` silently falls back to `en-US` (and re-renders the whole flow
in a different language than the submitted `locale` field expects). When
targeting a non-English program, submit `locale` values that exist in the
whitelist.

## What actually separates genuine from synthetic documents

Metadata rules (Producer/Creator strings, CreationDate, EXIF) are **useless
against cloned provenance** — a forger re-saves a genuine sample's metadata.
The signals that survived contact with real rejections:

1. **Image-level geometry** — stamp/ink color counts, pen-pressure variance,
   scanner noise floor. A bitmap upscaled from 100 dpi has a flat noise floor;
   a real scan does not.
2. **Cross-document logic** — university ↔ address state consistency, student
   ID number format regexes, barcode/QR decodability, date coherence between
   transcript and enrollment certificate.
3. **Rate** — batch submissions sharing identical `CreationDate` (to the
   second) or byte-identical document hashes.

Classic `DOCUMENT_LIKELY_FRAUD` tells seen in the wild: 100 dpi bitmap PDFs
with no text layer, missing `/Producer`+`/Creator`, non-standard page boxes
(612×792, 614.88×793.44), no EXIF on a "scan", U+25A1 tofu instead of ✓,
footers reading "electronically generated", dates that disagree across
documents.

## `utils/doc_forensics.py` — what this bot checks pre-upload

Advisory only (`inspect_student_card` never raises; findings are logged and
attached to the verification result as `doc_forensics`). Calibrated for
**Playwright-rendered HTML cards**, not scans — so scan tells (no EXIF, flat
8×8 blocks) are reported as features, never verdicts:

- **Errors**: extension vs magic-bytes mismatch; blank render (ink ratio
  < 0.2 %); degenerate capture (< 200×100 px); unanalysable bytes.
- **Warnings**: heavy ink (> 50 %); near-monochrome render (< 5 distinct ink
  colors — template lost its logo/assets); byte-identical document submitted
  recently (batch risk, 256-hash rolling window); identity inconsistencies —
  age outside 17–27, malformed names, email domain ≠ school domain (skipped
  for temporary-inbox emails, which are intentionally off-domain).
- **Features** (for calibration, not verdicts): PNG chunk list, pHYs/eXIf/iCCP
  presence, ink statistics; PDF branch (producer/creator, page box, text
  layer, notdef count) when pypdf is installed.

The identity warnings mirror L4: they fire on exactly the payload fields
SheerID scores at `collectStudentPersonalInfo` time, so a mistyped birth date
or an off-domain school email is caught **before** the CAPTCHA token (and
therefore solver credit) is spent.

## Retry hygiene change (same port)

The burned-identity mark in `utils/sheerid_base.py::_request` was extended
from `fraudRulesReject` alone to all three terminal codes above. Rationale:
all three are authoritative decisions about *this* verificationId; retrying
them re-spends solver credit for a guaranteed-fail response.