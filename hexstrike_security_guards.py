"""Fail-closed security guards for HexStrike MCP tools (Issue #320).

Addresses Permiscope findings PSC-AGENT-001, PSC-AGENT-003, and PSC-AGENT-005.
These client-side MCP guards do NOT replace server-side authorization, sandboxing,
or symlink checks (`resolve().is_relative_to(base_dir)` / `O_NOFOLLOW`) inside
`hexstrike_server.py`. Operators must keep the backend bound to loopback or behind
TLS with authentication.

Enforcement architecture:
- Centralized choke point `validate_api_request(endpoint, payload)` runs inside
  `HexStrikeClient.safe_get` and `HexStrikeClient.safe_post` BEFORE any HTTP call.
- Strict endpoint canonicalization blocks trailing/duplicate slashes, `..`, `%`,
  `\\`, `?`, and `#` bypasses, and validates positive integer `pid` on process routes.
- All file-write keys (`filename`, `output_file`, `output_dir`, `report_dir`,
  `output`, `cover_file` on embed, `anew` positional output, and `api/payloads/generate`)
  require `HEXSTRIKE_ALLOW_FILE_WRITE=1`, strict non-sensitive relative paths,
  boolean flags, and a 10 MiB UTF-8 size cap.
"""

from __future__ import annotations

import ipaddress
import os
import re
import shlex
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Mapping, Optional, Tuple
from urllib.parse import urlparse

_UNSET: Any = object()

_CONTROL_CHAR_RE = re.compile(
    r"[\x00-\x1f\x7f\x80-\x9f\u00a0\u00ad\u061c\u1680\u180e"
    r"\u2000-\u200f\u2028-\u202f\u205f-\u206f\ufeff\u3000]"
)
_PRINTABLE_ASCII_RE = re.compile(r"^[\x20-\x7e]+$")
_SHELL_META_RE = re.compile(
    r"(?:[\x00-\x1f\x7f\x80-\x9f\u00a0\u00ad\u061c\u1680\u180e"
    r"\u2000-\u200f\u2028-\u202f\u205f-\u206f\ufeff\u3000]"
    r"|[;&|<>$`\\'\"%{}()*?~#!^]|\$\()"
)
_URL_SHELL_CHAIN_RE = re.compile(r"(?:[;|`<>]|\$\(|&&|\|\|)")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_PROCESS_ROUTE_RE = re.compile(r"^api/processes/(?:status|terminate|pause|resume)/[1-9][0-9]*$")
_PORTS_RE = re.compile(r"^[0-9,\-TU:]{1,128}$")
_TIMING_RE = re.compile(r"^-?T[0-5]$")
_SAFE_URL_RE = re.compile(r"^https?://[^\s'\"<>`;|&$]+$", re.I)

