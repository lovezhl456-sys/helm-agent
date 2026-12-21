ARG NGINX_IMAGE=nginx:stable-alpine
FROM ${NGINX_IMAGE}
COPY helm/frontend/ /usr/share/nginx/html/
# 旧网关只去掉站点前缀。兼容地址使用同一份镜像内文件，不维护第二份源码。
RUN ln /usr/share/nginx/html/shared/model/model-ui.js /usr/share/nginx/html/model-ui.js
ARG HELM_REVISION=development
LABEL org.opencontainers.image.revision=${HELM_REVISION}
