from django.apps import AppConfig


class ChannelsBroadcastConfig(AppConfig):
    name = "channels_broadcast"
    label = "channels_broadcast"
    verbose_name = "Channels Broadcast"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from channels_broadcast.auth import remember_identity

        user_logged_in.connect(
            remember_identity, dispatch_uid="channels_broadcast.remember_identity"
        )
