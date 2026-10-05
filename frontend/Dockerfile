# syntax=docker/dockerfile:1.7
# T-019: build the Flutter web bundle, serve it from unprivileged nginx with security headers.
ARG FLUTTER_VERSION=3.44.8
FROM ghcr.io/cirruslabs/flutter:${FLUTTER_VERSION} AS build
WORKDIR /src
COPY pubspec.yaml pubspec.lock ./
RUN flutter pub get
COPY . .
RUN flutter build web --release --wasm --no-web-resources-cdn --pwa-strategy=none

FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime
ENV TJ_CONNECT_SRC=""
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /src/build/web /usr/share/nginx/html
EXPOSE 8080
USER 101
