# The console as static files behind nginx, which also forwards /api to the API.
#   docker build -t driftline-web apps/web

FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.29-alpine
LABEL org.opencontainers.image.source="https://github.com/richajoshi66/driftline"
RUN apk upgrade --no-cache
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
# Where the API is, as nginx sees it.
ENV API_UPSTREAM=http://api:8000
EXPOSE 8080
