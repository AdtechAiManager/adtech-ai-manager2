"""Single-admin email/password auth with JWT httpOnly cookies."""
import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

JWT_ALGORITHM = "HS256"
ACCESS_MINUTES = 60
REFRESH_DAYS = 7
MAX_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


class LoginIn(BaseModel):
    email: str
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=128)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


def _secret() -> str:
    return os.environ["JWT_SECRET"]


def _token(email: str, kind: str, delta: timedelta) -> str:
    payload = {"sub": email, "type": kind, "exp": datetime.now(timezone.utc) + delta}
    return jwt.encode(payload, _secret(), algorithm=JWT_ALGORITHM)


def _set_cookies(response: Response, email: str) -> None:
    common = {"httponly": True, "secure": True, "samesite": "lax", "path": "/"}
    response.set_cookie("access_token", _token(email, "access", timedelta(minutes=ACCESS_MINUTES)), max_age=ACCESS_MINUTES * 60, **common)
    response.set_cookie("refresh_token", _token(email, "refresh", timedelta(days=REFRESH_DAYS)), max_age=REFRESH_DAYS * 86400, **common)


def _decode(token: str, kind: str) -> str:
    try:
        payload = jwt.decode(token, _secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(401, "Sessione scaduta") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(401, "Token non valido") from exc
    if payload.get("type") != kind:
        raise HTTPException(401, "Token non valido")
    return payload["sub"]


def _public_user(user: dict) -> dict:
    return {"email": user["email"], "name": user.get("name", "Admin"), "role": user.get("role", "admin")}


def build_auth(db):
    router = APIRouter(prefix="/api/auth")

    async def require_user(request: Request) -> dict:
        token = request.cookies.get("access_token")
        if not token:
            header = request.headers.get("Authorization", "")
            token = header[7:] if header.startswith("Bearer ") else None
        if not token:
            raise HTTPException(401, "Accesso richiesto")
        email = _decode(token, "access")
        user = await db.users.find_one({"email": email}, {"_id": 0, "password_hash": 0})
        if not user:
            raise HTTPException(401, "Utente non trovato")
        return user

    async def seed_admin() -> None:
        await db.users.create_index("email", unique=True)
        await db.login_attempts.create_index("identifier", unique=True)
        email = os.environ["ADMIN_EMAIL"].strip().lower()
        if not await db.users.find_one({"email": email}):
            await db.users.insert_one({
                "email": email,
                "password_hash": hash_password(os.environ["ADMIN_PASSWORD"]),
                "name": "Admin",
                "role": "admin",
                "created_at": datetime.now(timezone.utc).isoformat(),
            })

    @router.post("/login")
    async def login(body: LoginIn, request: Request, response: Response):
        email = body.email.strip().lower()
        # last hop is appended by our ingress; earlier entries are client-controlled
        xff = request.headers.get("x-forwarded-for", "")
        ip = xff.split(",")[-1].strip() if xff else (request.client.host if request.client else "?")
        limits = {f"{ip}:{email}": MAX_ATTEMPTS, f"email:{email}": MAX_ATTEMPTS * 4}
        now = datetime.now(timezone.utc)
        attempts = {a["identifier"]: a async for a in db.login_attempts.find({"identifier": {"$in": list(limits)}})}
        for a in attempts.values():
            if a.get("locked_until") and datetime.fromisoformat(a["locked_until"]) > now:
                raise HTTPException(429, "Troppi tentativi. Riprova tra 15 minuti.")
        user = await db.users.find_one({"email": email})
        if not user or not verify_password(body.password, user["password_hash"]):
            for identifier, limit in limits.items():
                count = attempts.get(identifier, {}).get("count", 0) + 1
                upd = {"identifier": identifier, "count": count}
                if count >= limit:
                    upd = {"identifier": identifier, "count": 0, "locked_until": (now + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()}
                await db.login_attempts.update_one({"identifier": identifier}, {"$set": upd}, upsert=True)
            raise HTTPException(401, "Email o password non corretti")
        await db.login_attempts.delete_many({"identifier": {"$in": list(limits)}})
        _set_cookies(response, email)
        return _public_user(user)

    @router.post("/refresh")
    async def refresh(request: Request, response: Response):
        token = request.cookies.get("refresh_token")
        if not token:
            raise HTTPException(401, "Accesso richiesto")
        email = _decode(token, "refresh")
        user = await db.users.find_one({"email": email}, {"_id": 0})
        if not user:
            raise HTTPException(401, "Utente non trovato")
        _set_cookies(response, email)
        return _public_user(user)

    @router.post("/logout")
    async def logout(response: Response):
        response.delete_cookie("access_token", path="/")
        response.delete_cookie("refresh_token", path="/")
        return {"ok": True}

    @router.get("/me")
    async def me(request: Request):
        return _public_user(await require_user(request))

    @router.post("/change-password")
    async def change_password(body: ChangePasswordIn, request: Request):
        user = await require_user(request)
        doc = await db.users.find_one({"email": user["email"]})
        if not verify_password(body.current_password, doc["password_hash"]):
            raise HTTPException(400, "Password attuale non corretta")
        await db.users.update_one({"email": user["email"]}, {"$set": {"password_hash": hash_password(body.new_password)}})
        return {"ok": True}

    return router, require_user, seed_admin
