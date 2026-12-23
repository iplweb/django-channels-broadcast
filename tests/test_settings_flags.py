import pytest
from django.test import override_settings

from channels_broadcast import settings as cn_settings


def test_defaults_match_documented_baseline():
    assert cn_settings.DEFAULTS == {
        "CHANNELS_BROADCAST_ENABLE_ALL": True,
        "CHANNELS_BROADCAST_ENABLE_AUTHENTICATED": True,
        "CHANNELS_BROADCAST_ENABLE_ANONYMOUS": False,
        "CHANNELS_BROADCAST_ENABLE_PAGE_CHANNELS": True,
        "CHANNELS_BROADCAST_REPLAY_AUDIENCE_CHANNELS": True,
        "CHANNELS_BROADCAST_SESSION_IDENTITY": False,
    }


@pytest.mark.parametrize(
    "setting,getter",
    [
        ("CHANNELS_BROADCAST_ENABLE_ALL", cn_settings.is_all_enabled),
        (
            "CHANNELS_BROADCAST_ENABLE_AUTHENTICATED",
            cn_settings.is_authenticated_enabled,
        ),
        (
            "CHANNELS_BROADCAST_ENABLE_ANONYMOUS",
            cn_settings.is_anonymous_enabled,
        ),
        (
            "CHANNELS_BROADCAST_ENABLE_PAGE_CHANNELS",
            cn_settings.is_page_channels_enabled,
        ),
    ],
)
def test_flags_react_to_override(setting, getter):
    with override_settings(**{setting: True}):
        assert getter() is True
    with override_settings(**{setting: False}):
        assert getter() is False


def test_anonymous_disabled_by_default():
    assert cn_settings.is_anonymous_enabled() is False
