"""Verify Cloudflare Access identity at the separate admin origin."""
import os
import re
from pathlib import Path


def _verify(assertion, issuer, audience):
    import jwt

    jwks = jwt.PyJWKClient(issuer + "/cdn-cgi/access/certs", timeout=5)
    key = jwks.get_signing_key_from_jwt(assertion)
    return jwt.decode(
        assertion, key.key, algorithms=["RS256"], audience=audience, issuer=issuer,
        options={"require": ["email", "exp", "iat", "iss", "aud", "sub"]},
    )


def authorized(headers):
    """Accept only the signed email for this application. Never trust a bare header."""
    try:
        assertion = headers.get("Cf-Access-Jwt-Assertion", "")
        team = os.environ["SCIWEAVER_ACCESS_TEAM"]
        audience = os.environ["SCIWEAVER_ACCESS_AUD"]
        if not assertion or not audience or not re.fullmatch(r"[a-z0-9-]+", team):
            return False
        claims = _verify(assertion, f"https://{team}.cloudflareaccess.com", audience)
        emails = Path(os.environ["SCIWEAVER_ADMIN_FILE"]).read_text(encoding="utf-8-sig")
        allowed = {line.strip().lower() for line in emails.splitlines() if line.strip()}
        email = claims["email"].strip().lower()
        return bool(email and "@" in email and email in allowed)
    except Exception:
        return False
