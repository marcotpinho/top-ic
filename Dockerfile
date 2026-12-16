# Campaign image for AWS Batch (linux/arm64). Build with scripts/aws_campaign/build_image.py.
#
# The pinned TOP-CC checkout (with .git) is passed as a named build context:
#   docker buildx build --platform linux/arm64 --build-context topcc=/path/to/top-cc-rerun ...
# Without it the stage below is empty and TOP-CC rows cannot run.
FROM scratch AS topcc

FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ make liblapack-dev libblas-dev time git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy>=1.26" "scipy>=1.11" "matplotlib>=3.8" "imageio-ffmpeg>=0.5" "boto3>=1.35"

WORKDIR /opt/topicc

COPY cpp/Makefile cpp/Makefile
COPY cpp/src cpp/src
RUN make -C cpp CXX=g++ -j"$(nproc)" \
    && sha256sum cpp/build/topcc | cut -d' ' -f1 > BINARY_SHA256

COPY scripts scripts
COPY maps/chao/official maps/chao/official
COPY --from=topcc / /opt/top-cc-rerun

ARG GIT_REVISION=unknown
RUN echo "$GIT_REVISION" > REVISION

ENV TOPCC_BIN=/opt/topicc/cpp/build/topcc \
    TOPCC_RERUN_ROOT=/opt/top-cc-rerun \
    PYTHONPATH=/opt/topicc/scripts \
    PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "/opt/topicc/scripts/aws_campaign/entrypoint.py"]
