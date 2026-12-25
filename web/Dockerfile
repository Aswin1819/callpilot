# CallPilot web UI - multi-stage build on Node 22 Alpine.
#
# NEXT_PUBLIC_* values are baked into the browser bundle at build time, so pass
# them as build args when the API/voice server live somewhere other than localhost:
#   docker build -t callpilot-web \
#     --build-arg NEXT_PUBLIC_API_URL=http://localhost:8106 \
#     --build-arg NEXT_PUBLIC_VOICE_URL=ws://localhost:8206 .
#   docker run -p 3106:3106 callpilot-web
# (The URLs are fetched by the user's browser, not by this container.)

# ---- 1. install dependencies ------------------------------------------------
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

# ---- 2. build ---------------------------------------------------------------
FROM node:22-alpine AS builder
WORKDIR /app
ARG NEXT_PUBLIC_API_URL=http://localhost:8106
ARG NEXT_PUBLIC_VOICE_URL=ws://localhost:8206
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_PUBLIC_VOICE_URL=$NEXT_PUBLIC_VOICE_URL \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

# ---- 3. run (standalone output: server.js + only the needed node_modules) ---
FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3106 \
    HOSTNAME=0.0.0.0
RUN addgroup -S nodejs && adduser -S nextjs -G nodejs
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=builder --chown=nextjs:nodejs /app/public ./public
USER nextjs
EXPOSE 3106
# Equivalent to `next start -p 3106`, using the standalone server.
CMD ["node", "server.js"]
