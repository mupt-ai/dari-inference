FROM oven/bun:1.3-alpine

# Build context is the monorepo root so the local @mupt-ai/dari-router workspace
# dependency is available at install time.
WORKDIR /app

COPY dari-router ./dari-router
RUN cd dari-router && bun install --frozen-lockfile && bun run build && rm -rf node_modules

WORKDIR /app/dari-routing-backend
ENV NODE_ENV=production

COPY dari-routing-backend/package.json dari-routing-backend/bun.lock ./
COPY dari-routing-backend/patches ./patches
RUN bun install --frozen-lockfile --production

COPY dari-routing-backend/src ./src

EXPOSE 8080

CMD ["bun", "run", "start"]
