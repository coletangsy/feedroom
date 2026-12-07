# python:3.13-slim
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS debian-python

FROM debian-python AS card-fonts
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk fonts-noto-color-emoji fonts-unifont \
    && install -Dm0644 -t /card-fonts/noto /usr/share/fonts/opentype/noto/NotoSansCJK-*.ttc \
    && install -Dm0644 -t /card-fonts/emoji /usr/share/fonts/truetype/noto/NotoColorEmoji.ttf \
    && install -Dm0644 -t /card-fonts/unifont /usr/share/fonts/opentype/unifont/unifont.otf \
        /usr/share/fonts/opentype/unifont/unifont_csur.otf \
        /usr/share/fonts/opentype/unifont/unifont_jp.otf \
        /usr/share/fonts/opentype/unifont/unifont_upper.otf \
    && for package in fonts-noto-cjk fonts-noto-color-emoji fonts-unifont; do \
        install -Dm0644 "/usr/share/doc/$package/copyright" "/font-licenses/$package" || exit 1; \
    done \
    && rm -rf /var/lib/apt/lists/*

# alpine:3.23
FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2 AS cards-base
RUN apk add --no-cache python3

FROM cards-base AS cards-dependencies
RUN apk add --no-cache py3-pip
WORKDIR /app
COPY pyproject.toml README.md ./
COPY feedroom ./feedroom
RUN python3 -m venv --without-pip --system-site-packages /opt/feedroom \
    && /opt/feedroom/bin/python -m pip install --ignore-installed --no-compile --no-cache-dir --only-binary=:all: '.[r2]'

FROM cards-base AS cards
ENV PATH=/opt/feedroom/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FEEDROOM_STATE_DB=/data/threads.sqlite3 \
    XDG_CACHE_HOME=/tmp
RUN apk add --no-cache fontconfig pango-tools py3-pillow tzdata \
    && addgroup -g 10001 feedroom \
    && adduser -D -H -u 10001 -G feedroom feedroom \
    && install -d -o feedroom -g feedroom /data
COPY --from=cards-dependencies /opt/feedroom /opt/feedroom
COPY --from=card-fonts /card-fonts /usr/share/fonts
COPY --from=card-fonts /font-licenses /usr/share/doc/feedroom-fonts
RUN fc-cache -f
WORKDIR /app
USER feedroom
ENTRYPOINT ["feedroom"]
CMD ["preview"]

FROM debian-python AS runtime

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
