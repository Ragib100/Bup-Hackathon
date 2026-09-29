# Build stage: exact deps from pnpm-lock.yaml, pnpm pinned (CI uses pnpm 10 too).
FROM node:22-alpine AS build
WORKDIR /app
RUN npm install -g pnpm@10.34.6
COPY package.json pnpm-lock.yaml .npmrc ./
RUN pnpm install --frozen-lockfile
COPY . .
# /api/* is proxied to this URL (baked in at build time, see next.config.ts).
ENV BACKEND_URL=http://backend:8080 NEXT_TELEMETRY_DISABLED=1
RUN pnpm build

# Runtime: Next.js standalone server, non-root, on :8080.
FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=8080 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node
EXPOSE 8080
CMD ["node", "server.js"]
