"""Auth API: register / login / me."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.deps import get_current_user
from app.auth.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.db.models import SystemConfig, User
from app.db.session import get_session_factory

router = APIRouter(tags=["auth"])


class RegisterBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=6, max_length=128)
    username: str | None = Field(default=None, max_length=50)


class LoginBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=1, max_length=128)


def _user_dict(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "username": user.username,
        "is_active": bool(user.is_active),
    }


@router.post("/auth/register")
def register(body: RegisterBody) -> dict:
    email = body.email.strip().lower()
    username = (body.username or email.split("@")[0]).strip()[:50] or "user"
    db = get_session_factory()()
    try:
        cfg = db.execute(select(SystemConfig).limit(1)).scalar_one_or_none()
        if cfg is not None and cfg.is_allow_register is False:
            raise HTTPException(status_code=403, detail="Registration disabled")

        exists = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if exists is not None:
            raise HTTPException(
                status_code=409,
                detail="该邮箱已注册，请切换到「登录」使用原密码。",
            )

        # username unique — append suffix if taken
        base = username
        n = 0
        while db.execute(select(User).where(User.username == username)).scalar_one_or_none():
            n += 1
            username = f"{base}{n}"[:50]

        user = User(
            email=email,
            username=username,
            password_hash=hash_password(body.password),
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        token = create_access_token(user_id=user.id, email=user.email)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}
    finally:
        db.close()


@router.post("/auth/login")
def login(body: LoginBody) -> dict:
    email = body.email.strip().lower()
    db = get_session_factory()()
    try:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None or not verify_password(body.password, user.password_hash):
            raise HTTPException(status_code=401, detail="邮箱或密码错误")
        if user.is_active is False:
            raise HTTPException(status_code=403, detail="账号已禁用")
        # Upgrade shared-DB bcrypt hashes to our PBKDF2 format after successful login
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(body.password)
            db.commit()
            db.refresh(user)
        token = create_access_token(user_id=user.id, email=user.email)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}
    finally:
        db.close()


@router.get("/auth/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return _user_dict(user)
