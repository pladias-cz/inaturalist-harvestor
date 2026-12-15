# Wheels are built in this throwaway stage. The interpreter minor version has
# to match gcr.io/distroless/python3 below, which ships Debian's CPython 3.13.
FROM python:3.13-slim AS builder

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .

# --target keeps the tree relocatable: it is copied to /app/site-packages and
# put on PYTHONPATH, so it does not depend on this image's interpreter paths.
# psycopg[binary] brings its own libpq, OpenSSL, Kerberos and LDAP in
# psycopg_binary.libs, so nothing has to be apt-installed here.
RUN pip install --no-cache-dir --target=/install -r requirements.txt \
    && find /install -name __pycache__ -type d -prune -exec rm -rf {} +

# Debian 13's CPython plus everything its standard library dlopen()s, the CA
# certificates and /etc/passwd - and nothing else: no shell, no apt, no pip.
FROM gcr.io/distroless/python3-debian13

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/site-packages

COPY --from=builder /install /app/site-packages
COPY inaturalist_harvestor ./inaturalist_harvestor

USER nobody

ENTRYPOINT ["/usr/bin/python3", "-m", "inaturalist_harvestor"]
