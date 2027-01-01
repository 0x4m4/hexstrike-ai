#!/bin/bash
# Downloads pinned upstream releases into /opt/extra/bin. Failures are logged, not fatal.
B=/opt/extra/bin; mkdir -p $B /opt/libc-database; F=/opt/extra/failed.txt; : > $F
G=https://github.com
get(){ curl -fsSL --retry 2 -m 300 "$1" -o "$2"; }
# name url : archive containing a binary called <name>
arc(){ local d; d=$(mktemp -d); (
  get "$2" $d/a && mkdir $d/x && case "$2" in *.zip) python3 -I -m zipfile -e $d/a $d/x;; *) tar -xf $d/a -C $d/x;; esac &&
  f=$(find $d/x -type f -name "${3:-$1}" | head -1) && [ -n "$f" ] && install -m755 "$f" $B/$1 ) || echo "$1" >> $F; }
arc kube-bench $G/aquasecurity/kube-bench/releases/download/v0.17.0/kube-bench_0.17.0_linux_amd64.tar.gz
arc terrascan $G/tenable/terrascan/releases/download/v1.19.9/terrascan_1.19.9_Linux_x86_64.tar.gz
arc gau $G/lc/gau/releases/download/v2.2.4/gau_2.2.4_linux_amd64.tar.gz
arc anew $G/tomnomnom/anew/releases/download/v0.1.1/anew-linux-amd64-0.1.1.tgz
arc qsreplace $G/tomnomnom/qsreplace/releases/download/v0.0.3/qsreplace-linux-amd64-0.0.3.tgz
arc waybackurls $G/tomnomnom/waybackurls/releases/download/v0.1.0/waybackurls-linux-amd64-0.1.0.tgz
arc jaeles $G/jaeles-project/jaeles/releases/download/beta-v0.17.1/jaeles-beta-v0.17.1-linux.zip 'jaeles*'
arc volatility https://downloads.volatilityfoundation.org/releases/2.6/volatility_2.6_lin64_standalone.zip 'volatility_2.6_lin64_standalone'
(get $G/quay/clair/releases/download/v4.9.0/clairctl-linux-amd64 $B/clairctl && chmod 755 $B/clairctl) || echo clairctl >> $F
(get $G/io12/pwninit/releases/download/3.3.3/pwninit $B/pwninit && chmod 755 $B/pwninit) || echo pwninit >> $F
(get $G/Sh1Yo/x8/releases/download/v4.3.0/x86_64-linux-x8.gz /tmp/x8.gz && gunzip -c /tmp/x8.gz > $B/x8 && chmod 755 $B/x8) || echo x8 >> $F
(get $G/Giotino/stegsolve/releases/download/v1.4/StegSolve-1.4.jar /opt/extra/stegsolve.jar &&
  printf '#!/bin/sh\nexec java -jar /opt/extra/stegsolve.jar "$@"\n' > $B/stegsolve && chmod 755 $B/stegsolve) || echo stegsolve >> $F
# Electron desktop apps
(get https://dl.pstmn.io/download/latest/linux_64 /tmp/postman.tgz && tar -xf /tmp/postman.tgz -C /opt/extra && ln -s /opt/extra/Postman/Postman $B/postman) || echo postman >> $F
(get "$G/Kong/insomnia/releases/download/core%4013.5.0/Insomnia.Core-13.5.0.tar.gz" /tmp/ins.tgz && mkdir /opt/extra/insomnia && tar -xf /tmp/ins.tgz -C /opt/extra/insomnia --strip-components=1 && [ -x /opt/extra/insomnia/insomnia ] && ln -s /opt/extra/insomnia/insomnia $B/insomnia) || echo insomnia >> $F
git clone -q --depth 1 $G/niklasb/libc-database /opt/libc-database || echo libc-database >> $F
# outguess has no binary release
(set -e; git clone -q --depth 1 -b 0.4 $G/resurrecting-open-source-projects/outguess /tmp/og; cd /tmp/og; apt-get update -qq; apt-get install -y -qq autoconf automake libtool >/dev/null
 # The bundled JPEG library's generic config turns off function prototypes, which current GCC rejects
 printf '#define %s\n' HAVE_PROTOTYPES HAVE_UNSIGNED_CHAR HAVE_UNSIGNED_SHORT HAVE_STDDEF_H HAVE_STDLIB_H > src/jpeg-6b-steg/jconfig.h
 ./autogen.sh; CFLAGS='-O2 -std=gnu17 -fpermissive -w' ./configure --prefix=/opt/extra; make -j3; make install) > /tmp/og.log 2>&1 || { tail -5 /tmp/og.log; echo outguess >> $F; }
# The original HashPump repo is gone; its author's PyPI package wraps the same code
(set -e; apt-get update -qq; apt-get install -y -qq libssl-dev >/dev/null
# hashpumpy breaks on Python 3.10+; keep its interpreter under /opt/extra so it is copied to the final image
export UV_PYTHON_INSTALL_DIR=/opt/extra/python; uv venv -q --managed-python --python 3.9 /opt/extra/hashpump
uv pip install -q --no-cache --python /opt/extra/hashpump/bin/python hashpumpy setuptools
cat > $B/hashpump <<'PY'
#!/opt/extra/hashpump/bin/python -Wignore
"""hashpump-compatible CLI over hashpumpy: -s signature -d data -k keylength -a additional"""
import argparse, hashpumpy
p = argparse.ArgumentParser()
p.add_argument("-s", "--signature", required=True); p.add_argument("-d", "--data", required=True)
p.add_argument("-k", "--keylength", type=int, required=True); p.add_argument("-a", "--additional", required=True)
a = p.parse_args()
sig, msg = hashpumpy.hashpump(a.signature, a.data, a.additional, a.keylength)
print(sig); print(repr(msg)[2:-1] if isinstance(msg, bytes) else msg)
PY
chmod 755 $B/hashpump; $B/hashpump -s 6d5f807e23db210bc254a28be2d6759a0f5f5d99 -d 'count=10' -k 14 -a '&x=1') || echo hashpump >> $F
echo "EXTRA FAILED:"; cat $F
