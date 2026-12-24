import pytest

from app.core.auth import AuthService, RateLimiter
from app.db.models import Base
from app.db.session import Database


@pytest.mark.asyncio
async def test_admin_session_requires_correct_password_and_can_be_revoked(settings):
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    auth = AuthService(settings, db.sessions)
    assert await auth.login("wrong password") is None
    token = await auth.login("admin password")
    assert token is not None
    assert await auth.valid(token)
    assert auth.csrf(token) != auth.csrf("another-token")
    await auth.logout(token)
    assert not await auth.valid(token)
    await db.close()


def test_rate_limiter_blocks_excess_requests():
    limiter = RateLimiter()
    assert limiter.allow("login:local", 2, 60)
    assert limiter.allow("login:local", 2, 60)
    assert not limiter.allow("login:local", 2, 60)
    assert limiter.allow("login:other", 2, 60)
