# syntax=docker/dockerfile:1.7

FROM node:20-slim

ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA \
    NODE_ENV=production

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY services/pi-worker/package.json ./package.json
COPY services/pi-worker/package-lock.json ./package-lock.json
COPY services/pi-worker/tsconfig.json ./tsconfig.json

RUN --mount=type=secret,id=github_token,required=true \
    set -eu \
    && token="$(cat /run/secrets/github_token)" \
    && printf '%s\n' \
        '@mupt-ai:registry=https://npm.pkg.github.com' \
        "//npm.pkg.github.com/:_authToken=${token}" \
        'always-auth=true' > .npmrc \
    && npm ci --ignore-scripts --no-fund --no-audit --loglevel=error \
    && rm -f .npmrc

COPY services/pi-worker/src ./src

EXPOSE 8080

CMD ["npm", "run", "start"]
