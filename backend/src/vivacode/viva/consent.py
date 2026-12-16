"""The consent text version (M9, design section 15 "Consent").

The text itself lives in the frontend (`messages/en.json`, `vivaConsent`) and
is shown on ST2. Change CONSENT_VERSION in the same pull request as any change
to that text, so each stored `VivaSession.consent_version` names the text the
student actually read. `POST /vivas/{id}/consent` refuses any other version.
"""

CONSENT_VERSION = "2026-11-v1"
