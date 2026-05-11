from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8)


class RegisterResponse(BaseModel):
    email: str
    totp_secret: str   # Raw base32 secret (D-03)
    totp_uri: str      # otpauth:// provisioning URI (D-01)
    totp_qr: str       # Base64-encoded PNG of QR code (D-01)


class LoginPasswordRequest(BaseModel):
    email: EmailStr
    password: str


class LoginPasswordResponse(BaseModel):
    session_token: str  # 256-bit URL-safe random token (D-11)
    expires_in: int     # Seconds until expiry (always 300)


class LoginTOTPRequest(BaseModel):
    session_token: str
    totp_code: str = Field(..., min_length=6, max_length=6)


class LoginTOTPResponse(BaseModel):
    access_token: str        # JWT, 15 min TTL (D-05)
    token_type: str = "bearer"
    refresh_token: str       # Opaque token, 7 day TTL (D-07)


class TokenRefreshRequest(BaseModel):
    refresh_token: str


class TokenRefreshResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class MeResponse(BaseModel):
    id: int
    email: str
    created_at: str     # ISO 8601 string (datetime.isoformat())
    totp_secret: str    # Returned on /me per D-03 (plaintext; HTTPS required in prod)
