FROM oven/bun:1.3-alpine

# Build context is the monorepo root so the local @mupt-ai/dari-router and
# @mupt-ai/dari-gateway dependencies are available at install time.
WORKDIR /app

COPY dari-router ./dari-router
RUN cd dari-router && bun install --frozen-lockfile && bun run build && rm -rf node_modules

# Gateway sources resolve their own dependencies from dari-gateway/node_modules.
# The gateway manifest pins the published router, so link the router built above
# to keep one router in this process.
COPY dari-gateway/package.json dari-gateway/bun.lock ./dari-gateway/
RUN cd dari-gateway && bun install --frozen-lockfile --production \
    && rm -rf node_modules/@mupt-ai/dari-router \
    && ln -s /app/dari-router node_modules/@mupt-ai/dari-router
COPY dari-gateway/src ./dari-gateway/src

WORKDIR /app/dari-routing-backend
ENV NODE_ENV=production

COPY dari-routing-backend/package.json dari-routing-backend/bun.lock ./
RUN bun install --frozen-lockfile --production

COPY dari-routing-backend/src ./src

EXPOSE 8080

CMD ["bun", "run", "start"]
