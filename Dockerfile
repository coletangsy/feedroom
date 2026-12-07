# python:3.13-slim
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FEEDROOM_STATE_DB=/data/threads.sqlite3

WORKDIR /app
COPY pyproject.toml README.md ./
COPY feedroom ./feedroom
RUN pip install --no-cache-dir '.[r2]' \
    && groupadd --gid 10001 feedroom \
    && useradd --uid 10001 --gid feedroom --no-create-home feedroom \
    && install -d -o feedroom -g feedroom /data

USER feedroom
ENTRYPOINT ["feedroom"]
CMD ["preview"]

FROM base AS cards

USER root
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# Cards run in Chromium's headless shell and use Noto Sans CJK for Chinese.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 fonts-noto-cjk \
    && pip install --no-cache-dir '.[cards]' \
    && python -m playwright install --with-deps --only-shell chromium \
    && apt-get purge -y --auto-remove xvfb xfonts-scalable fonts-ipafont-gothic fonts-wqy-zenhei \
    && rm /usr/share/fonts/opentype/noto/NotoSerifCJK-*.ttc \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*
USER feedroom

FROM base AS runtime
