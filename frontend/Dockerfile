# Build stage: exact deps from pnpm-lock.yaml, pnpm pinned (CI uses pnpm 10 too).
FROM node:22-alpine AS build
WORKDIR /app
RUN npm install -g pnpm@10.34.6
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

# Runtime: static files + /api proxy, non-root nginx on :8080.
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
