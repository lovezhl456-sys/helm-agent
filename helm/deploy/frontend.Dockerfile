ARG NGINX_IMAGE=nginx:stable-alpine
FROM ${NGINX_IMAGE}
COPY helm/frontend/ /usr/share/nginx/html/
ARG HELM_REVISION=development
LABEL org.opencontainers.image.revision=${HELM_REVISION}
