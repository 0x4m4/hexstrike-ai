import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
import hexstrike_security_guards as g


def _import_hexstrike_mcp(monkeypatch):
    class _FakeFastMCP:
        def __init__(self, _name: str):
            self.tools = {}

        def tool(self):
            def _dec(fn):
                self.tools[fn.__name__] = fn
                return fn
            return _dec

    mcp_mod = types.ModuleType("mcp")
    server_mod = types.ModuleType("mcp.server")
    fastmcp_mod = types.ModuleType("mcp.server.fastmcp")
    fastmcp_mod.FastMCP = _FakeFastMCP
    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", server_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fastmcp_mod)

    if "hexstrike_mcp" in sys.modules:
        del sys.modules["hexstrike_mcp"]
    import hexstrike_mcp
    return hexstrike_mcp


def _make_client(mod):
    client = object.__new__(mod.HexStrikeClient)
    client.server_url = "http://127.0.0.1:8888"
    client.timeout = 5
    client.session = MagicMock()
    resp = MagicMock()
    resp.json.return_value = {"success": True, "execution_time": 0.05}
    client.session.get.return_value = resp
    client.session.post.return_value = resp
    return client


@pytest.mark.parametrize(
    "payload",
    [
        "nmap 127.0.0.1; rm -rf /",
        "nmap 127.0.0.1 && cat ~/.ssh/id_rsa",
        "nmap $(whoami)",
        "nmap `id`",
        "nmap 127.0.0.1 | sh",
        "nmap 127.0.0.1\nid",
        "nmap ${IFS}127.0.0.1",
        "nmap 127.0.0.1\u2002--script=evil",
        "nmap 127.0.0.1\u202fwhoami",
        "nmap 127.0.0.1\u205fwhoami",
        "nmap 127.0.0.1\u1680whoami",
        "nmap 127.0.0.1\x9bwhoami",
        "nmap (whoami)",
        "/tmp/nmap 127.0.0.1",
        "nmap --script=evil 127.0.0.1",
        "nmap --script-updatedb",
        "nmap -script=/tmp/evil.nse 127.0.0.1",
        "nmap -sC 127.0.0.1",
        "nmap -sVC 127.0.0.1",
        "nmap -A 127.0.0.1",
        "nmap -vA 127.0.0.1",
        "ffuf -o/tmp/pwn -u http://127.0.0.1/FUZZ",
        "nmap 127.0.0.1\n",
        "nmap 127.0.0.1\u2002",
        "nmap -oN /etc/cron.d/pwn 127.0.0.1",
        "nmap -iL /etc/shadow 127.0.0.1",
        "sqlmap --os-shell -u http://127.0.0.1",
        "sqlmap --ev -u http://127.0.0.1",
        "sqlmap --preprocess=/tmp/p.py -u http://127.0.0.1",
        "sqlmap --postprocess=/tmp/p.py -u http://127.0.0.1",
        "sqlmap --tamper=/tmp/evil.py -u http://127.0.0.1",
        "sqlmap -m /tmp/urls.txt",
        "sqlmap -c /tmp/evil.ini -u http://127.0.0.1",
        "sqlmap -r /etc/passwd",
        "whatweb --log-xml=/tmp/x.xml http://127.0.0.1",
        "whatweb -p /tmp/evil.rb http://127.0.0.1",
        "testssl.sh --jsonfile /tmp/out.json https://127.0.0.1",
        "testssl.sh --openssl /tmp/evil.bin https://127.0.0.1",
        "nuclei -l /etc/hosts",
        "nuclei -je /tmp/out.json",
        "nikto -Save /tmp/out -h http://127.0.0.1",
        "dig -k /etc/tsig.key example.com",
        "dig -f /etc/passwd",
        "cat /etc/passwd",
        "curl http://evil.example",
    ],
)
def test_execute_command_blocks_all_round3_bypasses(monkeypatch, payload):
    monkeypatch.setenv("HEXSTRIKE_ALLOW_RAW_COMMANDS", "1")
    monkeypatch.delenv("HEXSTRIKE_COMMAND_ALLOWLIST", raising=False)
    assert not g.validate_execute_command(payload)[0], payload


