#!/bin/sh
# link <name HexStrike looks for> <real command or path>
PATH=$PATH:/opt/venv/bin:/opt/extra/bin:/opt/pytools/bin:/usr/sbin:/sbin
link(){ t=$(command -v "$2") && { [ -e "/usr/local/bin/$1" ] || ln -s "$t" "/usr/local/bin/$1"; } || echo "no target for $1 ($2)"; }
link bulk-extractor bulk_extractor; link exploit-db searchsploit; link metasploit msfconsole; link shodan-cli shodan; link censys-cli censys
link one-gadget one_gadget; link ropgadget ROPgadget; link volatility3 vol; link vol.py vol; link scout-suite scout; link pwntools pwn; link photorec photorec
link analyzeHeadless /usr/share/ghidra/support/analyzeHeadless

# Default wordlist and rule paths in hexstrike_server.py that Kali ships elsewhere
data(){ [ -e "$1" ] && return; [ -e "$2" ] || { echo "no file for $1 ($2)"; return; }; mkdir -p "$(dirname "$1")"; ln -s "$2" "$1"; }
L=/usr/share/seclists/Discovery/Web-Content
data /usr/share/wordlists/dirbuster/directory-list-2.3-medium.txt $L/DirBuster-2007_directory-list-2.3-medium.txt
data /usr/share/wordlists/dirsearch/common.txt $L/common.txt
data /usr/share/wordlists/api/api-endpoints.txt $L/api/api-endpoints.txt
data /usr/share/wordlists/x8/params.txt $L/burp-parameter-names.txt
data /usr/share/hashcat/rules/best64.rule /usr/share/hashcat/rules/best66.rule  # renamed upstream
data /opt/stegsolve/stegsolve.jar /opt/extra/stegsolve.jar

# HexStrike's venv comes first in PATH, so Kali launchers that call a bare "python3"
# would run without their own libraries. Point them at the system interpreter.
for f in /usr/bin/*; do
  [ -f "$f" ] || continue
  first=$(head -c 60 "$f" 2>/dev/null | tr '\0' ' ' | head -n 1)
  case "$first" in
    '#!/usr/bin/env python3'*|'#! /usr/bin/env python3'*) sed -i --follow-symlinks '1s|^#! */usr/bin/env python3|#!/usr/bin/python3|' "$f" ;;
    '#!'*sh*) grep -q '^exec python3 ' "$f" && sed -i --follow-symlinks 's|^exec python3 |exec /usr/bin/python3 |' "$f" ;;
  esac
done
true
