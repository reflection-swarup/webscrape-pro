# WebScrape Pro frontend: build with Node, serve the static bundle with nginx.

FROM node:22-alpine AS build

WORKDIR /app

# Dependencies are copied first so a source-only change reuses the install layer.
COPY package.json package-lock.json* ./
RUN npm ci

COPY . .

# Vite inlines env vars at build time, so the API URL has to be known here.
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build


FROM nginx:1.27-alpine AS runtime

COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

# 127.0.0.1 rather than localhost: nginx binds IPv4 only, while busybox wget
# resolves "localhost" to ::1 first and gets connection refused.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1

CMD ["nginx", "-g", "daemon off;"]
