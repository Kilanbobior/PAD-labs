"""Auth Service — учётные записи, пароли, выпуск и отзыв JWT.

Публикует: user.registered
Подписки:  нет
БД:        auth_db (accounts, refresh_tokens, signing_keys, outbox)"""
import logging

from fastapi import FastAPI
from sqlalchemy import select

from app.config import settings
from app.crypto import hash_password, new_keypair
from app.models import Account, Base, SigningKey
from app.routes import router
from shop_common.app import ServiceSpec, create_service_app
from shop_common.security import LocalKeyProvider

log = logging.getLogger("auth")
keys = LocalKeyProvider()


async def startup(app: FastAPI) -> None:
    async with app.state.sessionmaker() as s:
        # ключ подписи: создаётся один раз и хранится в auth_db
        active = (await s.execute(select(SigningKey).where(SigningKey.active.is_(True)))).scalars().all()
        if not active:
            kid, priv, pub = new_keypair()
            s.add(SigningKey(kid=kid, private_pem=priv, public_pem=pub))
            await s.commit()
            active = (await s.execute(select(SigningKey).where(SigningKey.active.is_(True)))).scalars().all()
            log.info("signing key generated", extra={"kid": kid})
        keys.keys = {k.kid: k.public_pem for k in active}
        # администратор магазина
        email = settings.admin_email.lower()
        if not await s.scalar(select(Account.id).where(Account.email == email)):
            acc = Account(email=email, password_hash=hash_password(settings.admin_password), role="admin")
            s.add(acc)
            await s.flush()
            app.state.outbox.add(s, "user.registered", {"user_id": str(acc.id), "email": email,
                                                        "full_name": settings.admin_name, "role": "admin"})
            await s.commit()
            log.info("admin account created", extra={"email": email})


def build(bus=None) -> FastAPI:
    app = create_service_app(ServiceSpec(
        settings=settings, title="Auth Service",
        description="Регистрация, вход, JWT (RS256), refresh-токены, роли.",
        base=Base, on_startup=startup, key_provider=keys, bus=bus))
    app.include_router(router)
    return app


app = build()
