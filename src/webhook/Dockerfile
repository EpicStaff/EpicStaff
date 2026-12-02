FROM python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db

WORKDIR /app/src/webhook

# Wheels only. UV_NO_BUILD=1 refuses to build source distributions, so no
# sdist's setup.py / PEP 517 backend runs at install time, meaning resolving
# never executes arbitrary Python code. foundation is the one audited
# exception: a first-party local path dependency with no wheel of its own,
# carved out via UV_NO_BINARY_PACKAGE below. It is pure Python, so it still
# needs no compiler. A service that gains a dependency with no Linux wheel will
# fail the build rather than silently regain source execution.
#
# UV_PYTHON_DOWNLOADS=never is load-bearing: without it uv may fetch its own
# interpreter instead of using the digest-pinned base image above, silently
# defeating that pin.
RUN pip install --no-cache-dir uv==0.11.21

ENV UV_NO_BUILD=1 \
    UV_NO_BINARY_PACKAGE=foundation \
    UV_PROJECT_ENVIRONMENT=/app/src/.venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_CACHE_DIR=/tmp/uv_cache \
    UV_COMPILE_BYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=on \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

COPY ./webhook/uv.lock ./webhook/pyproject.toml .
COPY ./foundation /app/src/foundation

# Install dependencies into /app/src/.venv.
# --all-groups is required: transitive-pins (and any other non-dev group) is
# not installed by default. --no-group dev --no-group tests deliberately
# excludes dev and tests from this image.
#
# This image has no stage boundary to discard the uv cache automatically, so
# it must be removed explicitly here.
RUN uv sync --frozen --no-install-project --all-groups --no-group dev --no-group tests && \
    rm -rf /tmp/uv_cache

# Add virtualenv to PATH so the existing CMD keeps resolving python from it.
ENV PATH="/app/src/.venv/bin:$PATH"

COPY ./webhook .
COPY ./shared /app/src/shared

# Code and venv stay root-owned (read-only for the runtime user).
RUN groupadd --system --gid 1000 app \
 && useradd --system --uid 1000 --gid app --create-home --shell /usr/sbin/nologin app

USER app

EXPOSE 8000

CMD ["python", "run.py"]
