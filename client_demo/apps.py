from django.apps import AppConfig
from django.db.backends.signals import connection_created


def set_demo_schema(sender, connection, **kwargs):
    # Session-mode pooling retains this setting. Never fall back to Supabase's public schema.
    with connection.cursor() as cursor:
        cursor.execute("SET search_path TO ays_demo")


class ClientDemoConfig(AppConfig):
    name = "client_demo"

    def ready(self):
        connection_created.connect(set_demo_schema, dispatch_uid="ays.demo.search_path")
