# What code written by a model runs in: Python with the usual data packages, and nothing else. Every package is pinned
# with its hash. Extend it with your own Dockerfile: FROM keystone-sandbox-code:1
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt \
    && pip uninstall --yes pip \
    && rm /tmp/requirements.txt
ENV PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
USER 65534:65534
WORKDIR /work
