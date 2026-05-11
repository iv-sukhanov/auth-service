import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dependencies import get_db
from app.models.user import User

# HTTPBearer with auto_error=True returns 401 automatically if
# Authorization header is missing or not "Bearer <token>" format.
_security = HTTPBearer(auto_error=True)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(_security),
    db: Session = Depends(get_db),
) -> User:
    """Extract and validate JWT from Authorization: Bearer header.

    Returns the User ORM object for the authenticated user.

    Security (D-06, CLAUDE.md):
    - algorithms=["HS256"] is ALWAYS passed to jwt.decode().
    - The token header's 'alg' claim is NEVER trusted.
    - ExpiredSignatureError and InvalidTokenError both map to 401 —
      never reveal why the token was rejected (AUTH-10).

    Raises:
        HTTPException 401: Token missing, invalid, tampered, or expired.
        HTTPException 404: User ID from token not found in database.
    """
    token = credentials.credentials

    try:
        # D-06: explicit algorithm validation — never derive from token header
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],  # ["HS256"]
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )

    # Extract user_id from 'sub' claim (D-05: sub = str(user_id))
    user_id_str: str | None = payload.get("sub")
    if not user_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )

    try:
        user_id = int(user_id_str)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )

    # Query database — return 404 if user was deleted after token issuance
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return user
