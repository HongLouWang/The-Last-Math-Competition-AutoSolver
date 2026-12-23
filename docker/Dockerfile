FROM python:3.12-slim-bookworm

ARG LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1

ENV DEBIAN_FRONTEND=noninteractive \
    TLMC_ROOT=/app \
    TLMC_VAR_DIR=/app/var \
    ELAN_HOME=/opt/elan \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:/opt/elan/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

RUN apt-get update && apt-get install -y --no-install-recommends \
      bubblewrap curl ca-certificates git gnupg zstd postgresql-client supervisor \
      texlive-latex-base texlive-latex-recommended texlive-latex-extra \
      texlive-fonts-recommended texlive-science latexmk \
    && rm -rf /var/lib/apt/lists/*

# GitHub CLI (gh)
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update && apt-get install -y --no-install-recommends gh \
 && rm -rf /var/lib/apt/lists/*

# Lean 4 toolchain via elan (shared across users; explicitly materialize so the image works offline)
RUN curl -sSfL https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh \
      | sh -s -- -y --no-modify-path --default-toolchain none \
 && elan toolchain install "${LEAN_TOOLCHAIN}" \
 && elan default "${LEAN_TOOLCHAIN}" \
 && chmod -R a+rX /opt/elan

WORKDIR /app

# Install Python dependencies into /opt/venv so bind-mounting /app never shadows the venv
RUN python3 -m venv "${VIRTUAL_ENV}"
COPY pyproject.toml requirements.txt ./
COPY src ./src
RUN "${VIRTUAL_ENV}/bin/pip" install --no-cache-dir -r requirements.txt \
 && "${VIRTUAL_ENV}/bin/pip" install --no-cache-dir --no-deps -e .

COPY alembic.ini config.example.json ./
COPY SK/sk.json.example ./SK/sk.json.example
COPY migrations ./migrations
COPY templates ./templates
COPY docker/supervisord.conf ./docker/supervisord.conf
COPY docker/entrypoint.sh /usr/local/bin/tlmc-entrypoint
RUN chmod +x /usr/local/bin/tlmc-entrypoint && mkdir -p /app/var/logs

ENTRYPOINT ["/usr/local/bin/tlmc-entrypoint"]
