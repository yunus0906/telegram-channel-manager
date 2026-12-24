from datetime import datetime, timezone
from hashlib import sha256

import pytest
from argon2 import PasswordHasher
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.db.models import Channel, Message
from app.main import create_app


@pytest.mark.asyncio
async def test_reviewed_items_require_group_scoped_credentials(tmp_path):
    settings = Settings(
        _env_file=None, data_root=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'publish.db').as_posix()}",
        admin_password_hash=PasswordHasher().hash("admin password"),
        session_secret="long-random-test-session-secret",
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with app.state.db.sessions() as session:
            channel = Channel(telegram_chat_id=-100123, title="Private", access_type="private")
            session.add(channel)
            await session.flush()
            session.add_all([
                Message(channel_id=channel.id, telegram_message_id=1,
                        message_date=datetime(2026, 1, 1, tzinfo=timezone.utc), text="First title\nBody", raw_metadata={}),
                Message(channel_id=channel.id, telegram_message_id=2,
                        message_date=datetime(2026, 2, 1, tzinfo=timezone.utc), text="Unreviewed", raw_metadata={}),
            ])
            await session.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            csrf = (await client.post("/api/v1/auth/login", json={"password": "admin password"})).json()["csrf_token"]
            admin_headers = {"X-CSRF-Token": csrf}
            resources = await client.post("/api/v1/api/groups", json={"name": "Resources", "slug": "resources"}, headers=admin_headers)
            other = await client.post("/api/v1/api/groups", json={"name": "Other", "slug": "other"}, headers=admin_headers)
            assert resources.status_code == 201
            assert other.status_code == 201
            group_id = resources.json()["id"]
            assert (await client.post("/api/v1/api/review/approve", json={
                "channel_id": "-100123", "message_ids": ["1"], "group_ids": [group_id],
            }, headers=admin_headers)).status_code == 200
            assert (await client.put("/api/v1/api/settings", json={"enabled": True}, headers=admin_headers)).status_code == 200
            credential = await client.post("/api/v1/api/clients", json={
                "name": "Website", "group_ids": [group_id], "allowed_origins": ["https://example.com"],
            }, headers=admin_headers)
            assert credential.status_code == 201
            key = credential.json()["api_key"]
            assert key

            assert (await client.get("/api/v1/public/resources")).status_code == 401
            assert (await client.get("/api/v1/public/other", headers={"X-API-Key": key})).status_code == 404
            listed = await client.get("/api/v1/public/resources", headers={"X-API-Key": key})
            assert listed.status_code == 200
            assert listed.json()["total"] == 1
            assert listed.json()["items"][0]["title"] == "First title"
            assert "telegram_chat_id" not in str(listed.json())
            assert (await client.get("/api/v1/public/resources", headers={
                "X-API-Key": key, "Origin": "https://example.com",
            })).status_code == 403

            exchange = await client.post("/api/v1/public/tokens", json={
                "group_slugs": ["resources"], "origin": "https://example.com",
            }, headers={"X-API-Key": key})
            assert exchange.status_code == 200
            bearer = {"Authorization": f"Bearer {exchange.json()['access_token']}", "Origin": "https://example.com"}
            browser_result = await client.get("/api/v1/public/resources", headers=bearer)
            assert browser_result.status_code == 200
            assert browser_result.headers["access-control-allow-origin"] == "https://example.com"
            assert browser_result.headers["cache-control"] == "no-store"
            assert (await client.get("/api/v1/public/resources", headers={
                **bearer, "Origin": "https://evil.example",
            })).status_code == 403
            from app.core.auth import AuthService
            from app.db.models import ApiAccessToken
            async with app.state.db.sessions() as session:
                token = await session.get(ApiAccessToken, AuthService.token_hash(exchange.json()["access_token"]))
                token.expires_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
                await session.commit()
            expired = await client.get("/api/v1/public/resources", headers=bearer)
            assert expired.status_code == 401
            assert expired.headers["access-control-allow-origin"] == "https://example.com"
            exchange = await client.post("/api/v1/public/tokens", json={
                "group_slugs": ["resources"], "origin": "https://example.com",
            }, headers={"X-API-Key": key})
            bearer = {"Authorization": f"Bearer {exchange.json()['access_token']}", "Origin": "https://example.com"}
            preflight = await client.options("/api/v1/public/resources", headers={
                "Origin": "https://example.com", "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            })
            assert preflight.status_code == 200
            assert preflight.headers["access-control-allow-headers"] == "Authorization"
            assert (await client.options("/api/v1/public/resources", headers={
                "Origin": "https://evil.example", "Access-Control-Request-Method": "GET",
            })).status_code == 403

            added_group = await client.post("/api/v1/api/review/approve", json={
                "channel_id": "-100123", "message_ids": ["1"], "group_ids": [other.json()["id"]],
            }, headers=admin_headers)
            assert added_group.status_code == 200
            published = await client.get("/api/v1/api/items", params={"group_id": group_id})
            assert published.json()["total"] == 1
            assert set(published.json()["items"][0]["group_ids"]) == {group_id, other.json()["id"]}

            again = await client.post("/api/v1/api/review/approve", json={
                "channel_id": "-100123", "message_ids": ["1"], "group_ids": [group_id],
            }, headers=admin_headers)
            assert again.status_code == 200
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": key})).json()["total"] == 1
            async with app.state.db.sessions() as session:
                message = await session.get(Message, 1)
                message.text = "Secret edit"
                await session.commit()
            queue = await client.get("/api/v1/api/review", params={"channel_id": "-100123", "status": "changed"})
            assert [item["message_id"] for item in queue.json()["items"]] == ["1"]
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": key})).json()["items"][0]["text"] == "First title\nBody"
            filtered = await client.get("/api/v1/public/resources", headers={"X-API-Key": key}, params={
                "date_from": "2026-01-02T00:00:00Z",
            })
            assert filtered.json()["total"] == 0
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": key}, params={
                "date_from": "2026-01-01T00:00:00",
            })).status_code == 422
            restored = await client.post("/api/v1/api/review/restore", json={
                "channel_id": "-100123", "message_ids": ["1"],
            }, headers=admin_headers)
            assert restored.status_code == 200
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": key})).json()["total"] == 0
            pending = await client.get("/api/v1/api/review", params={"channel_id": "-100123", "status": "pending"})
            assert any(item["message_id"] == "1" for item in pending.json()["items"])
            republished = await client.post("/api/v1/api/review/approve", json={
                "channel_id": "-100123", "message_ids": ["1"], "group_ids": [group_id],
            }, headers=admin_headers)
            assert republished.status_code == 200

            rotated = await client.post(f"/api/v1/api/clients/{credential.json()['id']}/rotate", headers=admin_headers)
            assert rotated.status_code == 200
            assert rotated.json()["api_key"] != key
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": key})).status_code == 401
            assert (await client.get("/api/v1/public/resources", headers=bearer)).status_code == 401
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": rotated.json()["api_key"]})).status_code == 200
            manual = await client.post("/api/v1/api/items", json={
                "title": "Manual entry", "summary": "Short", "text": "Details", "tags": ["guide"],
                "links": ["https://example.com/file"], "content_time": "2026-03-01T12:00:00Z",
                "group_ids": [group_id, other.json()["id"]],
            }, headers=admin_headers)
            assert manual.status_code == 201
            new_key = rotated.json()["api_key"]
            page = await client.get("/api/v1/public/resources", headers={"X-API-Key": new_key}, params={"page_size": 1})
            assert page.json()["total"] == 2
            assert page.json()["items"][0]["title"] == "Manual entry"
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": new_key}, params={
                "type": "image",
            })).json()["total"] == 0
            assert (await client.delete(f"/api/v1/api/items/{manual.json()['id']}/groups/{group_id}",
                                        headers=admin_headers)).status_code == 200
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": new_key})).json()["total"] == 1
            assert (await client.get("/api/v1/api/items", params={"group_id": other.json()["id"]})).json()["total"] == 1
            await client.put("/api/v1/api/settings", json={"enabled": True, "rate_limit_per_minute": 1}, headers=admin_headers)
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": new_key})).status_code == 429
            await client.put("/api/v1/api/settings", json={"enabled": True}, headers=admin_headers)
            assert (await client.put(f"/api/v1/api/groups/{group_id}", json={
                "name": "Resources", "description": "", "enabled": False,
            }, headers=admin_headers)).status_code == 200
            assert (await client.get("/api/v1/public/resources", headers={"X-API-Key": new_key})).status_code == 404
            logs = await client.get("/api/v1/api/logs")
            assert logs.status_code == 200
            assert any(entry["status_code"] == 404 for entry in logs.json()["items"])


