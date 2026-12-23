"""Websocket authentication that stays off the database on ordinary pages.

:class:`channels.auth.AuthMiddleware` loads the user row for every websocket.
A site that opens a socket on every page pays that query on every page view,
although an ordinary page needs only two facts: *is somebody logged in* and
*what is their per-user channel called*. Both fit in the session.

With ``CHANNELS_BROADCAST_SESSION_IDENTITY = True`` the login handler below
stores the username in the session, and :class:`SessionIdentityMiddleware`
builds ``scope["user"]`` from it. Combined with a session backend that does
not use the database (cache, signed cookies), such a connection makes no
query at all.

The real user is still loaded from the database when

* the page asks for its own channels (``?extraChannels=`` or
  ``?subscription_token=``) — the authorizer needs a real user, or
* the session holds no usable identity (e.g. it predates the setting).

Trade-off: on ordinary pages the session auth hash and ``is_active`` are not
re-checked. After a password change, another browser's old session keeps
receiving that user's live messages until its next HTTP request ends it.
Logging out removes the identity together with the session.
"""

from channels.auth import AuthMiddleware, get_user
from channels.db import database_sync_to_async
from channels.sessions import CookieMiddleware, SessionMiddleware
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.auth.models import AnonymousUser

from channels_broadcast import settings as cn_settings
from channels_broadcast.security import requests_page_channels

IDENTITY_SESSION_KEY = "_channels_broadcast_identity"


class SessionUser:
    """The part of a user the consumer needs, rebuilt from the session."""

    is_authenticated = True
    is_anonymous = False

    def __init__(self, pk, username):
        self.pk = self.id = pk
        self.username = username

    def __str__(self):
        return self.username

    def __repr__(self):
        return f"<SessionUser: {self.username}>"


def remember_identity(sender, request, user, **kwargs):
    """``user_logged_in`` handler: store the identity in the session."""
    if not cn_settings.is_session_identity_enabled():
        return
    session = getattr(request, "session", None)
    if session is None:
        # ``channels.auth.login`` sends the signal without a request.
        return
    session[IDENTITY_SESSION_KEY] = {
        # The same string Django keeps under SESSION_KEY: the identity is
        # valid only as long as the two match.
        "user_id": user._meta.pk.value_to_string(user),
        "username": user.get_username(),
    }


@database_sync_to_async
def get_session_user(session):
    """User described by ``session``, or ``None`` if the session can't tell."""
    user_id = session.get(SESSION_KEY)
    if user_id is None:
        return AnonymousUser()
    if session.get(BACKEND_SESSION_KEY) not in settings.AUTHENTICATION_BACKENDS:
        return None
    identity = session.get(IDENTITY_SESSION_KEY)
    if not isinstance(identity, dict) or identity.get("user_id") != user_id:
        return None
    username = identity.get("username")
    if not username:
        return None
    return SessionUser(get_user_model()._meta.pk.to_python(user_id), username)


class SessionIdentityMiddleware(AuthMiddleware):
    """``AuthMiddleware`` that asks the database only when it has to."""

    async def resolve_scope(self, scope):
        user = None
        if cn_settings.is_session_identity_enabled() and not requests_page_channels(
            scope
        ):
            user = await get_session_user(scope["session"])
        if user is None:
            user = await get_user(scope)
        scope["user"]._wrapped = user


def SessionIdentityMiddlewareStack(inner):
    """Drop-in replacement for :func:`channels.auth.AuthMiddlewareStack`."""
    return CookieMiddleware(SessionMiddleware(SessionIdentityMiddleware(inner)))
