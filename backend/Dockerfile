# syntax=docker/dockerfile:1.7
# T-003/T-004: multi-stage, non-root, read-only-root-compatible image.
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml README.md requirements.lock ./
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --upgrade pip  && /opt/venv/bin/pip install --require-hashes --no-deps -r requirements.lock
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
RUN /opt/venv/bin/pip install --no-deps .

FROM python:3.12-slim AS runtime
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
USER 10001:10001
EXPOSE 8000
# TJ_ENTRYPOINT selects the surface: partner_api | customer_partner_api | admin_partner_api
# TJ_FORWARDED_ALLOW_IPS must be the load balancer's subnet range in ECS, never '*'.
ENV TJ_ENTRYPOINT=partner_api \
    TJ_FORWARDED_ALLOW_IPS=127.0.0.1
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2).status==200 else 1)"
CMD ["sh", "-c", "exec uvicorn --factory app.entrypoints.${TJ_ENTRYPOINT}:create --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=${TJ_FORWARDED_ALLOW_IPS} --no-server-header"]
