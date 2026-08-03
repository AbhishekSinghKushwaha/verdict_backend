import jwt
from jwt import PyJWKClient
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.core.config import get_settings

bearer = HTTPBearer(auto_error=False)
settings = get_settings()

# JWKS endpoint is derived from the project URL. PyJWKClient caches
# the fetched signing keys in-process, so this is a one-time fetch.
_jwks = PyJWKClient(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json")


class AuthContext:
    def __init__(self, user_id: str, org_id: str):
        self.user_id = user_id
        self.org_id = org_id


async def get_auth(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> AuthContext:
    if creds is None:
        raise HTTPException(401, "Missing bearer token")
    token = creds.credentials
    try:
        # Pick the right public key for THIS token from the JWKS set
        signing_key = _jwks.get_signing_key_from_jwt(token).key
        payload = jwt.decode(
            token,
            signing_key,
            algorithms=["ES256"],          # asymmetric ECC P-256
            audience="authenticated",
        )
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"Invalid token: {e}")

    org_id = payload.get("org_id") or payload.get("app_metadata", {}).get("org_id")
    if not org_id:
        raise HTTPException(403, "Token has no org claim")
    return AuthContext(user_id=payload["sub"], org_id=org_id)