ARG BUILD_FROM=ghcr.io/hassio-addons/base-python:20.0.1@sha256:7e763f50756becc9f99c9d103cc9ae2083f99c8eeaaf5ee5bd891c6a6ba7cdf2
FROM ${BUILD_FROM}

RUN apk add --no-cache tshark

COPY rootfs /
RUN chmod a+x /usr/bin/imou-intercept-daemon \
  && chmod a+x /etc/services.d/imou-intercept/run \
  && chmod a+x /etc/services.d/imou-intercept/finish || true
