# syntax=docker/dockerfile:1
# Engine: the `aftertalk` package served over HTTP for web, with the GLiNER name model baked in (item 71).
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PYTHONUNBUFFERED=1
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY apps/engine/pyproject.toml apps/engine/uv.lock apps/engine/.python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra server --extra audio --extra pii --extra anthropic --extra google
# The name detector's model and tokenizer, downloaded once here. At run time the engine reads them offline and never
# contacts Hugging Face. Only the pinned revision in names.py busts this layer.
ENV HF_HOME=/models
COPY apps/engine/src/aftertalk/pii/names.py /tmp/names.py
RUN MODEL=$(sed -n 's/^MODEL_ID = "\(.*\)"/\1/p' /tmp/names.py) \
    REVISION=$(sed -n 's/^MODEL_REVISION = "\([0-9a-f]*\)".*/\1/p' /tmp/names.py) \
    TOKENIZER=$(sed -n 's/^TOKENIZER_ID = "\(.*\)"/\1/p' /tmp/names.py) \
    TOKENIZER_REVISION=$(sed -n 's/^TOKENIZER_REVISION = "\([0-9a-f]*\)".*/\1/p' /tmp/names.py) \
    && test -n "$MODEL" && test -n "$REVISION" && test -n "$TOKENIZER" && test -n "$TOKENIZER_REVISION" \
    && python -c "import sys; from gliner import GLiNER; GLiNER.from_pretrained(sys.argv[1], revision=sys.argv[2])" "$MODEL" "$REVISION" \
    && got=$(cat "/models/hub/models--$(echo "$TOKENIZER" | sed 's|/|--|')/refs/main") \
    && { [ "$got" = "$TOKENIZER_REVISION" ] || { echo "tokenizer $TOKENIZER is at $got, expected $TOKENIZER_REVISION" >&2; exit 1; }; } \
    && rm /tmp/names.py && chmod -R a+rX /models
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
COPY apps/engine/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra server --extra audio --extra pii --extra anthropic --extra google
RUN groupadd -g 1000 aftertalk && useradd -u 1000 -g 1000 -M aftertalk && mkdir -p /data && chown 1000:1000 /data
USER 1000:1000
EXPOSE 8000
CMD ["/opt/venv/bin/aftertalk", "serve", "--host", "0.0.0.0"]
