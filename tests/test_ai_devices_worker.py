"""AI worker setups (S7): the Linux agent in a dry run (scan, plan, install online/offline, the nginx mTLS front),
a whole join against the real join service (in-process, real openssl), and static checks of the Windows setup
(pwsh is not on this build host: ASCII, CRLF, here-strings, braces, no read-only automatic variables, pins)."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys

import pytest

from coretools import ROOT, request, server
from quorate.engine import Engine
from quorate.modules import _ai_join as join
from quorate.modules import ai_devices as dev

WORKER = ROOT / "src/ai-worker"
spec = importlib.util.spec_from_file_location("quorate_ai_worker", WORKER / "linux/quorate_ai_worker.py")
agent = importlib.util.module_from_spec(spec)
sys.modules["quorate_ai_worker"] = agent
spec.loader.exec_module(agent)

OS = {"fedora": 'ID=fedora\nVERSION_ID=45\nPRETTY_NAME="Fedora Linux 45 (Server Edition)"\n',
      "el": 'ID="almalinux"\nID_LIKE="rhel centos fedora"\nVERSION_ID="10.3"\nPRETTY_NAME="AlmaLinux 10.3"\n',
      "ubuntu": 'ID=ubuntu\nID_LIKE=debian\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04.3 LTS"\n'}
STRIX = ("0000:c5:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Strix Halo "
         "[Radeon 8060S Graphics] [1002:1586] (rev c1)\n0000:c6:00.1 Signal processing controller [1180]: Advanced "
         "Micro Devices, Inc. [AMD] Strix Halo Neural Processing Unit [1022:17f0] (rev 11)\n")
GB10 = "000f:01:00.0 3D controller [0302]: NVIDIA Corporation GB20B [GB10] [10de:2e12] (rev a1)\n"
RTX = "0000:01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD104 [GeForce RTX 4070] [10de:2786] (rev a1)\n"
CFG = {"server": "192.168.1.10", "join_host": "ai-join.quorate.home.arpa", "domain": "quorate.home.arpa",
       "ca_sha256": "", "dod": False, "allow_online": True, "fips_required": False, "worker_port": 8443,
       "heartbeat": 30, "ca_pem": ""}


def device(tmp_path, distro="fedora", lspci=STRIX, cpu="AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", arch="x86_64",
           files=None):
    root = tmp_path / "dev"
    for rel, text in {"etc/os-release": OS[distro], "proc/cpuinfo": f"model name\t: {cpu}\n",
                      "proc/meminfo": "MemTotal:       131072000 kB\n", **(files or {})}.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    s = agent.System(str(root), dry=True)
    s.answers += [(("lspci",), (0, lspci, "")), (("uname", "-r"), (0, "7.3.4-300.fc45.x86_64\n", "")),
                  (("uname", "-m"), (0, arch + "\n", "")), (("mokutil",), (0, "SecureBoot disabled\n", ""))]
    s.missing.update({"nvidia-ctk", "docker"})
    return s


def cmds(s):
    return [" ".join(c) for c in s.commands]


@pytest.mark.parametrize("distro,lspci,cpu,arch,profile,runtime", [
    ("fedora", STRIX, "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", "x86_64", "amd-halo", "lemonade"),
    ("el", STRIX, "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", "x86_64", "amd-halo", "llama.cpp-vulkan"),
    ("ubuntu", STRIX, "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", "x86_64", "amd-halo", "lemonade"),
    ("ubuntu", GB10, "", "aarch64", "nvidia-gb10", "vllm"),
    ("fedora", RTX, "Intel(R) Core(TM) i7-12700K", "x86_64", "nvidia", "vllm"),
    ("el", "", "Intel(R) N100", "x86_64", "cpu", "llama.cpp-cpu"),
])
def test_scan_and_plan(tmp_path, distro, lspci, cpu, arch, profile, runtime):
    s = device(tmp_path, distro, lspci, cpu, arch)
    facts = agent.scan(s)
    assert facts["profile"] == profile and facts["os"]["distro"] == distro and facts["memory_gb"] == 125.0
    p = agent.plan(facts)
    assert p["runtime"]["kind"] == runtime and p["steps"][-1] == {"id": "front", "packages": ["nginx"]}
    ids = [st["id"] for st in p["steps"]]
    if profile == "amd-halo":
        assert facts["npu"]["name"] == "XDNA 2" and ids[0] == "amd"
    if profile == "nvidia-gb10":
        assert {"nvidia", "nvidia-toolkit"} <= set(ids) and facts["arch"] == "aarch64"
    if runtime.startswith(("llama", "vllm")):
        assert p["runtime"]["image"].count(":") == 1 and not p["runtime"]["image"].endswith(":latest")


def test_install_on_el_amd_online(tmp_path):
    s = device(tmp_path, "el")
    s.missing.add("podman")
    facts = agent.scan(s)
    p = agent.plan(facts)
    agent.install(s, facts, p, dict(CFG))
    c = cmds(s)
    assert "dnf -y install epel-release" in c
    assert any(x.startswith("dnf -y install amd-gpu-firmware mesa-vulkan-drivers vulkan-loader rocm-hip") for x in c)
    assert "dnf -y install podman" in c and "dnf -y install nginx" in c
    unit = (s.root / "etc/systemd/system/quorate-ai-runtime.service").read_text()
    assert "-p 127.0.0.1:8080:8080" in unit and "--device /dev/dri" in unit and "server-vulkan-b12723" in unit
    assert "systemctl enable --now quorate-ai-runtime.service" in c


def test_install_lemonade_on_fedora_turns_broadcast_off(tmp_path):
    s = device(tmp_path, "fedora")
    facts = agent.scan(s)
    agent.install(s, facts, agent.plan(facts), dict(CFG))
    c = cmds(s)
    assert "dnf -y install lemonade-server" in c and "lemonade config set broadcast=false" in c
    assert "lemonade config set host=127.0.0.1" in c and "systemctl enable --now lemond.service" in c


def test_offline_install_checks_the_pack(tmp_path):
    from ai_driver_fixtures import make_pack
    s = device(tmp_path, "fedora")
    facts = agent.scan(s)
    pack = make_pack(tmp_path / "usb/driver-pack-fedora", "fedora", "x86_64", ["amd"])
    agent.install(s, facts, agent.plan(facts), dict(CFG, allow_online=False), str(pack))
    dnf = [x for x in cmds(s) if x.startswith("dnf")]
    assert dnf and all("--disablerepo=*" in x and f"file://{pack}/rpms" in x for x in dnf)
    (pack / "rpms/xrt-2.25.0-2.fc45.x86_64.rpm").write_bytes(b"fake RPM\n")
    with pytest.raises(agent.WorkerError, match="damaged or changed"):
        agent.install(s, facts, agent.plan(facts), dict(CFG), str(pack))
    with pytest.raises(agent.WorkerError, match="does not allow downloads"):
        agent.install(s, facts, agent.plan(facts), dict(CFG, allow_online=False))


def test_nginx_front_lets_only_the_router_in():
    me = {"server_name": "wabc.workers.quorate.home.arpa", "router_name": "router.workers.quorate.home.arpa",
          "runtime": {"port": 13305}, "config": {"worker_port": 8443, "dod": False}}
    conf = agent.nginx_conf(me)
    assert "ssl_verify_client on;" in conf and "ssl_client_certificate /etc/quorate-ai-worker/workers-ca.crt;" in conf
    assert '"~CN=router\\.workers\\.quorate\\.home\\.arpa(,|$)" 1;' in conf and "return 403" in conf
    assert "proxy_pass http://127.0.0.1:13305;" in conf and "listen 8443 ssl;" in conf
    dod = agent.nginx_conf({**me, "config": {"worker_port": 8443, "dod": True}})
    assert "CHACHA20" not in dod and "X25519" not in dod and agent.FIPS_CIPHERS in dod


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_a_whole_join_against_the_join_service(tmp_path):
    q = server(tmp_path / "q", real=("openssl",))
    assert Engine(q).apply(request(gateway={"enabled": True}, ai_devices={"enabled": True}),
                           only=["gateway", "ai-devices"]), q.lines
    state = tmp_path / "q" / dev.STATE_DIR.lstrip("/")
    code = Engine(q).action("ai-devices", "add_worker", {"name": "Halo two", "os": "linux"})["secret"]
    cfg = json.loads((state / "join.json").read_text())
    ca_pem = (tmp_path / "q/etc/pki/quorate/quorate-ca.crt").read_text()
    wcfg = {**CFG, "ca_sha256": cfg["ca_sha256"], "ca_pem": ca_pem}
    svc = join.Service(state)

    def opener(method, path, body, headers):          # the network: straight into the service, from the LAN
        token = (headers.get("Authorization") or "")[7:]
        try:
            if path == "/v1/join":
                return 200, svc.join(body, "192.168.1.50")
            wid, what = re.match(r"/v1/workers/(\w+)/(\w+)", path).groups()
            fn = {"heartbeat": lambda: svc.heartbeat(wid, token, body, "192.168.1.50"),
                  "leave": lambda: svc.leave(wid, token)}[what]
            return 200, fn()
        except join.JoinError as exc:
            return exc.status, {"error": str(exc)}

    s = device(tmp_path, "fedora")
    s.answers.append((("openssl",), lambda cmd, _in: (lambda p: (p.returncode, p.stdout, p.stderr))(
        subprocess.run(cmd, capture_output=True, text=True))))
    facts = agent.scan(s)
    me = agent.join_quorate(s, wcfg, facts, agent.plan(facts), code, "Halo two", opener=opener)
    assert me["worker_id"] and (s.root / "etc/quorate-ai-worker/worker.crt").read_text().startswith("-----BEGIN")
    assert oct((s.root / "etc/quorate-ai-worker/worker.json").stat().st_mode & 0o777) == "0o600"
    assert "ssl_verify_client on;" in (s.root / "etc/nginx/conf.d/quorate-ai-worker.conf").read_text()
    c = cmds(s)
    assert any("--add-rich-rule=rule family=ipv4 source address=192.168.1.10/32 port port=8443" in x for x in c)
    assert "systemctl enable --now quorate-ai-worker.timer" in c and "nginx -t" in c
    assert agent.heartbeat(s, opener) == 0
    health = json.loads((s.root / "var/lib/quorate-ai-worker/health.json").read_text())
    assert health["worker_id"] == me["worker_id"] and health["runtime"] == "lemonade"
    assert join.Store(state).workers()[me["worker_id"]]["state"] == "starting"
    # the Quorate removes it: the next heartbeat stops the front
    assert Engine(q).action("ai-devices", "remove_worker", {"id": me["worker_id"]})["ok"]
    assert agent.heartbeat(s, opener) == 0
    assert not (s.root / "etc/nginx/conf.d/quorate-ai-worker.conf").exists()
    assert not (s.root / "etc/quorate-ai-worker/worker.json").exists()
    # a setup whose CA does not match its fingerprint is refused before anything is sent
    with pytest.raises(agent.WorkerError, match="does not match its fingerprint"):
        agent.trust(s, {**wcfg, "ca_sha256": "0" * 64})


def test_dod_worker_must_be_in_fips_mode(tmp_path):
    s = device(tmp_path, "el")
    facts = agent.scan(s)
    with pytest.raises(agent.WorkerError, match="FIPS mode"):
        agent.join_quorate(s, dict(CFG, fips_required=True, dod=True), facts, agent.plan(facts), "QJ-x")


def test_the_rendered_linux_setup_is_one_working_file(tmp_path):
    pem = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"
    data = dev.render_setup("linux", {**CFG, "server_address": "192.168.1.10", "ca_sha256": "ab" * 32,
                                      "dod": False}, pem).decode()
    path = tmp_path / "quorate-ai-worker.sh"
    path.write_text(data)
    assert subprocess.run(["bash", "-n", str(path)], capture_output=True).returncode == 0
    head, _, py = data.partition("\n#__QUORATE_AGENT__\n")
    py = py.rsplit("QUORATE_AGENT_END", 1)[0]
    assert "QUORATE_SERVER='192.168.1.10'" in head and "QUORATE_CA_SHA256='" + "ab" * 32 + "'" in head
    compile(py, "agent", "exec")
    # what the shell extracts is exactly the agent
    out = subprocess.run(["bash", "-c", f"sed -n '/^#__QUORATE_AGENT__$/,/^QUORATE_AGENT_END$/p' {path} | sed '1d;$d'"],
                         capture_output=True, text=True).stdout
    assert out == (WORKER / "linux/quorate_ai_worker.py").read_text()
    with pytest.raises(Exception):
        dev.config_block("linux", {**CFG, "server_address": "x'; rm -rf /"}, pem)


# ------------------------------------------------------------------------------------------------- Windows
PS1 = WORKER / "windows/quorate-ai-worker.ps1"
CMD = WORKER / "windows/quorate-ai-worker.cmd"
READ_ONLY = {"home", "pid", "host", "error", "input", "args", "true", "false", "null", "pshome", "psversiontable",
             "executioncontext", "myinvocation", "pscommandpath", "psscriptroot", "_", "this"}


def ps_code(text: str) -> str:
    """The script without comments and string contents (a small tokenizer: enough for brace and variable checks)."""
    out, i, n = [], 0, len(text)
    while i < n:
        two = text[i:i + 2]
        if two in ("@'", '@"') and (i + 2 < n and text[i + 2] in "\r\n"):
            end = text.find("\n" + two[1] + "@", i)
            assert end > 0, f"here-string at {i} is not closed"
            out.append('""')
            i = end + 3
            continue
        c = text[i]
        if c == "#" and (i == 0 or text[i - 1] in " \t\r\n;{("):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "<" and text[i:i + 2] == "<#":
            i = text.index("#>", i) + 2
            continue
        if c in "'\"":
            j = i + 1
            while j < n:
                if text[j] == "`" and c == '"':
                    j += 2
                    continue
                if text[j] == c:
                    if j + 1 < n and text[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            assert j < n, f"string at {i} is not closed"
            out.append(c + c)
            i = j + 1
            continue
        if c == "`":
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


@pytest.mark.parametrize("path", [PS1, CMD], ids=lambda p: p.name)
def test_windows_files_are_ascii_with_crlf(path):
    data = path.read_bytes()
    assert all(b < 128 for b in data), "ASCII only (Windows PowerShell 5.1 reads files without a BOM as ANSI)"
    assert b"\n" not in data.replace(b"\r\n", b"") and data.endswith(b"\r\n"), "CRLF line ends only"
    assert not data.startswith(b"\xef\xbb\xbf")


def test_powershell_static_checks():
    text = PS1.read_bytes().decode("ascii").replace("\r\n", "\n")
    code = ps_code(text)
    for open_, close in ("{}", "()", "[]"):
        assert code.count(open_) == code.count(close), f"unbalanced {open_}{close}"
    first = next(line for line in text.splitlines() if line.strip() and not line.startswith("#"))
    assert first.startswith("param(") and "Set-StrictMode -Version 2.0" in text
    assert not re.search(r"\b(Invoke-Expression|iex)\b", code, re.I)
    assigned = {m.lower() for m in re.findall(r"\$(?:script:|global:)?(\w+)\s*=[^=]", code)}
    assert not assigned & READ_ONLY, assigned & READ_ONLY
    defined = set(re.findall(r"^function ([\w-]+)", text, re.M))
    used = set(re.findall(r"(?<![\w$-])((?:Get|Set|Test|Install|Invoke|Join|New|Read|Register|Stop|Write|Find|"
                          r"Initialize|Protect)-(?:Worker|Quorate|Driver|Lemonade|Pem|Sha256|Hosts|Join|Front|Heartbeat|"
                          r"Folder|Me|Serving|Hardware|Admin|Online|Step)\w*)", code))
    assert used <= defined, used - defined
    block = text[text.index("# BEGIN quorate-join"):text.index("# END quorate-join")]
    assert "$QuorateServer = ''" in block and "$QuorateCaPem = @'" in block
    # pins in step with the driver pack builder
    sh = (ROOT / "build/driver-pack.sh").read_text()
    pin = re.search(r'NGINX_WIN_SHA256=(\w+)', sh).group(1)
    assert f'$script:NginxSha256 = "{pin}"' in text and "Get-AuthenticodeSignature" in text
    assert "lemonade-server-minimal.msi" in text and re.search(r"v11\.9\.0", text)
    # secrets: the join code is read as a SecureString and never printed
    assert "-AsSecureString" in text and not re.search(r"Write-Host[^\n]*\$code", text, re.I)
    assert "BEGIN EC PRIVATE" not in text and "BEGIN RSA PRIVATE" not in text


def test_the_rendered_windows_setup_keeps_crlf_and_ascii():
    pem = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"
    data = dev.render_setup("windows", {**CFG, "server_address": "192.168.1.10", "ca_sha256": "cd" * 32}, pem)
    assert all(b < 128 for b in data) and b"\n" not in data.replace(b"\r\n", b"")
    text = data.decode().replace("\r\n", "\n")
    assert "$QuorateServer = '192.168.1.10'" in text and "$QuorateCaPem = @'\n-----BEGIN CERTIFICATE-----" in text
    assert "-----END CERTIFICATE-----\n'@\n# END quorate-join" in text
    ps_code(text)                                         # here-strings and strings still close


def test_the_cmd_launcher_elevates_and_runs_the_script():
    text = CMD.read_text()
    assert "-Verb RunAs" in text and '-File "%~dp0quorate-ai-worker.ps1" %*' in text and "net session" in text


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh is not installed on this build host")
def test_powershell_parses():
    script = ("$e = $null; [System.Management.Automation.Language.Parser]::ParseFile('%s', [ref]$null, [ref]$e) | "
              "Out-Null; if ($e.Count) { $e | ForEach-Object { $_.ToString() }; exit 1 }" % PS1)
    r = subprocess.run(["pwsh", "-NoProfile", "-Command", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
