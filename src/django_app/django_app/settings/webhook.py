from django_app.settings import env

WEBHOOK_HOST = env.str("WEBHOOK_HOST")
WEBHOOK_PORT = env.int("WEBHOOK_PORT")
