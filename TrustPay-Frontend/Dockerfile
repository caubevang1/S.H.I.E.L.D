FROM node:22-alpine AS deps

RUN corepack enable && corepack prepare pnpm@10.22.0 --activate

WORKDIR /app

COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile


FROM node:22-alpine AS builder

RUN corepack enable && corepack prepare pnpm@10.22.0 --activate

WORKDIR /app

COPY --from=deps /app/node_modules ./node_modules
COPY src ./src
COPY public ./public
COPY next.config.ts tsconfig.json postcss.config.mjs components.json package.json THIRD_PARTY_NOTICES.md ./

RUN mkdir -p /app/public

ENV NEXT_TELEMETRY_DISABLED=1 \
    NEXT_PUBLIC_MOCK_API=false \
    BACKEND_ORIGIN=http://backend:8000

RUN pnpm build


FROM node:22-alpine AS runner

RUN addgroup -g 10001 -S nodejs \
    && adduser -S -u 10001 -G nodejs nextjs

WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

COPY --from=builder --chown=10001:10001 /app/.next/standalone ./
COPY --from=builder --chown=10001:10001 /app/.next/static ./.next/static
COPY --from=builder --chown=10001:10001 /app/public ./public
COPY --from=builder --chown=10001:10001 /app/THIRD_PARTY_NOTICES.md ./THIRD_PARTY_NOTICES.md

USER 10001:10001

EXPOSE 3000

CMD ["node", "server.js"]
