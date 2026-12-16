ARG MAVEN_IMAGE=maven:3.9-eclipse-temurin-17
ARG JRE_IMAGE=eclipse-temurin:17-jre-jammy
ARG PYTHON_IMAGE=python:3.12.13-slim-bookworm
ARG PYTHON_BUILD_IMAGE=python:3.12.13-bookworm
FROM ${MAVEN_IMAGE} AS tools
FROM ${JRE_IMAGE} AS java-runtime
FROM ${PYTHON_BUILD_IMAGE} AS function-build
COPY --from=tools /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH="/opt/java/openjdk/bin:${PATH}" PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m pip install --no-cache-dir --only-binary=:all: \
      setuptools==84.2.1 wheel==0.45.1 numpy==2.2.4 pandas==2.2.3 python-dateutil==2.9.0.post0 \
      pytz==2025.2 tzdata==2025.2 six==1.17.0 && \
    python -m pip install --no-cache-dir --no-deps --no-build-isolation \
      'https://files.pythonhosted.org/packages/f7/4f/e73ab939b0a7aa54c1c56e5425a51a8e6dd03e77e768341b62e5d6a67992/jep-4.4.0.tar.gz#sha256=152e66e940ba4d17eebf04cdb973de25b1c5843612e51ebcbd4264065b806c8a' && \
    test -f /usr/local/lib/python3.12/site-packages/jep/libjep.so && \
    python -I -c 'import sys,numpy,pandas;assert sys.version_info[:3]==(3,12,13) and numpy.__version__=="2.2.4" and pandas.__version__=="2.2.3"'
FROM ${PYTHON_IMAGE} AS knowledge-build
RUN python -m venv /opt/knowledge/python && \
    /opt/knowledge/python/bin/python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: \
      onnxruntime==1.22.1 tokenizers==0.21.4 numpy==2.2.6

FROM function-build AS worker
COPY helm/backend/src/function /worker
WORKDIR /worker
RUN gcc -shared -fPIC -O2 -Wall -Werror -I"$JAVA_HOME/include" -I"$JAVA_HOME/include/linux" guard.c -o guard.so && \
    javac --release 17 -encoding UTF-8 -cp /usr/local/lib/python3.12/site-packages/jep/jep-4.4.0.jar \
      -d classes FunctionWorker.java && jar cf worker.jar -C classes . worker.py

FROM ${PYTHON_IMAGE} AS jail
COPY --from=worker /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=worker /worker/worker.jar /worker/guard.so /opt/function/
COPY --from=java-runtime /opt/java/openjdk /opt/java/openjdk

FROM ${PYTHON_IMAGE} AS host
COPY --from=jail /usr/lib /opt/helm-jail/usr/lib
COPY --from=jail /usr/local/lib /opt/helm-jail/usr/local/lib
COPY --from=jail /opt /opt/helm-jail/opt
COPY --from=jail /etc/ld.so.cache /opt/helm-jail/etc/ld.so.cache
COPY --from=jail /usr/share/zoneinfo /opt/helm-jail/usr/share/zoneinfo
COPY --from=java-runtime /opt/java/openjdk /opt/java/openjdk
RUN cd /opt/helm-jail && ln -s usr/lib lib && \
    if [ "$(uname -m)" = x86_64 ]; then mkdir lib64 && ln -s /usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 lib64/ld-linux-x86-64.so.2; fi && \
    mkdir -p tmp /var/lib/helm && chown 10001:10001 /var/lib/helm && chmod 700 /var/lib/helm

FROM knowledge-build AS encoder
COPY helm/deploy/runtime-model.py /runtime-model.py
RUN python -I /runtime-model.py
COPY helm/backend/src/knowledge/encode.py /opt/knowledge/encode.py
RUN printf '["换货"]' | /opt/knowledge/python/bin/python -I /opt/knowledge/encode.py > /dev/null

FROM tools AS build
WORKDIR /src
COPY helm/backend/pom.xml ./
COPY helm/backend/src/main ./src/main
COPY helm/backend/src/nodes ./src/nodes
COPY helm/backend/migrations ./migrations
COPY helm/backend/specs/012-helm-platform-migration/tables ./specs/012-helm-platform-migration/tables
COPY helm/backend/deploy/model.example.json ./deploy/
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp -DskipTests package

FROM host AS runtime
# HTTPS 和 SOCKS5 代理走现有 curl 传输。只在业务容器安装，函数私有根不含此工具。
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && \
    apt-get update && apt-get install -y --no-install-recommends curl && apt-get clean && rm -rf /var/lib/apt/lists/*
COPY --from=encoder /opt/knowledge /opt/knowledge
ENV MODEL_UI_KNOWLEDGE_RUNTIME=/opt/knowledge \
    MODEL_UI_DATA_DIR=/var/lib/helm \
    PATH="/opt/java/openjdk/bin:${PATH}"
COPY helm/deploy/runtime-entry.py /app/runtime-entry.py
ENTRYPOINT ["python","-I","-S","-B","/app/runtime-entry.py"]

FROM runtime AS backend
COPY --from=build /src/target/model-ui-service.jar /app/model-ui-service.jar
COPY helm/deploy/runtime-native.py /app/runtime-native.py
RUN python -I /app/runtime-native.py
ARG HELM_REVISION=development
LABEL org.opencontainers.image.revision=${HELM_REVISION}
