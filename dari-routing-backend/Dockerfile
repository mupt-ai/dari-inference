FROM oven/bun:1.3-alpine

# Build context is the monorepo root so the local @mupt-ai/dari-router and
# @mupt-ai/dari-gateway (the dari/ workspace) are available at install time.
WORKDIR /app

COPY dari/package.json dari/bun.lock dari/bunfig.toml ./dari/
COPY dari/packages/router/package.json ./dari/packages/router/
COPY dari/packages/gateway/package.json ./dari/packages/gateway/
RUN cd dari && bun install --frozen-lockfile

COPY dari/packages/router ./dari/packages/router
RUN cd dari/packages/router && bun run build

COPY dari/packages/gateway/src ./dari/packages/gateway/src
RUN cd dari && rm -rf node_modules && bun install --frozen-lockfile --production

WORKDIR /app/dari-routing-backend
ENV NODE_ENV=production

COPY dari-routing-backend/package.json dari-routing-backend/bun.lock ./
RUN bun install --frozen-lockfile --production

COPY dari-routing-backend/src ./src
# The control plane's model catalog and mappings, read from ../dari-backend/config.
COPY dari-backend/config/router-model-catalog.json dari-backend/config/provider-model-mappings.json dari-backend/config/gateway-model-mappings.json /app/dari-backend/config/

EXPOSE 8080

CMD ["bun", "run", "start"]
