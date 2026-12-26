# syntax=docker/dockerfile:1
# Zielplattform beim Build setzen: --platform linux/amd64 (Synology) oder linux/arm64 (LoxBerry)

# Stage 1: Dependency-Liste aus pyproject.toml ziehen. Der Layer-Cache der Folgestufe hängt
# nur am Inhalt von deps.txt — Versions-/Code-/Entry-Point-Änderungen invalidieren ihn nicht.
FROM python:3.14-slim AS deps-list
# streamlit (default) or web: the image without Streamlit, Altair, Plotly and pyarrow.
ARG EARNIE_IMAGE_UI=streamlit
COPY pyproject.toml docker/image_deps.py /tmp/
RUN python /tmp/image_deps.py /tmp/pyproject.toml "$EARNIE_IMAGE_UI" > /tmp/deps.txt

# The web image has no Plotly package, only its browser file. Empty for the Streamlit image.
FROM deps-list AS ui-files
RUN --mount=type=cache,target=/root/.cache/pip \
    mkdir -p /ui-files/ui/web/static && \
    if [ "$EARNIE_IMAGE_UI" = web ]; then \
        pip install --no-deps --target /tmp/plotly "$(python /tmp/image_deps.py /tmp/pyproject.toml --plotly)" \
        && cp /tmp/plotly/plotly/package_data/plotly.min.js /ui-files/ui/web/static/; \
    fi

# A dev build replaces this stage: scripts/build_container.py passes
# --build-context shadow-client=<dir> for -dev versions. Release and CI images stay without
# the Shadow client (.dockerignore), also in their layers.
# Not empty on purpose: COPY from an empty stage shares its build-cache entry with the dev
# build's COPY, so a plain build could get the client from the cache (and the other way round).
# The file is the one the final stage copies anyway, so this adds nothing to the image.
FROM scratch AS shadow-client
COPY logger_config.py /logger_config.py

FROM python:3.14-slim

RUN apt-get update && apt-get install -y \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Third-party deps first: only re-run when the dependency list changes. The pip cache mount
# keeps downloaded wheels across builds, so even a changed list re-downloads only the delta.
COPY --from=deps-list /tmp/deps.txt /tmp/deps.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r /tmp/deps.txt

COPY pyproject.toml version.py README.md LICENSE.md requirements.txt ./
COPY optimizer/ optimizer/
COPY data/ data/
COPY integrations/ integrations/
COPY runtime_store/ runtime_store/
COPY ui/ ui/
COPY simulation/ simulation/
COPY scripts/ scripts/
# Dev-only junk in version.py (e.g. "2.0.0 (wip)") breaks setuptools in the image;
# keep SemVer pre-releases (-alpha.N / -rc.N). Host file stays unchanged.
RUN python -c "from version import rewrite_version_file_for_image; rewrite_version_file_for_image()"
# requirements.txt is "." — deps are already installed above, only the project itself is built.
RUN pip install --no-cache-dir --no-deps -r requirements.txt

# Explicit copies only (S6470) — avoid recursive COPY . . pulling secrets/junk.
COPY docker/ docker/
COPY house_config/ house_config/
COPY settings/ settings/
COPY ehal/ ehal/
COPY opendata/ opendata/
# Full share/ tree (ehal schemas, loxone templates, hardware_profiles, registry) —
# not only share/config/. Omitting share/ehal breaks live EHAL JSON Schema validation.
COPY share/ share/
COPY live_cycle/ live_cycle/
COPY setup_assistant/ setup_assistant/
COPY logger_config.py app.py main.py config.py ./
COPY --from=shadow-client / ./
COPY --from=ui-files /ui-files/ ./
RUN mkdir -p earnie_env/runtime
COPY earnie_env/runtime/local_settings.example.json earnie_env/runtime/
COPY .env.example ./

# Empty BUILD_DATE skips the clock preflight (ad-hoc local builds).
# scripts/build_container.py always passes a UTC ISO-8601 stamp.
ARG BUILD_DATE=
RUN printf '%s' "$BUILD_DATE" > docker/BUILD_DATE \
    && sed -i 's/\r$//' docker/entrypoint.sh docker/preflight.sh docker/healthcheck.sh \
    && chmod +x docker/entrypoint.sh docker/healthcheck.sh

# Templates + public tariffs catalog live in share/config/ (git). Supplement runtime/.env examples.
RUN mkdir -p share/config \
    && cp earnie_env/runtime/local_settings.example.json share/config/local_settings.example.json \
    && cp .env.example share/config/.env.example

# The UI that starts. The web image has only one; EARNIE_UI=streamlit ends there with an error.
ARG EARNIE_IMAGE_UI=streamlit
ENV EARNIE_UI=${EARNIE_IMAGE_UI}

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD /bin/sh docker/healthcheck.sh

ENTRYPOINT ["/bin/sh", "docker/entrypoint.sh"]
CMD ["python", "-m", "scripts.run_streamlit"]
