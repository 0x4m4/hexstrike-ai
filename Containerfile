# HexStrike AI with its security tools, for rootless Podman.
#
# Build:  podman build --jobs=3 -t localhost/hexstrike-ai:latest -f Containerfile .
# Run (the isolation comes from these flags; the API is unauthenticated, so keep it on 127.0.0.1):
#   podman run -d --init --name hexstrike --userns=auto:size=65536 \
#     --cap-drop=ALL --cap-add=NET_RAW --security-opt=no-new-privileges \
#     --memory=3g --memory-swap=3g --pids-limit=512 --cpus=3 \
#     --network=pasta:--map-guest-addr,none -p 127.0.0.1:8888:8888 \
#     -v hexstrike-work:/work localhost/hexstrike-ai:latest
# MCP:    podman exec -i hexstrike python /opt/hexstrike/hexstrike_mcp.py --server http://127.0.0.1:8888

FROM docker.io/kalilinux/kali-rolling:latest AS base

ENV DEBIAN_FRONTEND=noninteractive

# Tools not present in the Kali repos are skipped and listed in /opt/skipped-tools.txt
RUN set -eu; apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl git build-essential python3 python3-venv file xxd procps iproute2 iputils-ping dnsutils; \
    want="nmap masscan rustscan amass subfinder nuclei fierce dnsenum autorecon theharvester responder netexec enum4linux enum4linux-ng arp-scan nbtscan smbmap smbclient \
      gobuster feroxbuster dirsearch ffuf dirb httpx-toolkit katana hakrawler getallurls nikto sqlmap wpscan arjun paramspider dalfox wafw00f wfuzz whatweb commix sslscan testssl.sh \
      hydra john hashcat medusa patator evil-winrm hash-identifier \
      gdb radare2 binwalk checksec binutils ropper foremost steghide libimage-exiftool-perl testdisk scalpel bulk-extractor outguess sleuthkit \
      trivy sherlock recon-ng wordlists seclists chromium chromium-driver"; \
    ok=""; : > /opt/skipped-tools.txt; \
    for p in $want; do \
      if apt-get install -s --no-install-recommends "$p" >/dev/null 2>&1; then ok="$ok $p"; else echo "$p" >> /opt/skipped-tools.txt; fi; \
    done; \
    apt-get install -y --no-install-recommends $ok; \
    if [ -f /usr/share/wordlists/rockyou.txt.gz ]; then gunzip -f /usr/share/wordlists/rockyou.txt.gz; fi; \
    rm -rf /var/lib/apt/lists/*; \
    echo "SKIPPED:"; cat /opt/skipped-tools.txt

# The pinned (2023-24 era) Python deps need an older interpreter than Kali's
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python
COPY requirements.txt /opt/hexstrike/
RUN uv venv --seed --python 3.12 /opt/venv \
 && uv pip install --no-cache --python /opt/venv/bin/python -r /opt/hexstrike/requirements.txt \
 && rm -f /opt/venv/bin/httpx \
 && if command -v httpx-toolkit; then ln -sf "$(command -v httpx-toolkit)" /usr/local/bin/httpx; fi

# angr 9.2.120's dependencies break on bitstring 5 and pycparser 3. nmap's file capabilities include NET_ADMIN,
# which makes it refuse to start in a container that is only granted NET_RAW.
RUN uv pip install --no-cache --python /opt/venv/bin/python 'bitstring<5' 'pycparser<3' \
 && setcap -r /usr/lib/nmap/nmap

# ---- Python CLIs, each in its own environment -------------------------------
FROM base AS pytools
ENV UV_TOOL_DIR=/opt/pytools/envs UV_TOOL_BIN_DIR=/opt/pytools/bin
RUN mkdir -p /opt/pytools/bin; : > /opt/pytools/failed.txt; \
    for p in checkov prowler scoutsuite kube-hunter shodan censys social-analyzer volatility3; do \
      uv tool install --no-cache --python 3.12 --with 'setuptools<81' "$p" || echo "$p" >> /opt/pytools/failed.txt; \
    done; echo "PY FAILED:"; cat /opt/pytools/failed.txt

# ---- Pinned upstream releases ------------------------------------------------
FROM base AS extra
COPY container/fetch-extra.sh /tmp/fetch-extra.sh
RUN bash /tmp/fetch-extra.sh

# ---- Final image -------------------------------------------------------------
FROM base
RUN set -eu; apt-get update; ok=""; \
    for p in aircrack-ng autopsy bulk-extractor burpsuite dotdotpwn exploitdb ghidra hashcat-utils httpie kismet maltego metasploit-framework \
      ophcrack ophcrack-cli pacu spiderfoot tcpdump tshark wireshark uro xsser zaproxy testdisk default-jre; do \
      if apt-get install -s --no-install-recommends "$p" >/dev/null 2>&1; then ok="$ok $p"; else echo "$p" >> /opt/skipped-tools.txt; fi; \
    done; \
    apt-get install -y --no-install-recommends $ok; rm -rf /var/lib/apt/lists/*; \
    gem install --no-document zsteg one_gadget
COPY --from=pytools /opt/pytools /opt/pytools
COPY --from=extra /opt/extra /opt/extra
COPY --from=extra /opt/libc-database /opt/libc-database
RUN apt-get update && apt-get install -y --no-install-recommends photorec python3-pycurl python3-olefile && rm -rf /var/lib/apt/lists/*
# HexStrike looks some tools up under a different name than the one they install as
COPY container/link-names.sh /tmp/link-names.sh
RUN sh /tmp/link-names.sh; rm /tmp/link-names.sh; \
    getcap -r /usr /opt 2>/dev/null | sed 's/ [^ ]*$//' | while read -r f; do setcap -r "$f"; done

# pdf2john needs pyhanko, which Kali does not package
RUN uv venv -q --python 3.12 /opt/pdf2john \
 && uv pip install -q --no-cache --python /opt/pdf2john/bin/python pyhanko \
 && sed -i '1s|^#!.*|#!/opt/pdf2john/bin/python|' /usr/share/john/pdf2john.py

COPY hexstrike_server.py hexstrike_mcp.py /opt/hexstrike/
ENV PATH=/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/extra/bin:/opt/pytools/bin HOME=/work PYTHONUNBUFFERED=1 TERM=xterm
WORKDIR /work
EXPOSE 8888
CMD ["python", "/opt/hexstrike/hexstrike_server.py"]