def test_execute_command_allows_safe_flags_and_exe_allowlist(monkeypatch):
    monkeypatch.setenv("HEXSTRIKE_ALLOW_RAW_COMMANDS", "1")
    monkeypatch.delenv("HEXSTRIKE_COMMAND_ALLOWLIST", raising=False)
    assert g.validate_execute_command("nmap -sV -p 80,443 127.0.0.1")[0]
    assert g.validate_execute_command("ffuf -t 40 -u http://127.0.0.1/FUZZ")[0]
    assert g.validate_execute_command("gobuster -t 50 -u http://127.0.0.1")[0]
    assert g.validate_execute_command("httpx -threads 20")[0]
    assert g.validate_execute_command("nuclei -rate-limit 50")[0]
    assert g.validate_execute_command("dig example.com")[0]

    monkeypatch.setenv("HEXSTRIKE_COMMAND_ALLOWLIST", "nmap.exe")
    assert g.validate_execute_command("nmap -Pn 127.0.0.1")[0]
    assert not g.validate_execute_command("dig example.com")[0]
    monkeypatch.setenv("HEXSTRIKE_COMMAND_ALLOWLIST", ",,,")
    assert not g.validate_execute_command("nmap 127.0.0.1")[0]


def test_endpoint_canonicalization_and_process_pid_validation(monkeypatch):
    monkeypatch.setenv("HEXSTRIKE_ALLOW_RAW_COMMANDS", "1")
    monkeypatch.setenv("HEXSTRIKE_ALLOW_FILE_WRITE", "1")
    for bad_ep in ("api/command/", "api//command", "api/tools/../command", "api/./command", "./api/files/delete", "/api/command", "api/files/create/", "api/command?x=1", "api\\command", "api/command%2f"):
        assert not g.validate_api_request(bad_ep, {"command": "nmap 127.0.0.1"})[0], bad_ep
    assert not g.validate_api_request("api/processes/terminate/0", {})[0]
    assert not g.validate_api_request("api/processes/terminate/../command", {})[0]
    assert g.validate_api_request("api/processes/status/42", {})[0]


def test_path_write_delete_and_archive_edge_cases(monkeypatch):
    monkeypatch.setenv("HEXSTRIKE_ALLOW_FILE_WRITE", "1")
    monkeypatch.setenv("HEXSTRIKE_ALLOW_FILE_DELETE", "1")
    monkeypatch.setenv("HEXSTRIKE_ALLOW_PYTHON_EXEC", "1")

    for bad in (".. /secret.txt", ". /.", "CON", "CON .txt", "NUL.txt", "conin$", "-rf", ".ssh/authorized_keys", ".git/hooks/pre-commit", ".netrc", ".docker/config.json", ".github/workflows/ci.yml"):
        assert not g.validate_file_write(bad)[0], bad
        assert not g.validate_file_delete(bad, True)[0], bad

    assert not g.validate_file_write("a.txt", "ok", flag_val=None)[0]
    assert not g.validate_api_request("api/files/create", {"filename": "a.txt", "content": "ok", "binary": None})[0]
    assert not g.validate_api_request("api/files/delete", {"filename": "tmp.txt"})[0]
    assert g.validate_api_request("api/files/delete", {"filename": "tmp.txt", "confirm": True})[0]
    assert "confirm" not in g.validate_api_request("api/files/delete", {"filename": "tmp.txt", "confirm": True})[2]
    assert not g.validate_python_package_install("pkg.tar.bz2")[0]
    assert not g.validate_python_package_install("pkg.egg")[0]


def test_netexec_whitespace_target_and_positional_guards():
    assert g.validate_netexec_args("10.0.0.0/24", "smb", "admin", "pass123", "", "spider_plus", "--shares --local-auth --port 445")[0]
    assert not g.validate_netexec_args("10.0.0.1", "smb", username="admin -x id")[0]
    assert not g.validate_netexec_args("10.0.0.1", "smb", password="pass -x")[0]
    assert not g.validate_netexec_args("10.0.0.1", "smb", additional_args="unexpected_pos")[0]
    assert not g.validate_netexec_args("a/b/c", "smb")[0]


