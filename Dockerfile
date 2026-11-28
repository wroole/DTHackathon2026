# greenline in a container: your project's code and tests run with no network, limited memory and
# CPU, and no write access to your project.
#
#   docker build -t greenline .
#   docker run --rm --network none --memory 2g --cpus 2 -v "$PWD:/repo:ro" greenline compare patch-a patch-b
#
# The project is mounted read-only at /repo; greenline copies each ref to /tmp and never writes into it.
# If your tests need packages, build your own image on top of this one, for example:
#   FROM greenline
#   USER root
#   COPY requirements.txt /tmp/requirements.txt
#   RUN pip install --no-cache-dir -r /tmp/requirements.txt
#   USER greenline
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    # A mounted project belongs to your user, not to the container's; let git read it anyway.
    && git config --system --add safe.directory '*'

WORKDIR /opt/greenline
COPY pyproject.toml README.md INSTALL.md ./
COPY greenline ./greenline
COPY fixtures ./fixtures
RUN pip install --no-cache-dir . && rm -rf /opt/greenline

RUN useradd --create-home --uid 10001 greenline
USER greenline
WORKDIR /repo
ENTRYPOINT ["greenline"]
CMD ["--help"]
