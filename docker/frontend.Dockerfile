# Multi-stage сборка SPA: Vite-сборка в node, раздача статики — nginx.
#
# Build args:
#   APP - workspace приложения, e.g. "customer-app"

FROM node:22-alpine AS build
WORKDIR /app

ARG APP=customer-app

# Манифесты копируем отдельно: слой npm ci кэшируется, пока не меняется lockfile.
COPY package.json package-lock.json ./
COPY packages/frontend-kit/package.json ./packages/frontend-kit/package.json
COPY frontends/customer-app/package.json ./frontends/customer-app/package.json
COPY frontends/seller-app/package.json ./frontends/seller-app/package.json
COPY frontends/courier-app/package.json ./frontends/courier-app/package.json

RUN npm ci

# Исходники целиком: tsconfig и vite.config лежат внутри приложений.
COPY packages/frontend-kit ./packages/frontend-kit
COPY frontends ./frontends

RUN npm run build -w ${APP}

FROM nginx:1.27-alpine

ARG APP

# Официальный образ сам прогонит envsubst по шаблону при старте контейнера.
COPY docker/nginx/spa.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/frontends/${APP}/dist /usr/share/nginx/html

EXPOSE 80
