# Campaign image for AWS Batch (linux/arm64, Graviton). Build with scripts/aws_campaign/build_image.py.
#
# gitignored inputs come in as named build contexts (they are absent from a clean checkout):
#   --build-context chao=<maps/chao/official>   the Chao instances
#   --build-context sisr=<baselines/sisr-top>   pinned SISR-TOP checkout (with .git) and campaign.patch
#   --build-arg GIT_REVISION=<40-hex commit of this repository>
FROM --platform=linux/arm64 scratch AS chao
FROM --platform=linux/arm64 scratch AS sisr

# python:3.12-slim-trixie, multi-arch index digest (resolved 2026-12-15)
FROM --platform=linux/arm64 python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ clang make liblapack-dev libblas-dev zlib1g-dev time git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMBA_NUM_THREADS=1 \
    VECLIB_MAXIMUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY scripts/aws_campaign/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

WORKDIR /opt/topicc

# No -march=native: the binaries must run on any Graviton generation. LDLIBS is explicit so zlib is linked
# whether or not the Makefile default lists it.
COPY cpp/Makefile cpp/Makefile
COPY cpp/src cpp/src
RUN make -C cpp CXX=g++ LDLIBS="-llapack -lblas -lz" -j"$(nproc)" \
    && sha256sum cpp/build/top_icc cpp/build/top_cc > BINARY_SHA256

COPY scripts scripts
COPY --from=chao / maps/chao/official
COPY --from=sisr / baselines/sisr-top
RUN rm -rf baselines/sisr-top/source/build \
    && python scripts/prepare_sisr_top.py --source-dir baselines/sisr-top/source \
    && git -C baselines/sisr-top/source rev-parse HEAD > SISR_REVISION \
    && sha256sum baselines/sisr-top/source/build/solver >> BINARY_SHA256

ARG GIT_REVISION
RUN test -n "$GIT_REVISION" && test "$GIT_REVISION" != unknown && echo "$GIT_REVISION" > REVISION
LABEL org.opencontainers.image.revision=$GIT_REVISION
ENV IMAGE_COMMIT=$GIT_REVISION \
    TOP_ICC_BIN=/opt/topicc/cpp/build/top_icc \
    TOP_CC_BIN=/opt/topicc/cpp/build/top_cc \
    TOPICC_CHECKOUT=/opt/topicc \
    PYTHONPATH=/opt/topicc/scripts

ENTRYPOINT ["python", "/opt/topicc/scripts/aws_campaign/entrypoint.py"]
