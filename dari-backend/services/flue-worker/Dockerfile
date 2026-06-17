FROM node:22-bookworm-slim AS deps

WORKDIR /app
COPY services/flue-worker/package.json services/flue-worker/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

FROM deps AS build
COPY services/flue-worker/tsconfig.json ./tsconfig.json
COPY services/flue-worker/src ./src
RUN npm run build

FROM node:22-bookworm-slim

ENV NODE_ENV=production
WORKDIR /app
COPY services/flue-worker/package.json services/flue-worker/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --omit=dev; else npm install --omit=dev; fi
COPY --from=build /app/dist ./dist
RUN mkdir -p /tmp/dari-flue-worker && chown -R node:node /app /tmp/dari-flue-worker
USER node
CMD ["node", "dist/index.js"]