def test_log_redaction_round3_edge_cases():
    s = g.sanitize_log_text(
        "Authorization: Basic dXNlcjpwYXNz Authorization: Token tok12345 -H 'X-Auth: secretHdr' --hashes aa:bb http://user:p@ss@10.0.0.5/api {'password': 'secret'} foo-p bar"
    )
    assert "dXNlcjpwYXNz" not in s
    assert "tok12345" not in s
    assert "secretHdr" not in s
    assert "aa:bb" not in s
    assert "p@ss" not in s
    assert "secret" not in s
    assert "foo-p bar" in s

    ck = g.sanitize_log_text("Cookie: a=1; b=2")
    assert "a=1" not in ck and "b=2" not in ck

    red = g.redact_mapping({
        "X-API-Key": "k1",
        "private_key": "pk1",
        "tags": {"secret=abc"},
        "raw": b"secretbytes",
        "raw_ba": bytearray(b"secretba"),
        "args": ("--hashes", "aa:bb"),
    })
    assert red["X-API-Key"] == "[REDACTED]"
    assert red["private_key"] == "[REDACTED]"
    assert "abc" not in str(red["tags"])
    assert "secretbytes" not in str(red["raw"])
    assert "secretba" not in str(red["raw_ba"])
    assert "aa:bb" not in str(red["args"])


def test_centralized_choke_point_round3_tools_and_payloads(monkeypatch):
    for var in ("HEXSTRIKE_ALLOW_RAW_COMMANDS", "HEXSTRIKE_ALLOW_PYTHON_EXEC", "HEXSTRIKE_ALLOW_FILE_DELETE", "HEXSTRIKE_ALLOW_FILE_WRITE"):
        monkeypatch.delenv(var, raising=False)

    mod = _import_hexstrike_mcp(monkeypatch)
    client = _make_client(mod)
    mcp = mod.setup_mcp_server(client)

    assert mcp.tools["generate_payload"]()["blocked"] is True
    assert mcp.tools["list_files"](".ssh")["blocked"] is True
    assert mcp.tools["nmap_scan"]("127.0.0.1", scan_type="--script=evil")["blocked"] is True
    assert mcp.tools["sqlmap_scan"]("http://127.0.0.1;id")["blocked"] is True
    assert mcp.tools["sqlmap_scan"]("http://127.0.0.1", data="x=1 && whoami")["blocked"] is True
    assert mcp.tools["autorecon_scan"]("127.0.0.1", nmap="evil")["blocked"] is True
    assert mcp.tools["scout_suite_assessment"](report_dir="out")["blocked"] is True
    assert mcp.tools["paramspider_mining"]("example.com", output="out.txt")["blocked"] is True
    assert mcp.tools["anew_data_processing"](input_data="x", additional_args="out.txt")["blocked"] is True
    assert mcp.tools["steghide_analysis"](cover_file="img.jpg", action="embed")["blocked"] is True
    assert mcp.tools["steghide_analysis"](cover_file="img.jpg", action=" embed")["blocked"] is True
    assert mcp.tools["pwninit_setup"](binary="a.out")["blocked"] is True
    assert mcp.tools["pacu_exploitation"](modules="iam__enum")["blocked"] is True
    assert mcp.tools["responder_credential_harvest"](interface="eth0")["blocked"] is True
    assert mcp.tools["pwntools_exploit"](target_binary="a.out")["blocked"] is True
    assert mcp.tools["angr_symbolic_execution"](binary="a.out")["blocked"] is True
    assert mcp.tools["terminate_process"](0)["blocked"] is True
    assert mcp.tools["terminate_process"]("../command")["blocked"] is True
    assert client.session.post.call_count == 0
    assert client.session.get.call_count == 0

    # Safe calls pass cleanly
    assert mcp.tools["nmap_scan"]("127.0.0.1", scan_type="-sV", ports="80,443")["success"] is True
    assert mcp.tools["nmap_advanced_scan"]("127.0.0.1")["success"] is True
    assert mcp.tools["list_files"](".")["success"] is True
    assert mcp.tools["terminate_process"](42)["success"] is True

    # Opt-in boundaries still enforce script_file & oversize checks
    monkeypatch.setenv("HEXSTRIKE_ALLOW_FILE_WRITE", "1")
    monkeypatch.setenv("HEXSTRIKE_ALLOW_RAW_COMMANDS", "1")
    assert mcp.tools["generate_payload"](size=20 * 1024 * 1024)["blocked"] is True
    assert mcp.tools["gdb_analyze"](binary="a.out", script_file="s.gdb")["blocked"] is True
    assert mcp.tools["generate_payload"](size=128)["success"] is True
