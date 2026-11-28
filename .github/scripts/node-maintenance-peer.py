#!/usr/bin/env python3
"""Single-use exact controller/selected-worker maintenance reads; operator-only setup."""

import argparse
import base64
from contextlib import contextmanager
import datetime
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shlex
import socket
import stat
import struct
import subprocess
import time


PUBLIC = Path("/etc/node-maintenance-peer")
PRIVATE = Path("/var/lib/node-maintenance-peer")
HOME = Path("/home/rishik")
NODES = {"rishik-controller": "192.168.1.10", "rishik-worker2": "192.168.1.12"}
SOURCES = ("node-maintenance-peer.py", "node-maintenance-host.py")
PROTOCOL = "node-maintenance-peer-v1"
PROFILE = "worker2"
PROFILE_SELECTED = None
READ_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
SSHD_CONFIG = Path("/etc/ssh/sshd_config")
SSHD_PARTS = Path("/etc/ssh/sshd_config.d")
SSHD_DEFAULTS = Path("/etc/default/ssh")
SSHD_PROC = Path("/proc")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def select_profile(name):
    global PROFILE, PROFILE_SELECTED, NODES, PUBLIC, PRIVATE, PROTOCOL
    require(name in ("worker2", "worker1") and PROFILE_SELECTED in (None, name), "Foreign/switching peer profile")
    PROFILE = PROFILE_SELECTED = name
    if name == "worker1":
        NODES = {"rishik-controller": "192.168.1.10", "rishik-worker1": "192.168.1.11"}
        PUBLIC, PRIVATE = Path("/etc/node-maintenance-peer-worker1"), Path("/var/lib/node-maintenance-peer-worker1")
        PROTOCOL = "node-maintenance-peer-worker1-v2"


def profile_fields():
    return {"cold_profile": "worker1", "protocol": PROTOCOL} if PROFILE == "worker1" else {}


def pair_peer(value):
    require(value.get("node") in NODES and value.get("peer") in NODES
            and {value["node"], value["peer"]} == set(NODES),
            "Exact controller-plus-selected-worker pair required; never worker-to-worker")
    require(all(value.get(k) == v for k, v in profile_fields().items()), "Foreign peer profile/protocol")
    if PROFILE == "worker2":
        require("cold_profile" not in value and "protocol" not in value, "Foreign future peer scope")
    return value["peer"]


def cold_path(value):
    return Path(value.replace("node-maintenance-cold", "node-maintenance-worker1-cold")) if PROFILE == "worker1" else Path(value)


def cold_name(value):
    return value.replace("node-maintenance-cold", "node-maintenance-worker1-cold") if PROFILE == "worker1" else value


def host_name(value):
    return value.replace("node-maintenance-", "node-maintenance-worker1-", 1) if PROFILE == "worker1" else value


def incoming_directory(setup_id):
    return HOME / (".local/state/node-maintenance-peer-worker1" if PROFILE == "worker1"
                   else ".local/state/node-maintenance-peer") / setup_id


def sha(value):
    return hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def identifier(value):
    require(isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value), "Invalid maintenance identifier")
    return value


def execute(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=60,
                            env=READ_ENV)
    require(result.returncode == 0, "Maintenance read/setup failed; retain original scope and inspect locally")
    return result.stdout.strip()


def account():
    import pwd
    user = pwd.getpwnam("rishik")
    require(user.pw_uid >= 1000 and user.pw_dir == str(HOME)
            and user.pw_shell in ("/bin/bash", "/bin/sh"), "Unexpected existing rishik account")
    return user


def host_identity(node):
    require(node in NODES and socket.gethostname() == node and platform.system() == "Linux"
            and platform.machine() == "x86_64", "Exact approved maintenance node/platform required")
    release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    require(release.get("ID", "").strip('"') == "ubuntu"
            and release.get("VERSION_ID", "").strip('"') == "26.04", "Exact Ubuntu LTS required")
    addresses = json.loads(execute(["/usr/sbin/ip", "-j", "-4", "addr", "show"]))
    require(any(a.get("local") == NODES[node] for interface in addresses for a in interface["addr_info"]),
            "Approved local node IP absent")
    account()


def checked(path, mode, directory=False):
    metadata = path.lstat()
    require(metadata.st_uid == 0 and stat.S_IMODE(metadata.st_mode) == mode
            and (stat.S_ISDIR(metadata.st_mode) if directory else stat.S_ISREG(metadata.st_mode)),
            "Root-owned maintenance source/config/identity permissions drift")
    return path


def public_json(path):
    return json.loads(checked(path, 0o444).read_bytes())


def write_new(path, value, mode=0o444):
    with path.open("xb") as output:
        os.fchmod(output.fileno(), mode)
        output.write(value)
        output.flush()
        os.fsync(output.fileno())


