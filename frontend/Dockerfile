# ------------ deps stage ------------
FROM node:26.15.0-alpine@sha256:df75aada7d777a1df91caffb68473c444bd6c9704280d878e6d66b4f638a58d3 AS deps
WORKDIR /app
RUN apk add --no-cache openssl

COPY package.json package-lock.json* pnpm-lock.yaml* yarn.lock* ./
RUN \
  if [ -f package-lock.json ]; then npm ci; \
  elif [ -f yarn.lock ]; then yarn install --frozen-lockfile; \
  elif [ -f pnpm-lock.yaml ]; then corepack enable && pnpm i --frozen-lockfile; \
  else npm i; fi

# ------------ build stage ------------
FROM node:26.15.0-alpine@sha256:df75aada7d777a1df91caffb68473c444bd6c9704280d878e6d66b4f638a58d3 AS build
WORKDIR /app
RUN apk add --no-cache openssl

ARG NEXT_PUBLIC_API_BASE_URL
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
# Turnstile widget script. Empty (production): Cloudflare's own script. Set only for an offline
# test stack whose mock Turnstile serves the script (PVIZ-RELAUNCH-009 E2E).
ARG NEXT_PUBLIC_TURNSTILE_SCRIPT_URL=""
ENV NEXT_PUBLIC_TURNSTILE_SCRIPT_URL=$NEXT_PUBLIC_TURNSTILE_SCRIPT_URL

COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

# ------------ runtime stage ------------
FROM node:26.15.0-alpine@sha256:df75aada7d777a1df91caffb68473c444bd6c9704280d878e6d66b4f638a58d3 AS runner
WORKDIR /app
RUN apk add --no-cache curl

ENV NODE_ENV=production \
    PORT=3000

RUN addgroup -S nextjs && adduser -S nextjs -G nextjs

# Copy standalone server output
COPY --from=build --chown=nextjs:nextjs /app/.next/standalone ./
COPY --from=build --chown=nextjs:nextjs /app/.next/static ./.next/static
COPY --from=build --chown=nextjs:nextjs /app/public ./public

# ✅ Required at runtime for file-based blog + guarantees deps like gray-matter exist
COPY --from=build --chown=nextjs:nextjs /app/content ./content
COPY --from=build --chown=nextjs:nextjs /app/node_modules ./node_modules

# Ensure cache dir exists and is writable
RUN mkdir -p /app/.next/cache && chown -R nextjs:nextjs /app/.next

USER nextjs

# Release identity: the commit this image was built from (CI passes --build-arg GIT_SHA).
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.source="https://github.com/mikebmac86/pviz_oss" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.title="pviz-frontend"
ENV PVIZ_GIT_SHA=${GIT_SHA}

EXPOSE 3000
CMD ["node", "server.js"]
