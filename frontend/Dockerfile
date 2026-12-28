# Next.js web app. API_ORIGIN is the address the Next server proxies /api/* to; it is baked into the
# routes manifest at build time, so set it to the API's address inside the compose network.
FROM node:24-bookworm-slim AS deps
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts

FROM node:24-bookworm-slim AS build
WORKDIR /web
ARG API_ORIGIN=http://api:8010
ENV API_ORIGIN=$API_ORIGIN NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /web/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:24-bookworm-slim AS run
WORKDIR /web
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3100 HOSTNAME=0.0.0.0
RUN useradd --create-home --uid 10001 web
COPY --from=build --chown=web /web/.next/standalone ./
COPY --from=build --chown=web /web/.next/static ./.next/static
USER web
EXPOSE 3100
CMD ["node", "server.js"]