@contextmanager
def setup_lock():
    import fcntl
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    checked(PRIVATE, 0o700, directory=True)
    fd = os.open(PRIVATE / "setup.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        metadata = os.fstat(lock.fileno())
        require(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == 0 and stat.S_IMODE(metadata.st_mode) == 0o600,
                "Root setup lock ownership/type drift")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def public_key(value):
    require(isinstance(value, str) and re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+={0,2}", value),
            "Exactly one Ed25519 public key, without options/comments, required")
    blob = base64.b64decode(value.split()[1], validate=True)
    require(len(blob) == 51 and struct.unpack(">I", blob[:4])[0] == 11
            and blob[4:15] == b"ssh-ed25519" and struct.unpack(">I", blob[15:19])[0] == 32,
            "Invalid Ed25519 public-key wire shape")
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def known_host(config):
    require(public_key(config["peer_host_key"]) == config["peer_host_fingerprint"],
            "Host key does not match authoritative fingerprint verified through trusted Windows SSH")
    return (NODES[config["peer"]] + " " + config["peer_host_key"] + "\n").encode()


def scope_current(value):
    now = time.time()
    return value["started_epoch"] <= now and (value["expires_epoch"] is None or now < value["expires_epoch"])


def config():
    checked(PUBLIC, 0o755, directory=True)
    setup_id = identifier(public_json(PUBLIC / "current.json")["setup_id"])
    directory = checked(PUBLIC / setup_id, 0o755, directory=True)
    value = public_json(directory / "config.json")
    require(value["setup_id"] == setup_id and value["node"] in NODES
            and value["peer"] == pair_peer(value)
            and (value["expires_epoch"] is None or value["expires_epoch"] == value["started_epoch"] + 86400)
            and scope_current(value), "Maintenance scope expired/clock/role drift")
    host_identity(value["node"])
    for name in SOURCES:
        require(sha(checked(directory / name, 0o444).read_bytes()) == value["source_sha256"][name],
                "Installed root-owned maintenance source drift")
    if (directory / "run.json").exists():
        grant = public_json(directory / "run.json")
        require(all(grant["source_bindings"][".github/scripts/" + name] == value["source_sha256"][name]
                    for name in SOURCES), "Immutable run/installed read-source binding drift")
    require(sha(Path(__file__).read_bytes()) == value["source_sha256"][SOURCES[0]], "Executing peer source drift")
    known_host(value)
    return value, directory


def helper(value, directory):
    path = checked(directory / SOURCES[1], 0o444)
    require(sha(path.read_bytes()) == value["source_sha256"][SOURCES[1]], "Host read helper source drift")
    spec = importlib.util.spec_from_file_location("bound_peer_host", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if PROFILE == "worker1":
        module.select_profile("worker1")
    return module


def local_proof(require_probe=True):
    value, directory = config()
    authorization = activation_verified(value, directory)
    proof = {k: value[k] for k in ("setup_id", "node", "peer", "started_epoch", "expires_epoch",
                                  "source_sha256", "peer_host_fingerprint", "public_key_fingerprint",
                                  "original_boot_id", "original_kernel")}
    proof.update(profile_fields())
    proof["incoming_key_fingerprint"] = authorization["incoming_key_fingerprint"]
    proof["ssh_policy_sha256"] = sha(canonical(authorization["policy"]))
    if require_probe:
        probe = public_json(directory / "probe.json")
        require(probe["config_sha256"] == sha(canonical(value))
                and value["started_epoch"] <= probe["verified_epoch"] <= time.time() and scope_current(value),
                "Actual restricted read protocol probe missing/stale")
        proof["probe"] = probe
    return proof


def plan_scope(plan):
    require(set(plan.get("peer_scope", {})) == set(NODES), "Exact selected controller/worker plan peer pair required")
    require(plan.get("action") == PROFILE + "-os-cold" and plan.get("release") is None
            and len(plan.get("nodes", [])) == 1
            and plan["nodes"][0]["name"] == "rishik-" + PROFILE and plan["nodes"][0]["role"] == "agent",
            "Foreign peer run action/worker scope")
    if PROFILE == "worker1":
        require(plan.get("cold_profile") == PROFILE and plan.get("schema") == "node-maintenance-cold-v2"
                and plan.get("worker_only") == "rishik-worker1" and plan.get("worker2_only") is False,
                "Exact future worker1 peer plan schema required")
    else:
        require(plan.get("worker2_only") is True and "cold_profile" not in plan
                and "worker_only" not in plan and "schema" not in plan, "Foreign legacy peer plan")
    proof = local_proof()
    expected = plan["peer_scope"][proof["node"]]
    require(proof == expected, "Approved peer identity/trust/source/expiry/probe drift")
    value, directory = config()
    validate_policy(value, public_json(directory / "authorization.json"), installed=True)
    for name, digest in proof["source_sha256"].items():
        require(plan["source_bindings"][".github/scripts/" + name] == digest, "Approved peer source drift")
    for node, peer in plan["peer_scope"].items():
        require(node in NODES and peer["node"] == node and peer["peer"] == pair_peer(peer)
                and peer["setup_id"] == proof["setup_id"] and peer["source_sha256"] == proof["source_sha256"]
                and peer["started_epoch"] == proof["started_epoch"] and peer["expires_epoch"] == proof["expires_epoch"]
                and peer["original_boot_id"] == plan["bindings"][node]["boot_id"]
                and peer["original_kernel"] == plan["bindings"][node]["kernel"],
                "Approved original node/source/setup binding drift")
    return proof


def register_run(plan, run_id, step_id, started, deadline):
    require(os.geteuid() == 0, "Run authorization requires visible operator root setup")
    identifier(run_id)
    identifier(step_id)
    budget = canonical(plan["outage_budget"])
    operation_based = budget == canonical({"maximum_seconds": None, "recovery_reserve_seconds": 0})
    require(operation_based or budget == canonical({"maximum_seconds": 43200, "recovery_reserve_seconds": 7200}),
            "Invalid approved maintenance timing policy")
    require(run_id != step_id and
            ((operation_based and deadline is None) or (not operation_based and deadline == started + 43200)),
            "Exact cold run/step/deadline required")
    proof = plan_scope(plan)
    require(time.time() >= started and
            ((operation_based and proof["expires_epoch"] is None)
             or (not operation_based and proof["expires_epoch"] is not None and deadline < proof["expires_epoch"])),
            "Peer setup expires before immutable outage deadline; block BEFORE pause")
    _, directory = config()
    grant = {"run_id": run_id, "host_step_id": step_id, "plan_sha256": sha(canonical(plan)),
             "source_bindings": plan["source_bindings"], "started_epoch": started, "deadline_epoch": deadline,
             **({"cold_profile": PROFILE, "schema": "node-maintenance-cold-v2"} if PROFILE == "worker1" else {})}
    write_new(directory / "run.json", canonical(grant))


def parse_request(text, value):
    pair_peer(value)
    require(isinstance(text, str) and len(text) <= 180, "Invalid maintenance request")
    match = re.fullmatch(PROTOCOL + r" ([a-f0-9]{32}) (proof|audit|controller-status|worker-status|worker-idle)"
                         r"(?: ([a-f0-9]{32}) ([a-f0-9]{32}))?", text)
    require(match is not None and match[1] == value["setup_id"], "Unknown/shell/foreign maintenance request")
    operation, run_id, step_id = match[2], match[3], match[4]
    require((operation in ("proof", "audit")) == (run_id is None), "Unexpected maintenance request arguments")
    require(operation in ("proof", "audit") or
            (value["node"] == "rishik-controller") == (operation == "controller-status"), "Foreign peer role")
    return operation, run_id, step_id


def bound_grant(directory, run_id, step_id, expiry):
    grant = public_json(directory / "run.json")
    if PROFILE == "worker1":
        require(grant.get("cold_profile") == PROFILE and grant.get("schema") == "node-maintenance-cold-v2",
                "Foreign worker1 root run grant")
    require(grant["run_id"] == run_id and grant["host_step_id"] == step_id
            and grant["started_epoch"] <= time.time()
            and (grant["deadline_epoch"] is None if expiry is None
                 else grant["deadline_epoch"] == grant["started_epoch"] + 43200),
            "Foreign/replayed run/step/deadline")
    return grant


def idle(h, run_id, step_id):
    units = [host_name(f"node-maintenance-{step_id}-os.service"), host_name(f"node-maintenance-reboot-{step_id}.timer"),
             host_name(f"node-maintenance-reboot-{step_id}.service"), "reboot.target", "shutdown.target",
             cold_name(f"node-maintenance-cold-worker-{run_id}.service")]
    states = [h.worker_unit_status(unit) for unit in units]
    require(all(s["LoadState"] in ("loaded", "not-found") and s["ActiveState"] in ("inactive", "failed")
                and s["Job"] == "0" for s in states[:3] + states[5:]), "Bound host work still active/unknown")
    require(all(s["LoadState"] == "loaded" and s["ActiveState"] == "inactive" and s["Job"] == "0"
                for s in states[3:5]), "Bound native reboot/shutdown pending")
    for index in (0, 2, 5):
        native = states[index]
        if native["LoadState"] == "loaded":
            require(native["MainPID"] == "0" and native["ControlPID"] == "0", "Bound service children active")
            h.worker_cgroup_empty(units[index], native)
        else:
            require(native.get("MainPID", "0") == "0" and native.get("ControlPID", "0") == "0",
                    "Absent unit with unexpected processes")
            h.worker_cgroup_empty(units[index], {"ControlGroup": ""})
    return {"states": [{k: s[k] for k in ("LoadState", "ActiveState", "Job")} for s in states],
            "cgroups_empty": True}


def dispatch(text):
    value, directory = config()
    operation, run_id, step_id = parse_request(text, value)
    if operation == "proof":
        return local_proof(require_probe=False)
    activation_verified(value, directory)
    h = helper(value, directory)
    if operation == "audit":
        return h.audit()
    grant = bound_grant(directory, run_id, step_id, value["expires_epoch"])
    if operation == "worker-idle":
        return idle(h, run_id, step_id)
    if operation == "worker-status":
        proof = h.worker_status(run_id)
        contract = proof["record"]["contract"]
        require(all(contract[k] == grant[k] for k in grant)
                and proof["record"]["contract_sha256"] == sha(canonical(contract)), "Worker public receipt binding drift")
        return proof
    status = h.cold_public(cold_path("/var/lib/node-maintenance-cold-status") / (run_id + ".json"))
    require(all(status[k] == grant[k] for k in grant if k != "source_bindings")
            and status["worker_contract"]["source_bindings"] == grant["source_bindings"],
            "Controller public status binding drift")
    unit = cold_name("node-maintenance-cold-") + run_id
    executor = h.worker_unit_status(unit + ".service")
    timer = h.worker_unit_status(unit + "-guard.timer")
    status.update(controller_name=socket.gethostname(), controller_boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                  controller_kernel=platform.release(),
                  executor_active=executor["LoadState"] == "loaded" and executor["ActiveState"] in ("active", "activating")
                  and int(executor["MainPID"]) > 0,
                  guard_active=timer["LoadState"] == "loaded" and timer["ActiveState"] == "active",
                  guard_enabled=execute(["/usr/bin/systemctl", "is-enabled", unit + "-guard.timer"]) == "enabled")
    return status


def request(operation, run_id=None, step_id=None):
    require(os.geteuid() == 0, "Outgoing maintenance identity is host-local root only")
    value, directory = config()
    if operation not in ("proof", "audit"):
        grant = public_json(directory / "run.json")
        run_id = run_id or grant["run_id"]
        step_id = step_id or grant["host_step_id"]
        bound_grant(directory, run_id, step_id, value["expires_epoch"])
    text = PROTOCOL + " " + value["setup_id"] + " " + operation
    if run_id is not None:
        text += " " + identifier(run_id) + " " + identifier(step_id)
    parse_request(text, {**value, "node": value["peer"], "peer": value["node"]})
    private = checked(PRIVATE / value["setup_id"], 0o700, directory=True)
    checked(private / "identity", 0o600)
    require(checked(private / "known_hosts", 0o600).read_bytes() == known_host(value),
            "Scoped authoritative known_hosts drift")
    args = ["/usr/bin/ssh", "-F", "/dev/null", "-T", "-i", str(private / "identity"),
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "ForwardAgent=no",
            "-o", "ClearAllForwardings=yes", "-o", "RequestTTY=no", "-o", "BatchMode=yes",
            "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
            "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlgorithms=ssh-ed25519",
            "-o", "UpdateHostKeys=no", "-o", "VerifyHostKeyDNS=no", "-o", "PreferredAuthentications=publickey",
            "-o", "UserKnownHostsFile=" + str(private / "known_hosts"), "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ProxyCommand=none",
            "-o", "ProxyJump=none", "-o", "ConnectTimeout=10", "rishik@" + NODES[value["peer"]], text]
    result = json.loads(execute(args))
    require(scope_current(value), "Peer scope expired during response")
    return result


def authorized_entry(value, key):
    identifier(value["setup_id"])
    pair_peer(value)
    public_key(key)
    expiry = (datetime.datetime.fromtimestamp(value["expires_epoch"], datetime.timezone.utc).strftime("%Y%m%d%H%M%SZ")
              if value["expires_epoch"] is not None else None)
    command = f"/usr/bin/python3 -I -B {PUBLIC.as_posix()}/{value['setup_id']}/{SOURCES[0]} serve"
    if PROFILE == "worker1":
        command += " --profile worker1"
    expiry_option = f',expiry-time="{expiry}"' if expiry is not None else ""
    return (f'from="{NODES[value["peer"]]}",restrict,command="{command}"{expiry_option} '
            f'{key} node-maintenance-peer:{value["setup_id"]}:{value["peer"]}')


def ssh_files(value):
    return (PUBLIC / value["setup_id"] / "incoming_authorized_keys",
            SSHD_PARTS / (("90-node-maintenance-peer-worker1-" if PROFILE == "worker1" else "90-node-maintenance-peer-")
                          + value["setup_id"] + ".conf"))


def ssh_manifest(value, owned_text=None):
    checked(SSHD_PARTS, 0o755, directory=True)
    _, owned = ssh_files(value)
    paths = [SSHD_CONFIG, *sorted(SSHD_PARTS.glob("*.conf"))]
    result, includes = {}, 0
    for path in paths:
        metadata = path.lstat()
        require(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == 0
                and stat.S_IMODE(metadata.st_mode) in (0o600, 0o644), "SSHD config ownership/type drift")
        data = path.read_bytes()
        if path == owned:
            require(owned_text is not None and data == owned_text, "Foreign owned SSH drop-in; no overwrite")
        else:
            require("node-maintenance-peer-" not in path.name, "Foreign maintenance SSH scope")
            for line in data.decode().splitlines():
                keyword = re.match(r"^[ \t]*([^ \t=]*)", line)[1]
                require(keyword.startswith("#") or not any(quote in keyword for quote in "'\""),
                        "Quoted SSH directive keywords unsupported; no activation/reload")
                # Only unquoted keywords use OpenSSH's optional '=' delimiter.
                line = re.sub(r"^([ \t]*[^ \t=]+)[ \t]*=[ \t]*", r"\1 ", line, count=1)
                words = shlex.split(line, comments=True)
                if not words:
                    continue
                require(words[0].lower() != "match", "Preexisting Match policy conflicts; no activation")
                if words[0].lower() == "include":
                    require(path == SSHD_CONFIG and words[1:] == [str(SSHD_PARTS / "*.conf")],
                            "Unsupported SSH Include layout; no policy waiver")
                    includes += 1
        result[str(path)] = {"sha256": sha(data), "mode": stat.S_IMODE(metadata.st_mode)}
    require(includes == 1, "Exactly one native global SSH drop-in Include required")
    return result


def ssh_contexts(value):
    peer = NODES[value["peer"]]
    node = NODES[value["node"]]
    return {f"{user}@{address}:{local}:{port}":
            f"user={user},addr={address},host={address},laddr={local},lport={port}"
            for user, address, local, port in (
                ("rishik", peer, node, 22), ("rishik", value["operator_ip"], node, 22),
                ("rishik", "192.0.2.1", node, 22), ("root", peer, node, 22),
                ("nobody", peer, node, 22), ("rishik", peer, "192.0.2.254", 22),
                ("rishik", peer, node, 2222))}


def ssh_effective(context):
    output = execute(["/usr/sbin/sshd", "-T", "-f", str(SSHD_CONFIG), "-C", context])
    result = {}
    for line in output.splitlines():
        name, value = line.split(" ", 1)
        result.setdefault(name, []).append(value)
    require(len(result.get("authorizedkeysfile", [])) == 1, "Unknown native AuthorizedKeysFile shape")
    return result


def key_paths(effective):
    value = effective["authorizedkeysfile"][0]
    paths = value.split()
    require(paths and paths != ["none"]
            and all(re.fullmatch(r"[A-Za-z0-9_./%+-]+", p) for p in paths),
            "Unsupported/disabled original AuthorizedKeysFile; never replace original policy")
    return paths


def policy_shape(effective):
    return {"authorized_keys": effective["authorizedkeysfile"][0].split(),
            "other_sha256": sha(canonical({k: v for k, v in effective.items() if k != "authorizedkeysfile"}))}


def ssh_service():
    output = execute(["/usr/bin/systemctl", "show", "ssh.service", "-p", "LoadState", "-p", "ActiveState",
                      "-p", "MainPID", "-p", "ExecStart", "-p", "ExecReload", "-p", "DropInPaths"])
    value = dict(line.split("=", 1) for line in output.splitlines())
    start = re.findall(r"argv\[\]=(.*?) ;", value["ExecStart"])
    reload = re.findall(r"argv\[\]=(.*?) ;", value["ExecReload"])
    require(value["LoadState"] == "loaded" and value["ActiveState"] == "active"
            and value["MainPID"].isdigit() and int(value["MainPID"]) > 1 and not value["DropInPaths"]
            and start == ["/usr/sbin/sshd -D $SSHD_OPTS"]
            and re.findall(r"\bpath=(.*?) ;", value["ExecStart"]) == ["/usr/sbin/sshd"]
            and re.findall(r"\bpath=(.*?) ;", value["ExecReload"]) == [args.split()[0] for args in reload]
            and re.findall(r"ignore_errors=(yes|no)", value["ExecReload"]) == ["no"] * len(reload)
            and reload in (["/bin/kill -HUP $MAINPID"], ["/usr/bin/kill -HUP $MAINPID"],
                           ["/usr/sbin/sshd -t", "/bin/kill -HUP $MAINPID"],
                           ["/usr/sbin/sshd -t", "/usr/bin/kill -HUP $MAINPID"]),
            "Nonstandard SSH daemon/start/reload policy; no reload or restart")
    if SSHD_DEFAULTS.exists():
        for line in SSHD_DEFAULTS.read_text().splitlines():
            if line.strip().startswith("SSHD_OPTS="):
                require(shlex.split(line.strip().split("=", 1)[1], comments=True) in ([], [""]),
                        "Alternate sshd options/config unsupported")
    argv = " ".join(part.decode() for part in (SSHD_PROC / value["MainPID"] / "cmdline").read_bytes().split(b"\0") if part)
    require(argv == "/usr/sbin/sshd -D" or re.fullmatch(
        r"sshd: /usr/sbin/sshd -D \[listener\] \d+ of \d+-\d+ startups", argv),
        "Running sshd has alternate/unverified arguments; no policy activation")
    return value["MainPID"]


def dropin_text(value, original_paths):
    keyfile, _ = ssh_files(value)
    return (f"# node-maintenance-peer:{value['setup_id']}\n"
            f"Match User rishik Address {NODES[value['peer']]} LocalAddress {NODES[value['node']]} LocalPort 22\n"
            "    AuthorizedKeysFile " + " ".join([*original_paths, str(keyfile)]) + "\n").encode()


def policy_baseline(value):
    manifest = ssh_manifest(value)
    ssh_service()
    execute(["/usr/sbin/sshd", "-t", "-f", str(SSHD_CONFIG)])
    profiles = {}
    for name, context in ssh_contexts(value).items():
        effective = ssh_effective(context)
        require(effective.get("pubkeyauthentication") == ["yes"]
                and effective.get("forcecommand") == ["none"] and effective.get("chrootdirectory") == ["none"],
                "Original SSH restrictions cannot execute the fixed read-only peer protocol; no waiver")
        key_paths(effective)
        profiles[name] = policy_shape(effective)
    require(ssh_manifest(value) == manifest, "Concurrent original SSH configuration drift; no activation")
    return {"manifest": manifest, "profiles": profiles}


def validate_policy(value, authorization, installed):
    policy = authorization["policy"]
    keyfile, dropin = ssh_files(value)
    expected = dict(policy["manifest"])
    text = dropin_text(value, policy["profiles"][next(iter(ssh_contexts(value)))]["authorized_keys"])
    if installed:
        expected[str(dropin)] = {"sha256": sha(text), "mode": 0o644}
    require(ssh_manifest(value, text if installed else None) == expected,
            "Foreign/concurrent SSH config drift; do not activate/reload")
    pid = ssh_service()
    execute(["/usr/sbin/sshd", "-t", "-f", str(SSHD_CONFIG)])
    for index, (name, context) in enumerate(ssh_contexts(value).items()):
        wanted = dict(policy["profiles"][name])
        if installed and index == 0:
            wanted["authorized_keys"] = [*wanted["authorized_keys"], str(keyfile)]
        require(policy_shape(ssh_effective(context)) == wanted,
                "Native effective SSH policy changed beyond exact peer key file; no activation/reload")
    require(ssh_manifest(value, text if installed else None) == expected, "SSH config changed during native validation")
    return pid


def reload_policy(value, authorization, installed):
    pid = validate_policy(value, authorization, installed)
    execute(["/usr/bin/systemctl", "reload", "ssh.service"])
    require(validate_policy(value, authorization, installed) == pid,
            "SSH reload failed/ambiguous or daemon identity changed; no ready receipt")


def activation_verified(value, directory):
    record = public_json(directory / "authorization.json")
    keyfile, dropin = ssh_files(value)
    require(record["activated"] is True and not (directory / "authorization.revoked.json").exists()
            and record["setup_id"] == value["setup_id"] and record["expires_epoch"] == value["expires_epoch"]
            and record["entry"] == authorized_entry(value, record["incoming_public_key"])
            and record["incoming_key_fingerprint"] == public_key(record["incoming_public_key"])
            and checked(keyfile, 0o444).read_bytes() == (record["entry"] + "\n").encode()
            and checked(dropin, 0o644).read_bytes() == dropin_text(
                value, record["policy"]["profiles"][next(iter(ssh_contexts(value)))]["authorized_keys"]),
            "Exact activated restricted key/drop-in absent/drifted; no protocol readiness")
    return record


def remove_authorization(value, directory, record):
    keyfile, dropin = ssh_files(value)
    marker = directory / "authorization.revoked.json"
    revoked = {"setup_id": value["setup_id"], "authorization_sha256": sha(canonical(record))}
    require(record["setup_id"] == value["setup_id"] and record["expires_epoch"] == value["expires_epoch"]
            and record["entry"] == authorized_entry(value, record["incoming_public_key"])
            and record["incoming_key_fingerprint"] == public_key(record["incoming_public_key"]),
            "Foreign authorization cleanup record")
    if marker.exists():
        require(public_json(marker) == revoked, "Foreign revocation record; no cleanup")
    if record["activated"] is True:
        if not marker.exists():
            activation_verified(value, directory)
        validate_policy(value, record, installed=dropin.exists())
    else:
        require(record["activated"] is False and not (directory / "run.json").exists()
                and not (directory / "authorization.json").exists(), "Pending setup has run/ready state; retain")
        expected = dict(record["policy"]["manifest"])
        text = dropin_text(value, record["policy"]["profiles"][next(iter(ssh_contexts(value)))]["authorized_keys"])
        if dropin.exists():
            expected[str(dropin)] = {"sha256": sha(text), "mode": 0o644}
        require(ssh_manifest(value, text if dropin.exists() else None) == expected,
                "Original SSH config drift during pending cleanup; retain")
    if not marker.exists():
        write_new(marker, canonical(revoked))
    for path, mode, expected in (
            (keyfile, 0o444, (record["entry"] + "\n").encode()),
            (dropin, 0o644, dropin_text(value, record["policy"]["profiles"][next(iter(ssh_contexts(value)))]["authorized_keys"]))):
        if path.exists():
            require(checked(path, mode).read_bytes() == expected, "Foreign owned SSH artifact; retain and inspect")
            path.unlink()
    reload_policy(value, record, installed=False)
    cleaned = directory / "authorization.cleaned.json"
    if cleaned.exists():
        require(public_json(cleaned) == revoked, "Foreign cleanup receipt")
    else:
        write_new(cleaned, canonical(revoked))


def prepare_input(setup_id):
    identifier(setup_id)
    incoming = incoming_directory(setup_id)
    value = json.loads((incoming / "setup.json").read_bytes())
    require(set(value) == {"setup_id", "node", "peer", "started_epoch", "expires_epoch",
                           "peer_host_key", "peer_host_fingerprint", "source_sha256", "operator_ip", *profile_fields()}
            and value["setup_id"] == setup_id and value["node"] in NODES
            and value["peer"] == pair_peer(value)
            and isinstance(value["started_epoch"], int)
            and (value["expires_epoch"] is None or
                 (isinstance(value["expires_epoch"], int) and value["expires_epoch"] == value["started_epoch"] + 86400))
            and time.time() >= value["started_epoch"]
            and (value["expires_epoch"] is None or time.time() - value["started_epoch"] < 900)
            and set(value["source_sha256"]) == set(SOURCES), "Exact fresh immutable 24h setup scope required")
    require(str(ipaddress.IPv4Address(value["operator_ip"])) == value["operator_ip"]
            and value["operator_ip"] not in NODES.values(), "Exact distinct trusted Windows source IP required")
    host_identity(value["node"])
    known_host(value)
    sources = {name: (incoming / name).read_bytes() for name in SOURCES}
    require(all(sha(data) == value["source_sha256"][name] for name, data in sources.items())
            and sha(Path(__file__).read_bytes()) == value["source_sha256"][SOURCES[0]], "Approved setup source drift")
    return value, sources


def prepare(setup_id, validated=None):
    value, sources = validated or prepare_input(setup_id)
    require(scope_current(value) and (value["expires_epoch"] is None or time.time() - value["started_epoch"] < 900),
            "Setup expired while waiting for original root lock")
    host_identity(value["node"])
    if not PUBLIC.exists():
        PUBLIC.mkdir(mode=0o755)
        PUBLIC.chmod(0o755)
    checked(PUBLIC, 0o755, directory=True)
    require(not (PUBLIC / "current.json").exists(), "Existing single-use scope; never reset/replace expiry")
    directory = PUBLIC / setup_id
    directory.mkdir(mode=0o755)
    directory.chmod(0o755)
    private = PRIVATE / setup_id
    private.mkdir(mode=0o700)
    execute(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
             "node-maintenance-peer:" + setup_id, "-f", str(private / "identity")])
    checked(private / "identity", 0o600)
    key = " ".join((private / "identity.pub").read_text().split()[:2])
    value.update(public_key_fingerprint=public_key(key),
                 original_boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                 original_kernel=platform.release())
    write_new(private / "known_hosts", known_host(value), 0o600)
    for name, data in sources.items():
        write_new(directory / name, data)
    write_new(directory / "config.json", canonical(value))
    write_new(directory / "public-key.txt", (key + "\n").encode())
    write_new(PUBLIC / "current.json", canonical({"setup_id": setup_id}))
    return {"setup_id": setup_id, "node": value["node"], "public_key": key,
            "public_key_fingerprint": value["public_key_fingerprint"], "expires_epoch": value["expires_epoch"]}


def authorize():
    value, directory = config()
    incoming = incoming_directory(value["setup_id"]) / "peer-public-key.txt"
    key = incoming.read_text().strip()
    entry = authorized_entry(value, key)
    record = {"setup_id": value["setup_id"], "expires_epoch": value["expires_epoch"], "entry": entry,
              "incoming_key_fingerprint": public_key(key), "incoming_public_key": key,
              "policy": policy_baseline(value), "activated": False}
    keyfile, dropin = ssh_files(value)
    write_new(directory / "authorization.pending.json", canonical(record), 0o600)
    original_paths = record["policy"]["profiles"][next(iter(ssh_contexts(value)))]["authorized_keys"]
    write_new(dropin, dropin_text(value, original_paths), 0o644)
    reload_policy(value, record, installed=True)
    require(scope_current(value), "Scope expired during native SSH setup")
    write_new(keyfile, (entry + "\n").encode())
    validate_policy(value, record, installed=True)
    record["activated"] = True
    write_new(directory / "authorization.json", canonical(record))
    return local_proof(require_probe=False)


def probe():
    value, directory = config()
    own = local_proof(require_probe=False)
    validate_policy(value, public_json(directory / "authorization.json"), installed=True)
    peer = request("proof")
    require(peer["node"] == value["peer"] and peer["peer"] == value["node"]
            and all(peer[k] == own[k] for k in ("setup_id", "started_epoch", "expires_epoch", "source_sha256"))
            and peer["incoming_key_fingerprint"] == own["public_key_fingerprint"]
            and own["incoming_key_fingerprint"] == peer["public_key_fingerprint"], "Actual restricted peer probe identity drift")
    audit = request("audit")
    require(audit["name"] == value["peer"] and audit["boot_id"] == peer["original_boot_id"]
            and audit["kernel"] == peer["original_kernel"], "Actual read-only peer audit binding drift")
    write_new(directory / "probe.json", canonical({"config_sha256": sha(canonical(value)),
                                                 "peer_proof_sha256": sha(canonical(peer)),
                                                 "verified_epoch": time.time()}))
    return local_proof()


def boot_unit_quiescent(native, path):
    require(native["LoadState"] == "loaded" and native["ActiveState"] in ("inactive", "failed")
            and native["Job"] == "0" and native["MainPID"] == native["ControlPID"] == "0"
            and native["User"] == "root" and native["FragmentPath"] == str(path),
            "Boot producer still active or foreign; retain channel")


def cleanup(setup_id):
    identifier(setup_id)
    checked(PUBLIC, 0o755, directory=True)
    require(public_json(PUBLIC / "current.json") == {"setup_id": setup_id}, "Foreign cleanup scope")
    directory = checked(PUBLIC / setup_id, 0o755, directory=True)
    value = public_json(directory / "config.json")
    pair_peer(value)
    require(value["setup_id"] == setup_id
            and sha(checked(directory / SOURCES[0], 0o444).read_bytes()) == value["source_sha256"][SOURCES[0]]
            and sha(Path(__file__).read_bytes()) == value["source_sha256"][SOURCES[0]], "Exact cleanup source drift")
    host_identity(value["node"])
    h = helper(value, directory)
    if (directory / "run.json").exists():
        grant = public_json(directory / "run.json")
        if value["node"] == "rishik-controller":
            status = h.cold_public(cold_path("/var/lib/node-maintenance-cold-status") / (grant["run_id"] + ".json"))
            if PROFILE == "worker1":
                h.contract_scope(status["worker_contract"])
            require(status["completed"] is True
                    and all(status["worker_contract"][k] == grant[k] for k in grant),
                    "Live/blocked/foreign controller run; retain channel")
            for suffix in (".service", "-guard.service"):
                unit = cold_name("node-maintenance-cold-") + grant["run_id"] + suffix
                native = h.worker_unit_status(unit)
                require(native["LoadState"] == "loaded" and native["ActiveState"] in ("inactive", "failed")
                        and native["Job"] == "0" and native["FragmentPath"] == "/etc/systemd/system/" + unit,
                        "Controller units still active; retain channel")
                require(native["MainPID"] == "0" and native["ControlPID"] == "0", "Controller service children active")
                h.worker_cgroup_empty(unit, native)
            timer = cold_name("node-maintenance-cold-") + grant["run_id"] + "-guard.timer"
            native = h.worker_unit_status(timer)
            require(native["LoadState"] == "loaded" and native["Job"] == "0"
                    and native["FragmentPath"] == "/etc/systemd/system/" + timer,
                    "Completed controller guard timer identity drift")
            execute(["/usr/bin/systemctl", "disable", "--now", timer])
        else:
            status = h.worker_status(grant["run_id"])["record"]
            require(status["phase"] in ("cancelled", "failed", "packages-complete")
                    and all(status["contract"][k] == grant[k] for k in grant), "Live/foreign worker run; retain channel")
            if value["expires_epoch"] is None or time.time() < value["expires_epoch"]:
                controller = request("controller-status", grant["run_id"], grant["host_step_id"])
                require(controller["completed"] is True and controller["plan_sha256"] == grant["plan_sha256"],
                        "Controller recovery not terminal; retain still-valid peer channel")
            idle(h, grant["run_id"], grant["host_step_id"])
            for suffix in ("-finalize.service", "-finalize.timer"):
                native = h.worker_unit_status(cold_name("node-maintenance-cold-worker-") + grant["run_id"] + suffix)
                require(native["ActiveState"] in ("inactive", "failed") and native["Job"] == "0",
                        "Worker finalizer still active; retain channel")
            if PROFILE == "worker1":
                boot = cold_name("node-maintenance-cold-worker-") + grant["run_id"] + "-boot.service"
                path = Path("/etc/systemd/system") / boot
                if path.exists():
                    root = checked(h.cold_path("/var/lib/node-maintenance-cold-worker") / grant["run_id"],
                                   0o700, directory=True)
                    require(set(grant["source_bindings"]) == set(h.bundle_files()),
                            "Boot cleanup requires the exact registered worker bundle")
                    for relative, expected in grant["source_bindings"].items():
                        require(sha(checked(root / relative, 0o600).read_bytes()) == expected,
                                "Boot cleanup registered source drift")
                    cold = h.load_cold(root / ".github/scripts/node-maintenance-cold.py")
                    require(checked(path, 0o644).read_bytes()
                            == cold.worker_boot_unit(status["contract"]).encode(),
                            "Foreign boot producer unit; retain channel")
                    native = h.worker_unit_status(boot)
                    boot_unit_quiescent(native, path)
                    h.worker_cgroup_empty(boot, native)
                    execute(["/usr/bin/systemctl", "disable", boot])
                    checked(path, 0o644).unlink()
                    execute(["/usr/bin/systemctl", "daemon-reload"])
    authorization = directory / "authorization.json"
    record = (public_json(authorization) if authorization.exists()
              else json.loads(checked(directory / "authorization.pending.json", 0o600).read_bytes()))
    remove_authorization(value, directory, record)
    private = PRIVATE / setup_id
    if private.exists():
        checked(private, 0o700, directory=True)
        for name, mode in (("identity", 0o600), ("identity.pub", 0o644), ("known_hosts", 0o600)):
            if (private / name).exists():
                checked(private / name, mode).unlink()
        private.rmdir()
    (PUBLIC / "current.json").unlink()
    return {"setup_id": setup_id, "owned_keyfile_dropin_removed": True, "host_local_identity_removed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("serve", "prepare", "authorize", "probe", "cleanup"))
    parser.add_argument("--setup-id")
    parser.add_argument("--profile", choices=("worker2", "worker1"), default="worker2")
    args = parser.parse_args()
    select_profile(args.profile)
    if args.operation == "serve":
        require(args.setup_id is None and os.geteuid() == account().pw_uid
                and "SSH_TTY" not in os.environ, "Incoming protocol is existing non-root rishik only; no PTY")
        value, _ = config()
        connection = os.environ.get("SSH_CONNECTION", "").split()
        require(len(connection) == 4 and connection[0] == NODES[value["peer"]]
                and connection[2] == NODES[value["node"]] and all(p.isdigit() for p in (connection[1], connection[3])),
                "Foreign SSH peer/node")
        text = os.environ.get("SSH_ORIGINAL_COMMAND", "")
        os.environ.clear()
        os.environ.update(READ_ENV)
        result = dispatch(text)
    else:
        require(os.geteuid() == 0 and args.setup_id is not None, "Visible operator root setup only")
        identifier(args.setup_id)
        validated = prepare_input(args.setup_id) if args.operation == "prepare" else None
        if args.operation == "cleanup":
            require(public_json(PUBLIC / "current.json") == {"setup_id": args.setup_id}, "Foreign cleanup scope")
            value = public_json(PUBLIC / args.setup_id / "config.json")
            host_identity(value["node"])
        elif validated is None:
            require(config()[0]["setup_id"] == args.setup_id, "Foreign setup invocation")
        with setup_lock():
            if args.operation == "prepare":
                result = prepare(args.setup_id, validated)
            elif args.operation == "cleanup":
                result = cleanup(args.setup_id)
            else:
                require(config()[0]["setup_id"] == args.setup_id, "Foreign setup invocation")
                result = authorize() if args.operation == "authorize" else probe()
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError):
        print("STOP: restricted maintenance read/setup rejected; no pause permitted; inspect locally", file=os.sys.stderr)
        raise SystemExit(1)
