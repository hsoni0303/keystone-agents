# keystone's server. Build it from the root of the repository:
#
#   docker build -f deploy/server/Dockerfile -t keystone-server .
#
# EXTRAS: the optional parts to install (documentation/getting-started.md lists them); `all` has everything and is
# larger. Your project is not in the image: mount it at /project, or make an image of your own from this one:
#
#   FROM keystone-server
#   COPY my-project /project
FROM python:3.12.16-slim-trixie AS build
WORKDIR /build
RUN pip install --no-cache-dir --root-user-action=ignore build==1.3.0
COPY packages packages
RUN for one in packages/*; do python -m build --wheel --outdir /wheels "$one"; done

FROM python:3.12.16-slim-trixie
ARG EXTRAS=server,storage,mcp,a2a,observability,files,web
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=build /wheels /wheels
# By their files: PyPI has a package of somebody else that is called keystone-core.
RUN pip install --no-cache-dir --root-user-action=ignore /wheels/*.whl "keystone-agents[${EXTRAS}]" && rm -rf /wheels \
    && useradd --create-home --uid 10001 keystone && install -d -o keystone /project/var
USER keystone
WORKDIR /project
EXPOSE 8000
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD ["python", "-c", \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
CMD ["keystone", "serve", "--host", "0.0.0.0", "--port", "8000"]
