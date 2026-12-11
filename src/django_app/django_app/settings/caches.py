from .redis import REDIS_HOST, REDIS_PASSWORD, REDIS_PORT, REDIS_USER

# Without these a Redis that stops answering holds the request, and its worker, until
# nginx gives up; the login throttle reads this cache on every login.
CACHE_SOCKET_CONNECT_TIMEOUT_SECONDS = 2
CACHE_SOCKET_TIMEOUT_SECONDS = 5

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": f"redis://{REDIS_HOST}:{REDIS_PORT}/1",
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SERIALIZER": "django_redis.serializers.json.JSONSerializer",
            "USER": REDIS_USER,
            "PASSWORD": REDIS_PASSWORD,
            "SOCKET_CONNECT_TIMEOUT": CACHE_SOCKET_CONNECT_TIMEOUT_SECONDS,
            "SOCKET_TIMEOUT": CACHE_SOCKET_TIMEOUT_SECONDS,
        },
    }
}
