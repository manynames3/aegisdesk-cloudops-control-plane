"""OAuth access-token verifier with a fixed issuer, JWKS endpoint and client allowlist."""

import threading
import time

import httpx
import jwt

from .config import trust


class Verifier:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.keys = {}
        self.until = 0
        self.retry_at = 0

    def keys_now(self):
        with self.lock:
            if time.monotonic() >= self.until:
                if time.monotonic() < self.retry_at:
                    raise OSError("identity_unavailable")
                try:
                    r = httpx.get(
                        self.config.identity.jwks_url,
                        trust_env=False,
                        timeout=2,
                        verify=trust(self.config.identity.private_ca),
                    )
                    r.raise_for_status()
                    keys = {
                        k["kid"]: jwt.PyJWK.from_dict(k, algorithm="RS256").key
                        for k in r.json()["keys"]
                        if k.get("kty") == "RSA"
                        and k.get("use", "sig") == "sig"
                        and k.get("alg", "RS256") == "RS256"
                    }
                    if not keys:
                        raise ValueError()
                except (
                    OSError,
                    httpx.HTTPError,
                    ValueError,
                    KeyError,
                    TypeError,
                    AttributeError,
                    jwt.PyJWTError,
                ):
                    self.retry_at = time.monotonic() + 2
                    raise OSError("identity_unavailable") from None
                self.keys = keys
                self.until = time.monotonic() + 60
            return self.keys

    def verify(self, token, reviewer=False):
        from .core import Blocked, Principal

        i = self.config.identity
        audience = i.reviewer_audience if reviewer else self.config.origin + "/mcp"
        if len(token) > 12288:
            raise Blocked("unauthorized")
        try:
            key = self.keys_now()[jwt.get_unverified_header(token)["kid"]]
            c = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=i.issuer,
                audience=audience,
                options={"require": ["exp", "iat", "sub", "iss", "aud", "azp"]},
            )
            if (
                type(c["exp"]) is not int
                or type(c["iat"]) is not int
                or not 0 < c["exp"] - c["iat"] <= i.max_token_seconds
            ):
                raise ValueError()
            if reviewer and i.reviewer_acr and c.get("acr") != i.reviewer_acr:
                raise ValueError()
            if c.get("typ") != "Bearer" or c["aud"] not in (audience, [audience]):
                raise ValueError()
            g = next(
                g
                for g in i.grants
                if g.subject == c["sub"]
                and g.client == c["azp"]
                and (g.scope == "reviewer") == reviewer
            )
            if reviewer:
                from .simulations import Human

                return Human(
                    subject=g.subject,
                    team=g.team,
                    environments=g.environments,
                    role="manager",
                    expires=c["exp"],
                    issued_at=c["iat"],
                    client=g.client,
                )
            return Principal(
                subject=g.subject,
                team=g.team,
                environments=g.environments,
                client=g.client,
                scope=g.scope,
                role="manager" if g.scope == "audit" else "employee",
                expires=c["exp"],
                issued_at=c["iat"],
            )
        except (ValueError, TypeError, KeyError, StopIteration, jwt.PyJWTError):
            raise Blocked("unauthorized") from None
