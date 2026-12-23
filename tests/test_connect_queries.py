"""Ordinary pages connect without the database; page channels keep replay."""

import json
from urllib.parse import urlencode

import pytest
from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from channels_broadcast import get_channel_name_for_user
from channels_broadcast import settings as cn_settings
from channels_broadcast.auth import (
    IDENTITY_SESSION_KEY,
    SessionIdentityMiddlewareStack,
)
from channels_broadcast.models import Notification
from channels_broadcast.routing import websocket_urlpatterns
from channels_broadcast.security import issue_subscription_token
from tests.test_consumer_audience import _broadcast, _ws_received

pytestmark = pytest.mark.django_db(transaction=True)

NO_DB = {
    "SESSION_ENGINE": "django.contrib.sessions.backends.cache",
    "CHANNELS_BROADCAST_ENABLE_ANONYMOUS": True,
    "CHANNELS_BROADCAST_REPLAY_AUDIENCE_CHANNELS": False,
    "CHANNELS_BROADCAST_SESSION_IDENTITY": True,
    "CHANNELS_BROADCAST_SUBSCRIPTION_AUTHORIZER": (
        "tests.test_connect_queries._real_alice_only"
    ),
}


def _real_alice_only(user, channel_name):
    return isinstance(user, get_user_model()) and user.username == "alice"


@pytest.fixture
def alice():
    return get_user_model().objects.create_user(username="alice", password="x")


def _login(user):
    client = Client()
    client.force_login(user)
    return client


@database_sync_to_async
def _start_capture():
    # The consumer's sync code shares this thread, hence this connection.
    ctx = CaptureQueriesContext(connection)
    ctx.__enter__()
    return ctx


@database_sync_to_async
def _stop_capture(ctx):
    ctx.__exit__(None, None, None)
    return [q["sql"] for q in ctx.captured_queries]


async def _connect(client=None, **query):
    """Connect with the client's cookies; return (communicator, queries)."""
    app = SessionIdentityMiddlewareStack(URLRouter(websocket_urlpatterns))
    headers = []
    if client is not None:
        cookies = "; ".join(f"{k}={v.value}" for k, v in client.cookies.items())
        headers = [(b"cookie", cookies.encode())]
    path = "/asgi/notifications/" + (f"?{urlencode(query)}" if query else "")
    comm = WebsocketCommunicator(app, path, headers=headers)
    ctx = await _start_capture()
    try:
        connected, _ = await comm.connect()
    finally:
        queries = await _stop_capture(ctx)
    assert connected is True
    return comm, queries


@override_settings(**NO_DB)
async def test_anonymous_page_makes_no_queries():
    comm, queries = await _connect()
    assert queries == []
    await _broadcast(cn_settings.GROUP_ANONYMOUS, {"text": "hi"})
    assert (await _ws_received(comm))["text"] == "hi"
    await comm.disconnect()


@override_settings(**NO_DB)
async def test_logged_in_page_makes_no_queries_and_joins_user_channel(alice):
    client = await database_sync_to_async(_login)(alice)
    comm, queries = await _connect(client)
    assert queries == []
    await _broadcast(get_channel_name_for_user(alice), {"text": "for alice"})
    assert (await _ws_received(comm))["text"] == "for alice"
    await _broadcast(cn_settings.GROUP_AUTHENTICATED, {"text": "for all"})
    assert (await _ws_received(comm))["text"] == "for all"
    await comm.disconnect()


@pytest.mark.parametrize("how", ["extra", "token"])
@override_settings(**NO_DB)
async def test_result_ready_before_connect_is_still_delivered(alice, how):
    """The race: the task finishes before the browser opens the socket."""
    client = await database_sync_to_async(_login)(alice)
    await Notification.objects.acreate(channel_name="op-1", values={"url": "/done/"})
    if how == "extra":
        query = {"extraChannels": json.dumps(["op-1"])}
    else:
        query = {"subscription_token": issue_subscription_token(alice, ["op-1"])}
    comm, _ = await _connect(client, **query)
    assert (await _ws_received(comm))["url"] == "/done/"
    await comm.disconnect()


@override_settings(**NO_DB)
async def test_denied_page_channel_is_not_replayed():
    await Notification.objects.acreate(channel_name="op-1", values={"url": "/done/"})
    comm, _ = await _connect(extraChannels=json.dumps(["op-1"]))
    assert await _ws_received(comm) is None
    await comm.disconnect()


@override_settings(**{**NO_DB, "CHANNELS_BROADCAST_REPLAY_AUDIENCE_CHANNELS": True})
async def test_user_channel_is_replayed_by_default(alice):
    client = await database_sync_to_async(_login)(alice)
    await Notification.objects.acreate(
        channel_name=get_channel_name_for_user(alice), values={"text": "missed"}
    )
    comm, queries = await _connect(client)
    assert len(queries) == 1
    assert (await _ws_received(comm))["text"] == "missed"
    await comm.disconnect()


def _drop_identity(session):
    del session[IDENTITY_SESSION_KEY]


def _foreign_identity(session):
    session[IDENTITY_SESSION_KEY] = {"user_id": "999999", "username": "mallory"}


@pytest.mark.parametrize("spoil", [_drop_identity, _foreign_identity])
@override_settings(**NO_DB)
async def test_unusable_identity_falls_back_to_database(alice, spoil):
    @database_sync_to_async
    def _prepare():
        client = _login(alice)
        session = client.session
        spoil(session)
        session.save()
        return client

    comm, queries = await _connect(await _prepare())
    assert len(queries) == 1
    await _broadcast(get_channel_name_for_user(alice), {"text": "for alice"})
    assert (await _ws_received(comm))["text"] == "for alice"
    await comm.disconnect()


@override_settings(**NO_DB)
async def test_after_logout_old_cookie_is_anonymous(alice):
    @database_sync_to_async
    def _prepare():
        client = _login(alice)
        old = Client()
        old.cookies = client.cookies.copy()
        client.logout()
        return old

    comm, _ = await _connect(await _prepare())
    await _broadcast(get_channel_name_for_user(alice), {"text": "for alice"})
    assert await _ws_received(comm) is None
    await comm.disconnect()


def test_identity_is_not_stored_unless_enabled(alice):
    assert IDENTITY_SESSION_KEY not in _login(alice).session


@override_settings(CHANNELS_BROADCAST_SESSION_IDENTITY=True)
def test_login_without_request_is_ignored(alice):
    from django.contrib.auth.signals import user_logged_in

    user_logged_in.send(sender=type(alice), request=None, user=alice)