_ALLOWED_NETEXEC_PROTOCOLS = frozenset(
    {"smb", "ssh", "winrm", "ldap", "mssql", "ftp", "rdp", "wmi", "vnc", "nfs"}
)
_ALLOWED_NETEXEC_FLAGS = frozenset(
    {
        "--shares",
        "--users",
        "--groups",
        "--sessions",
        "--loggedon-users",
        "--pass-pol",
        "--rid-brute",
        "--local-auth",
        "--smb-timeout",
        "--port",
        "--timeout",
        "-t",
        "--threads",
        "--continue-on-success",
        "--no-bruteforce",
        "--dns-server",
        "--domain",
        "-d",
        "-k",
        "--kerberos",
    }
)
_NETEXEC_VALUE_FLAGS = frozenset(
    {"--smb-timeout", "--port", "--timeout", "-t", "--threads", "--dns-server", "--domain", "-d"}
)
_SAFE_TARGET_RE = re.compile(r"^[A-Za-z0-9\[][A-Za-z0-9._:\-\[\]]{0,255}(?:/[0-9]{1,2})?$")
_SAFE_MODULE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$")
_SAFE_ENV_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$")
_SAFE_HASH_RE = re.compile(r"^[0-9A-Fa-f:]{1,128}$")
_SAFE_PY_PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\]=<>,]{0,127}$")
_SAFE_NSE_SCRIPTS_RE = re.compile(r"^[A-Za-z0-9_,\-]{1,256}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_RESERVED_STEMS = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$", "clock$"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_SENSITIVE_PATH_SEGMENTS = frozenset(
    {
        ".git",
        ".github",
        ".ssh",
        ".bashrc",
        ".bash_profile",
        ".bash_logout",
        ".profile",
        ".zshrc",
        ".gnupg",
        ".aws",
        ".kube",
        ".netrc",
        ".npmrc",
        ".pypirc",
        ".docker",
        ".config",
    }
)
_MAX_FILE_WRITE_BYTES = 10 * 1024 * 1024

_DEFAULT_COMMAND_ALLOWLIST = frozenset(
    {
        "nmap",
        "httpx",
        "subfinder",
        "nuclei",
        "ffuf",
        "gobuster",
        "nikto",
        "sqlmap",
        "dig",
        "whois",
        "host",
        "nslookup",
        "whatweb",
        "sslscan",
        "testssl.sh",
    }
)
_BLOCKED_LONG_PREFIXES = (
    "log-",
    "script-",
    "output-",
    "file-",
    "os-",
    "sql-",
    "jsonfile",
    "store-resp",
)
_BLOCKED_LONG_FLAGS = (
    "os-shell",
    "os-cmd",
    "os-pwn",
    "os-bof",
    "udf-inject",
    "shared-lib",
    "tamper",
    "preprocess",
    "postprocess",
    "second-req",
    "session-file",
    "traffic-file",
    "results-file",
    "save",
    "auth-file",
    "proxy-file",
    "load-cookies",
    "input-file",
    "csvfile",
    "htmlfile",
    "list",
    "jsonl-export",
    "markdown-export",
    "sarif-export",
    "report-config",
    "secret-file",
    "sql-query",
    "store-response-dir",
    "eval",
    "exec",
    "script",
    "script-args",
    "script-args-file",
    "datadir",
    "resume",
    "stylesheet",
    "sql-shell",
    "sql-file",
    "file-write",
    "file-read",
    "file-dest",
    "config",
    "request-file",
    "custom-plugin",
    "plugins",
    "openssl",
    "logfile",
    "outprefix",
    "output",
    "output-dir",
    "code",
    "templates",
    "workflows",
    "xml",
    "har",
    "debug-log",
    "shell",
    "update",
    "purge",
    "tmp-dir",
    "web-root",
    "add-ca",
    "client-certs",
)
_GLOBAL_BLOCKED_SHORT_FLAGS = (
    "-oN",
    "-oX",
    "-oG",
    "-oS",
    "-oA",
    "-iL",
    "-sC",
    "-A",
    "-je",
    "-me",
    "-se",
    "-srd",
    "-rc",
    "-sfp",
    "-dL",
    "-pc",
    "-Save",
)
_PER_TOOL_BLOCKED_SHORTS: dict[str, tuple[str, ...]] = {
    "sqlmap": ("-c", "-r", "-m", "-l", "-x", "-s", "-t"),
    "ffuf": ("-od",),
    "subfinder": ("-oD", "-oJ", "-up"),
    "whatweb": ("-p", "-i"),
    "nuclei": ("-t", "-w", "-l", "-ud", "-ut", "-up", "-r"),
    "testssl.sh": ("-oL", "-oJ", "-oC", "-oH", "-oP"),
    "dig": ("-f", "-k"),
    "httpx": ("-l", "-sr", "-oa", "-up"),
}
_GATED_INTERACTIVE_ENDPOINTS = frozenset(
    {
        "api/tools/gdb",
        "api/tools/gdb-peda",
        "api/tools/radare2",
        "api/tools/ghidra",
        "api/tools/metasploit",
        "api/tools/rpcclient",
        "api/tools/msfvenom",
        "api/tools/pwninit",
        "api/tools/pacu",
        "api/tools/responder",
        "api/tools/pwntools",
        "api/tools/angr",
    }
)
_OUTPUT_WRITE_KEYS = ("output_file", "output_dir", "report_dir", "output")
_AUTORECON_OVERRIDE_KEYS = (
    "nmap",
    "nmap_append",
    "curl_path",
    "dirbuster_tool",
    "plugins_dir",
    "add_plugins_dir",
)
_PATH_READ_KEYS = (
    "config",
    "config_file",
    "global_file",
    "rules_file",
    "project_file",
    "scan_config",
    "signatures",
    "template",
    "config_dir",
    "target_file",
    "hash_file",
    "memory_file",
    "file_path",
    "input_file",
    "libc_path",
    "username_file",
    "password_file",
    "directory",
    "iac_dir",
    "wordlist",
    "core_file",
)
_SAFE_STR_FIELD_KEYS = (
    "commands",
    "options",
    "module",
    "binary",
    "target_binary",
    "target_host",
    "exploit_type",
    "find_address",
    "avoid_addresses",
    "analysis_type",
    "project_name",
)
_SENSITIVE_KEY_TOKENS = (
    "password",
    "passphrase",
    "passwd",
    "pwd",
    "hash",
    "secret",
    "token",
    "api_key",
    "api-key",
    "apikey",
    "private_key",
    "auth",
    "cookie",
    "credential",
    "creds",
    "session_id",
)
_ADJACENT_SECRET_FLAGS = frozenset(
    {
        "--password",
        "--passphrase",
        "--passwd",
        "--pwd",
        "-p",
        "-h",
        "--token",
        "--api-key",
        "--secret",
        "--hash",
        "--hashes",
        "--cookie",
        "--creds",
    }
)
_BLOCKED_ARCHIVE_SUFFIXES = (".whl", ".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip", ".egg", ".pyz")


def _safe_token(value: str, max_len: int = 40) -> str:
    cleaned = _CONTROL_CHAR_RE.sub("", _ANSI_RE.sub("", str(value)))
    cleaned = cleaned.replace("\r", "").replace("\n", "")
    return cleaned[:max_len]


def _env_enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _active_command_allowlist() -> frozenset[str]:
    if "HEXSTRIKE_COMMAND_ALLOWLIST" in os.environ:
        raw = os.environ["HEXSTRIKE_COMMAND_ALLOWLIST"]
        items: set[str] = set()
        for tok in raw.split(","):
            name = tok.strip().lower()
            if name.endswith(".exe"):
                name = name[:-4]
            if name:
                items.add(name)
        return frozenset(items)
    return _DEFAULT_COMMAND_ALLOWLIST


def sanitize_log_text(value: Any, max_len: int = 240) -> str:
    """Strip ANSI/control chars and redact secrets, headers, userinfo, CLI flags, and JSON values."""
    text = _ANSI_RE.sub("", str(value))
    text = _CONTROL_CHAR_RE.sub(" ", text)
    text = re.sub(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^\s]+@", r"\1[REDACTED]@", text)
    text = re.sub(r"(?i)(authorization\s*[:=]\s*[A-Za-z]+\s+)\S+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [REDACTED]", text)
    text = re.sub(r"(?i)(cookie\s*[:=]\s*)[^\r\n]+", r"\1[REDACTED]", text)
    text = re.sub(
        r"(?:^|(?<=\s))(-H)(?:=|\s+)(?:\"[^\"]*\"|'[^']*'|\S+)",
        r"\1 [REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)(?:^|(?<=\s))(--password|--passphrase|--passwd|--pwd|--token|--api-key|--secret|--hash|--hashes|--cookie|--creds|--aeskey|--header|-p)(?:=|\s+)(?:\"[^\"]*\"|'[^']*'|\S+)",
        r"\1 [REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)([\"']?(?:authorization|bearer|token|password|passphrase|passwd|pwd|hash|hashes|api[_-]?key|secret|cookie|credential|creds|auth|private[_-]?key|session[_-]?id)[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|\S+)",
        r"\1[REDACTED]",
        text,
    )
    return text[:max_len]


def redact_mapping(data: Optional[Mapping[str, Any]], _depth: int = 0, _max_depth: int = 6) -> dict[str, Any]:
    """Return a redacted copy of `data` recursing over mappings, lists, tuples, and sets safely."""
    if not isinstance(data, Mapping):
        return {}
    if _depth >= _max_depth:
        return {"_truncated": True}
    out: dict[str, Any] = {}
    for k, v in data.items():
        kl = str(k).lower()
        if any(tok in kl for tok in _SENSITIVE_KEY_TOKENS):
            out[str(k)] = "[REDACTED]"
        else:
            out[str(k)] = _redact_value(v, _depth + 1, _max_depth)
    return out


def _redact_value(v: Any, depth: int, max_depth: int) -> Any:
    if depth >= max_depth:
        return "[TRUNCATED]"
    if isinstance(v, Mapping):
        return redact_mapping(v, depth, max_depth)
    if isinstance(v, (list, tuple)):
        items: list[Any] = []
        redact_next = False
        for item in v:
            if redact_next:
                items.append("[REDACTED]")
                redact_next = False
                continue
            if isinstance(item, str) and item.strip().lower() in _ADJACENT_SECRET_FLAGS:
                items.append(item)
                redact_next = True
                continue
            items.append(_redact_value(item, depth + 1, max_depth))
        return type(v)(items) if isinstance(v, tuple) else items
    if isinstance(v, (set, frozenset)):
        return sorted(str(_redact_value(item, depth + 1, max_depth)) for item in v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{type(v).__name__}:{len(v)}>"
    if isinstance(v, str):
        return sanitize_log_text(v, max_len=160)
    return v


def is_insecure_remote_url(server_url: str) -> bool:
    """Return True when a non-loopback server URL uses plaintext HTTP."""
    parsed = urlparse(str(server_url or ""))
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme.lower() != "http" or not host:
        return False
    if host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def reject_shell_metacharacters(value: str, label: str = "input") -> Optional[str]:
    """Return an error message if `value` contains shell control or injection tokens."""
    if not isinstance(value, str):
        return f"Invalid {label}: expected string"
    if _SHELL_META_RE.search(value):
        return f"Blocked {label}: contains prohibited shell metacharacters or control tokens"
    return None


def _is_blocked_flag(tok: str, tool: str = "") -> Optional[str]:
    """Return the matched dangerous flag if `tok` matches a blocked long/short/prefixed flag."""
    if not tok.startswith("-") or tok == "-":
        return None
    raw_flag = tok.split("=", 1)[0]
    if raw_flag.startswith("-o"):
        return "-o"
    for short in _GLOBAL_BLOCKED_SHORT_FLAGS:
        if raw_flag == short or (len(short) >= 2 and raw_flag.startswith(short)):
            return short
    tool_l = tool.strip().lower()
    if tool_l.endswith(".exe"):
        tool_l = tool_l[:-4]
    if tool_l == "nmap" and raw_flag.startswith("-") and not raw_flag.startswith("--"):
        cluster = raw_flag[1:]
        if cluster.startswith("s") and "C" in cluster[1:]:
            return "-sC"
        if "A" in cluster:
            return "-A"
    for short in _PER_TOOL_BLOCKED_SHORTS.get(tool_l, ()):
        if tool_l == "nuclei" and short == "-r" and raw_flag == "-rate-limit":
            continue
        if raw_flag == short or raw_flag.startswith(short):
            return short

    stripped = raw_flag.lstrip("-").lower()
    if not stripped:
        return None
    for prefix in _BLOCKED_LONG_PREFIXES:
        if stripped.startswith(prefix):
            return f"--{stripped}"
    for blocked in _BLOCKED_LONG_FLAGS:
        if stripped == blocked or (len(stripped) >= 2 and blocked.startswith(stripped)):
            return f"--{blocked}"
    return None


def validate_relative_safe_path(
    filename: str,
    label: str = "path",
    allow_dot: bool = False,
    deny_sensitive: bool = False,
) -> Tuple[bool, str, str]:
    """Validate a strict relative file path and return `(ok, err, normalized_posix_path)`."""
    if not isinstance(filename, str) or not filename.strip():
        return False, f"Blocked empty or invalid {label}", ""
    raw = filename.strip()
    if _CONTROL_CHAR_RE.search(raw) or _SHELL_META_RE.search(raw):
        return False, f"Blocked {label}: contains prohibited control or metacharacter tokens", ""
    if ":" in raw or "~" in raw or "*" in raw or "?" in raw or "%" in raw:
        return False, f"Blocked {label}: drive prefixes, ADS, tilde, globs, or '%' are forbidden", ""
    if allow_dot and raw == ".":
        return True, "", "."
    if raw.startswith(("/", "\\")):
        return False, f"Blocked absolute or UNC {label}", ""
    win_p = PureWindowsPath(raw)
    if win_p.drive or win_p.root or win_p.is_absolute():
        return False, f"Blocked absolute or drive-relative {label}", ""
    posix_raw = raw.replace("\\", "/")
    posix_p = PurePosixPath(posix_raw)
    if posix_p.is_absolute() or posix_p.root:
        return False, f"Blocked absolute {label}", ""

    segments = posix_raw.split("/")
    clean_parts: list[str] = []
    for seg in segments:
        if seg in ("", "."):
            continue
        if seg.endswith((" ", ".")):
            return False, f"Blocked {label}: segment trailing spaces or dots are forbidden", ""
        seg_clean = seg.rstrip(" .")
        if seg_clean == "..":
            return False, f"Blocked path traversal in {label}", ""
        stem = seg.split(".", 1)[0].rstrip(" ").lower()
        if stem in _WINDOWS_RESERVED_STEMS:
            return False, f"Blocked Windows reserved device name in {label}", ""
        if deny_sensitive:
            sl = seg.lower()
            if sl in _SENSITIVE_PATH_SEGMENTS or sl.startswith(".env"):
                return False, f"Blocked sensitive {label} target", ""
        clean_parts.append(seg)

    if not clean_parts:
        if allow_dot:
            return True, "", "."
        return False, f"Blocked workspace root {label}", ""
    if clean_parts[0].startswith("-"):
        return False, f"Blocked {label}: leading hyphen segment is forbidden", ""
    return True, "", "/".join(clean_parts)


def validate_additional_args(tool_name: str, additional_args: str) -> Tuple[bool, str, str]:
    """Validate optional `additional_args` strings against ASCII/meta/dangerous flags."""
    if not isinstance(additional_args, str):
        return False, f"Invalid {tool_name} additional_args: expected string", ""
    if not additional_args:
        return True, "", ""
    if _CONTROL_CHAR_RE.search(additional_args) or not _PRINTABLE_ASCII_RE.fullmatch(additional_args):
        return False, f"Blocked {tool_name} additional_args: non-ASCII or control chars forbidden", ""
    norm = additional_args.strip()
    if not norm:
        return True, "", ""
    meta_err = reject_shell_metacharacters(norm, f"{tool_name} additional_args")
    if meta_err:
        return False, meta_err, ""
    try:
        tokens = shlex.split(norm, posix=True)
    except ValueError:
        return False, f"Blocked malformed {tool_name} additional_args quoting", ""
    tool_short = tool_name.rsplit("/", 1)[-1].lower()
    for tok in tokens:
        matched = _is_blocked_flag(tok, tool_short)
        if matched:
            return False, f"Blocked dangerous flag '{_safe_token(matched)}' in {tool_name}", ""
    return True, "", shlex.join(tokens)


def validate_execute_command(command: str) -> Tuple[bool, str]:
    """Validate `execute_command` input fail-closed before forwarding to backend API."""
    if not _env_enabled("HEXSTRIKE_ALLOW_RAW_COMMANDS"):
        return (
            False,
            "execute_command is disabled by default (Issue #320). "
            "Use narrow parameterized scanner tools or set HEXSTRIKE_ALLOW_RAW_COMMANDS=1 explicitly.",
        )
    if not isinstance(command, str) or not command.strip():
        return False, "Blocked empty or invalid command"
    if _CONTROL_CHAR_RE.search(command) or not _PRINTABLE_ASCII_RE.fullmatch(command):
        return False, "Blocked command: non-ASCII or control characters are forbidden"
    cmd_clean = command.strip()
    meta_err = reject_shell_metacharacters(cmd_clean, "command")
    if meta_err:
        return False, meta_err
    try:
        tokens = shlex.split(cmd_clean, posix=True)
    except ValueError:
        return False, "Blocked malformed command quoting"
    if not tokens:
        return False, "Blocked empty parsed command"
    raw_bin = tokens[0]
    if "/" in raw_bin or "\\" in raw_bin or ":" in raw_bin:
        return False, "Blocked command binary with explicit path; use bare command name only"
    binary = raw_bin.lower()
    if binary.endswith(".exe"):
        binary = binary[:-4]
    allowlist = _active_command_allowlist()
    if not allowlist:
        return False, "Blocked command: HEXSTRIKE_COMMAND_ALLOWLIST is empty"
    if binary not in allowlist:
        return False, f"Blocked command binary '{_safe_token(binary)}': not in allowlist"
    for tok in tokens[1:]:
        matched = _is_blocked_flag(tok, binary)
        if matched:
            return False, f"Blocked dangerous command flag '{_safe_token(matched)}'"
    return True, ""


def validate_python_execution(script: str, env_name: str = "default", filename: str = "") -> Tuple[bool, str, str, str]:
    """Require explicit operator opt-in and safe env/filename before running Python code."""
    if not _env_enabled("HEXSTRIKE_ALLOW_PYTHON_EXEC"):
        return (
            False,
            "Python execution is disabled by default (Issue #320). "
            "Set HEXSTRIKE_ALLOW_PYTHON_EXEC=1 only inside an isolated sandbox.",
            "",
            "",
        )
    if not isinstance(script, str) or not script.strip():
        return False, "Blocked empty or invalid Python script", "", ""
    if "\x00" in script:
        return False, "Blocked Python script containing null bytes", "", ""
    if not isinstance(env_name, str) or not _SAFE_ENV_NAME_RE.fullmatch(env_name.strip()):
        return False, "Blocked invalid Python environment name", "", ""
    norm_env = env_name.strip()
    norm_file = ""
    if filename:
        ok, err, norm_file = validate_relative_safe_path(filename, "script filename", deny_sensitive=True)
        if not ok:
            return False, err, "", ""
    return True, "", norm_env, norm_file


def validate_python_package_install(package: str, env_name: str = "default") -> Tuple[bool, str, str, str]:
    """Require opt-in and strict PyPI package/env validation before running pip install."""
    if not _env_enabled("HEXSTRIKE_ALLOW_PYTHON_EXEC"):
        return (
            False,
            "install_python_package is disabled by default (Issue #320). "
            "Set HEXSTRIKE_ALLOW_PYTHON_EXEC=1 only inside an isolated sandbox.",
            "",
            "",
        )
    if not isinstance(package, str):
        return False, "Blocked invalid Python package specifier", "", ""
    pkg = package.strip()
    if _CONTROL_CHAR_RE.search(pkg) or not _SAFE_PY_PACKAGE_RE.fullmatch(pkg):
        return False, "Blocked invalid Python package specifier", "", ""
    pl = pkg.lower()
    if ".." in pkg or "://" in pkg or pl.endswith(_BLOCKED_ARCHIVE_SUFFIXES):
        return False, "Blocked unsafe Python package specifier", "", ""
    if not isinstance(env_name, str) or not _SAFE_ENV_NAME_RE.fullmatch(env_name.strip()):
        return False, "Blocked invalid Python environment name", "", ""
    return True, "", pkg, env_name.strip()


def validate_file_write(
    filename: str,
    content: Optional[Any] = None,
    flag_val: Any = _UNSET,
) -> Tuple[bool, str, str]:
    """Require explicit opt-in, strict non-sensitive relative path, bool flags, and size cap."""
    if not _env_enabled("HEXSTRIKE_ALLOW_FILE_WRITE"):
        return (
            False,
            "File write operations are disabled by default (Issue #320). "
            "Set HEXSTRIKE_ALLOW_FILE_WRITE=1 explicitly to allow writes.",
            "",
        )
    if flag_val is not _UNSET and not isinstance(flag_val, bool):
        return False, "Blocked file write: boolean flag expected", ""
    if content is not None:
        if not isinstance(content, str):
            return False, "Blocked file write: content must be string", ""
        if len(content.encode("utf-8")) > _MAX_FILE_WRITE_BYTES:
            return False, "Blocked file write: content exceeds 10 MiB limit", ""
    return validate_relative_safe_path(filename, "filename", deny_sensitive=True)


def validate_file_delete(filename: str, confirm: bool) -> Tuple[bool, str, str]:
    """Enforce opt-in, explicit confirmation, and strict non-sensitive relative path."""
    if not _env_enabled("HEXSTRIKE_ALLOW_FILE_DELETE"):
        return (
            False,
            "delete_file is disabled by default (Issue #320). "
            "Set HEXSTRIKE_ALLOW_FILE_DELETE=1 explicitly to allow destructive deletions.",
            "",
        )
    if confirm is not True:
        return False, "delete_file requires confirm=True after explicit human approval.", ""
    return validate_relative_safe_path(filename, "filename", deny_sensitive=True)


def validate_netexec_args(
    target: str,
    protocol: str,
    username: str = "",
    password: str = "",
    hash_value: str = "",
    module: str = "",
    additional_args: str = "",
) -> Tuple[bool, str, dict[str, str]]:
    """Validate and normalize parameterized `netexec_scan` inputs with strict flag allowlist."""
    for label, val in (
        ("target", target),
        ("protocol", protocol),
        ("username", username),
        ("password", password),
        ("hash_value", hash_value),
        ("module", module),
        ("additional_args", additional_args),
    ):
        if not isinstance(val, str):
            return False, f"Invalid {label}: expected string", {}

    t_norm = target.strip()
    if (
        not _SAFE_TARGET_RE.fullmatch(t_norm)
        or t_norm.startswith("-")
        or ".." in t_norm
        or _DRIVE_PREFIX_RE.match(t_norm)
    ):
        return False, "Blocked invalid netexec target format", {}

    proto = protocol.strip().lower()
    if proto not in _ALLOWED_NETEXEC_PROTOCOLS:
        return False, f"Blocked unsupported netexec protocol '{_safe_token(proto)}'", {}

    m_norm = module.strip()
    if m_norm and (not _SAFE_MODULE_RE.fullmatch(m_norm) or m_norm.startswith("-")):
        return False, "Blocked invalid netexec module name", {}

    u_norm = username.strip()
    if len(u_norm) > 128 or u_norm.startswith("-") or re.search(r"\s", u_norm):
        return False, "Blocked invalid netexec username", {}

    p_norm = password
    if len(p_norm) > 256 or p_norm.lstrip().startswith("-") or re.search(r"\s", p_norm):
        return False, "Blocked invalid netexec password", {}

    h_norm = hash_value.strip()
    if h_norm and (h_norm.startswith("-") or not _SAFE_HASH_RE.fullmatch(h_norm)):
        return False, "Blocked invalid netexec hash format", {}

    for label, val in (
        ("username", u_norm),
        ("password", p_norm),
        ("hash_value", h_norm),
        ("additional_args", additional_args),
    ):
        err = reject_shell_metacharacters(val, label)
        if err:
            return False, err, {}

    a_norm = additional_args.strip()
    if a_norm:
        if not _PRINTABLE_ASCII_RE.fullmatch(a_norm):
            return False, "Blocked netexec additional_args: non-ASCII chars forbidden", {}
        try:
            extra_tokens = shlex.split(a_norm, posix=True)
        except ValueError:
            return False, "Blocked malformed netexec additional_args quoting", {}
        expect_value = False
        for tok in extra_tokens:
            if tok.startswith("-"):
                flag = tok.split("=", 1)[0]
                if flag not in _ALLOWED_NETEXEC_FLAGS:
                    return False, f"Blocked disallowed netexec flag '{_safe_token(flag)}'", {}
                expect_value = (flag in _NETEXEC_VALUE_FLAGS) and ("=" not in tok)
            else:
                if not expect_value:
                    return False, "Blocked unexpected positional token in netexec additional_args", {}
                expect_value = False
        a_norm = shlex.join(extra_tokens)

    return True, "", {
        "target": t_norm,
        "protocol": proto,
        "username": u_norm,
        "password": p_norm,
        "hash_value": h_norm,
        "module": m_norm,
        "additional_args": a_norm,
    }


def canonicalize_endpoint(endpoint: str) -> Tuple[bool, str, str]:
    """Validate and canonicalize an API endpoint path fail-closed."""
    raw = str(endpoint or "")
    if not raw or _CONTROL_CHAR_RE.search(raw) or re.search(r"\s", raw):
        return False, "Blocked invalid API endpoint", ""
    if not re.fullmatch(r"[A-Za-z0-9/_-]+", raw):
        return False, "Blocked unsafe API endpoint characters", ""
    if raw.startswith("/") or raw.endswith("/") or "//" in raw:
        return False, "Blocked unsafe API endpoint path", ""
    if any(seg in ("", ".", "..") for seg in raw.split("/")):
        return False, "Blocked unsafe API endpoint segment", ""
    return True, "", raw.lower()


_canonicalize_endpoint = canonicalize_endpoint


def validate_api_request(endpoint: str, payload: Optional[Mapping[str, Any]]) -> Tuple[bool, str, dict[str, Any]]:
    """Centralized fail-closed choke point invoked by `HexStrikeClient.safe_get` / `safe_post`."""
    ok_ep, err_ep, ep = _canonicalize_endpoint(endpoint)
    if not ok_ep:
        return False, err_ep, {}

    data = dict(payload) if isinstance(payload, Mapping) else {}

    if ep.startswith("api/processes/"):
        if ep not in {"api/processes/list", "api/processes/dashboard"} and not _PROCESS_ROUTE_RE.fullmatch(ep):
            return False, "Blocked invalid process endpoint or PID", {}
        return True, "", data

    if ep == "api/command":
        cmd = data.get("command", "")
        ok, err = validate_execute_command(cmd)
        if not ok:
            return False, err, {}
        data["command"] = cmd.strip()
        if "use_cache" in data and not isinstance(data["use_cache"], bool):
            return False, "Blocked command: use_cache must be boolean", {}
        return True, "", data

    if ep == "api/files/create":
        b_flag = data["binary"] if "binary" in data else _UNSET
        ok, err, norm = validate_file_write(data.get("filename", ""), content=data.get("content"), flag_val=b_flag)
        if not ok:
            return False, err, {}
        data["filename"] = norm
        return True, "", data

    if ep == "api/files/modify":
        a_flag = data["append"] if "append" in data else _UNSET
        ok, err, norm = validate_file_write(data.get("filename", ""), content=data.get("content"), flag_val=a_flag)
        if not ok:
            return False, err, {}
        data["filename"] = norm
        return True, "", data

    if ep == "api/files/delete":
        confirm = data.pop("confirm", False)
        ok, err, norm = validate_file_delete(data.get("filename", ""), confirm)
        if not ok:
            return False, err, {}
        data["filename"] = norm
        return True, "", data

    if ep == "api/files/list":
        ok, err, norm = validate_relative_safe_path(
            data.get("directory", "."), "directory", allow_dot=True, deny_sensitive=True
        )
        if not ok:
            return False, err, {}
        data["directory"] = norm
        return True, "", data

    if ep == "api/payloads/generate":
        if not _env_enabled("HEXSTRIKE_ALLOW_FILE_WRITE"):
            return (
                False,
                "generate_payload is disabled by default (Issue #320). "
                "Set HEXSTRIKE_ALLOW_FILE_WRITE=1 explicitly to allow file generation.",
                {},
            )
        size = data.get("size", 1024)
        if not isinstance(size, int) or isinstance(size, bool) or size < 0 or size > _MAX_FILE_WRITE_BYTES:
            return False, "Blocked generate_payload: invalid or oversized payload size", {}
        pattern = data.get("pattern", "A")
        if not isinstance(pattern, str) or len(pattern) > 1024:
            return False, "Blocked generate_payload: invalid pattern", {}
        if data.get("filename"):
            ok, err, norm = validate_relative_safe_path(data["filename"], "filename", deny_sensitive=True)
            if not ok:
                return False, err, {}
            data["filename"] = norm
        return True, "", data

    if ep == "api/python/execute":
        ok, err, norm_env, norm_file = validate_python_execution(
            data.get("script", ""),
            data.get("env_name", "default"),
            data.get("filename", ""),
        )
        if not ok:
            return False, err, {}
        data["env_name"] = norm_env
        if norm_file:
            data["filename"] = norm_file
        return True, "", data

    if ep == "api/python/install":
        ok, err, norm_pkg, norm_env = validate_python_package_install(
            data.get("package", ""),
            data.get("env_name", "default"),
        )
        if not ok:
            return False, err, {}
        data["package"] = norm_pkg
        data["env_name"] = norm_env
        return True, "", data

    if ep == "api/tools/netexec":
        ok, err, clean = validate_netexec_args(
            data.get("target", ""),
            data.get("protocol", "smb"),
            data.get("username", ""),
            data.get("password", ""),
            data.get("hash", ""),
            data.get("module", ""),
            data.get("additional_args", ""),
        )
        if not ok:
            return False, err, {}
        data.update(
            {
                "target": clean["target"],
                "protocol": clean["protocol"],
                "username": clean["username"],
                "password": clean["password"],
                "hash": clean["hash_value"],
                "module": clean["module"],
                "additional_args": clean["additional_args"],
            }
        )
        return True, "", data

    if ep in _GATED_INTERACTIVE_ENDPOINTS:
        if not _env_enabled("HEXSTRIKE_ALLOW_RAW_COMMANDS"):
            return (
                False,
                f"{ep} is disabled by default (Issue #320). Set HEXSTRIKE_ALLOW_RAW_COMMANDS=1 explicitly.",
                {},
            )
        if data.get("script_file") or data.get("script_content"):
            if not _env_enabled("HEXSTRIKE_ALLOW_PYTHON_EXEC"):
                return (
                    False,
                    f"{ep} script execution requires HEXSTRIKE_ALLOW_PYTHON_EXEC=1 (Issue #320).",
                    {},
                )
        if data.get("script_file"):
            ok, err, norm_sf = validate_relative_safe_path(data["script_file"], "script_file", deny_sensitive=True)
            if not ok:
                return False, err, {}
            data["script_file"] = norm_sf

    if ep.startswith(("api/tools/", "api/intelligence/")):
        tool_short = ep.rsplit("/", 1)[-1]

        for fkey in _OUTPUT_WRITE_KEYS:
            if data.get(fkey):
                ok, err, norm = validate_file_write(data[fkey])
                if not ok:
                    return False, err, {}
                data[fkey] = norm

        if ep == "api/tools/steghide" and str(data.get("action", "")).strip().lower() == "embed" and data.get("cover_file"):
            ok, err, norm = validate_file_write(data["cover_file"])
            if not ok:
                return False, err, {}
            data["cover_file"] = norm

        if ep == "api/tools/autorecon":
            for okey in _AUTORECON_OVERRIDE_KEYS:
                val = data.get(okey)
                if val:
                    if not _env_enabled("HEXSTRIKE_ALLOW_RAW_COMMANDS"):
                        return False, f"autorecon {okey} requires HEXSTRIKE_ALLOW_RAW_COMMANDS=1 (Issue #320).", {}
                    err = reject_shell_metacharacters(val, okey)
                    if err:
                        return False, err, {}
                    if okey in ("plugins_dir", "add_plugins_dir"):
                        ok, perr, norm = validate_relative_safe_path(val, okey, deny_sensitive=True)
                        if not ok:
                            return False, perr, {}
                        data[okey] = norm

        if data.get("additional_args"):
            ok, err, norm_args = validate_additional_args(ep, data["additional_args"])
            if not ok:
                return False, err, {}
            if ep == "api/tools/anew":
                for tok in shlex.split(norm_args, posix=True):
                    if not tok.startswith("-"):
                        ok_w, err_w, _ = validate_file_write(tok)
                        if not ok_w:
                            return False, err_w, {}
            data["additional_args"] = norm_args

        if data.get("nse_scripts"):
            if not _env_enabled("HEXSTRIKE_ALLOW_RAW_COMMANDS"):
                return False, "nse_scripts requires HEXSTRIKE_ALLOW_RAW_COMMANDS=1 (Issue #320).", {}
            nse = data["nse_scripts"]
            if not isinstance(nse, str) or not _SAFE_NSE_SCRIPTS_RE.fullmatch(nse.strip()):
                return False, "Blocked invalid nse_scripts value", {}
            data["nse_scripts"] = nse.strip()

        if data.get("scan_type"):
            st = data["scan_type"]
            err = reject_shell_metacharacters(st, "scan_type")
            if err:
                return False, err, {}
            if not _PRINTABLE_ASCII_RE.fullmatch(st.strip()):
                return False, "Blocked scan_type: non-ASCII chars forbidden", {}
            try:
                for tok in shlex.split(st, posix=True):
                    matched = _is_blocked_flag(tok, tool_short)
                    if matched:
                        return False, f"Blocked dangerous flag '{_safe_token(matched)}' in scan_type", {}
            except ValueError:
                return False, "Blocked malformed scan_type quoting", {}

        if data.get("ports"):
            pts = data["ports"]
            if not isinstance(pts, str) or not _PORTS_RE.fullmatch(pts.strip()):
                return False, "Blocked invalid ports value", {}
            data["ports"] = pts.strip()

        if data.get("timing"):
            tm = data["timing"]
            if not isinstance(tm, str) or not _TIMING_RE.fullmatch(tm.strip()):
                return False, "Blocked invalid timing value", {}
            data["timing"] = tm.strip()

        if data.get("target"):
            tgt = data["target"]
            err = reject_shell_metacharacters(tgt, "target")
            if err or tgt.strip().startswith("-"):
                return False, err or "Blocked invalid target starting with '-'", {}
            data["target"] = tgt.strip()

        if data.get("url"):
            u = data["url"]
            if (
                not isinstance(u, str)
                or _CONTROL_CHAR_RE.search(u)
                or _URL_SHELL_CHAIN_RE.search(u)
                or not _SAFE_URL_RE.fullmatch(u.strip())
            ):
                return False, "Blocked invalid or unsafe url", {}
            data["url"] = u.strip()

        if data.get("data"):
            d_val = data["data"]
            if isinstance(d_val, str):
                if _CONTROL_CHAR_RE.search(d_val) or _URL_SHELL_CHAIN_RE.search(d_val):
                    return False, "Blocked unsafe data parameter", {}

        for pkey in _PATH_READ_KEYS:
            val = data.get(pkey)
            if isinstance(val, str) and val.strip():
                err = reject_shell_metacharacters(val, pkey)
                if err or ".." in val:
                    return False, err or f"Blocked path traversal in {pkey}", {}

        for skey in _SAFE_STR_FIELD_KEYS:
            val = data.get(skey)
            if isinstance(val, str) and val.strip():
                err = reject_shell_metacharacters(val, skey)
                if err:
                    return False, err, {}

    return True, "", data
