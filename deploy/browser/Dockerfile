FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium chromium-sandbox ca-certificates fonts-wqy-zenhei python3 socat xvfb xauth \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 32177 ltx
ADD --checksum=sha256:5668d856b797d4a5b1fea6cf9cf087c0aefcc157e328b56718bee5c8a712e9aa https://registry.npmjs.org/agent-browser/-/agent-browser-0.39.4.tgz /tmp/agent-browser.tgz
ARG TARGETARCH
RUN set -eu; case "$TARGETARCH" in amd64) arch=x64 ;; arm64) arch=arm64 ;; *) exit 1 ;; esac; \
    tar -xOzf /tmp/agent-browser.tgz "package/bin/agent-browser-linux-$arch" > /usr/local/bin/agent-browser; \
    chmod 755 /usr/local/bin/agent-browser; \
    tar -xzf /tmp/agent-browser.tgz -C /usr/local/share --strip-components=1 package/skill-data/core; \
    rm /tmp/agent-browser.tgz
USER ltx
WORKDIR /home/ltx
ENV AGENT_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium AGENT_BROWSER_SESSION=ltxlib AGENT_BROWSER_HEADED=true LANG=C.UTF-8 TZ=Asia/Shanghai AGENT_BROWSER_SKILLS_DIR=/usr/local/share/skill-data
ENTRYPOINT ["xvfb-run", "-a", "-s", "-screen 0 1366x900x24 -nolisten tcp"]
COPY --chmod=555 visit.py /usr/local/bin/visit.py
CMD ["/usr/bin/python3", "-I", "/usr/local/bin/visit.py"]