@pytest.mark.asyncio
async def test_media_requires_download_and_purge_unpublishes(tmp_path):
    from app.db.models import MediaFile
    settings = Settings(_env_file=None, data_root=tmp_path,
                        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'media-publish.db').as_posix()}",
                        admin_password_hash=PasswordHasher().hash("admin password"),
                        session_secret="long-random-test-session-secret")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with app.state.db.sessions() as session:
            channel = Channel(telegram_chat_id=-100333, title="Source", access_type="private")
            session.add(channel)
            await session.flush()
            session.add(Message(channel_id=channel.id, telegram_message_id=8,
                                message_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
                                text="A photo", media_type="photo", raw_metadata={}))
            await session.commit()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            csrf = (await client.post("/api/v1/auth/login", json={"password": "admin password"})).json()["csrf_token"]
            headers = {"X-CSRF-Token": csrf}
            group = (await client.post("/api/v1/api/groups", json={"name": "Photos", "slug": "photos"}, headers=headers)).json()
            approval = {"channel_id": "-100333", "message_ids": ["8"], "group_ids": [group["id"]]}
            assert (await client.post("/api/v1/api/review/approve", json=approval, headers=headers)).status_code == 409
            path = tmp_path / "media" / "image.jpg"
            path.parent.mkdir()
            path.write_bytes(b"photo content")
            async with app.state.db.sessions() as session:
                session.add(MediaFile(channel_id=channel.id, telegram_message_id=8, original_filename="image.jpg",
                                      relative_path="media/image.jpg", mime_type="image/jpeg", size_bytes=13,
                                      checksum=sha256(b"photo content").hexdigest(), status="completed"))
                await session.commit()
            assert (await client.post("/api/v1/api/review/approve", json=approval, headers=headers)).status_code == 200
            await client.put("/api/v1/api/settings", json={"enabled": True}, headers=headers)
            key = (await client.post("/api/v1/api/clients", json={
                "name": "Reader", "group_ids": [group["id"]], "allowed_origins": ["https://example.com"],
            }, headers=headers)).json()["api_key"]
            result = await client.get("/api/v1/public/photos", headers={"X-API-Key": key})
            media_path = result.json()["items"][0]["media"]["download_path"]
            assert (await client.get(media_path, headers={"X-API-Key": key})).content == b"photo content"
            path.write_bytes(b"changed content")
            assert (await client.get(media_path, headers={"X-API-Key": key})).status_code == 409
            path.write_bytes(b"photo content")
            assert (await client.post("/api/v1/channels/-100333/purge", json={
                "confirm_telegram_chat_id": "-100333",
            }, headers=headers)).status_code == 200
            assert (await client.get("/api/v1/public/photos", headers={"X-API-Key": key})).json()["total"] == 0
