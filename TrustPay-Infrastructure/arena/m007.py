"""Provision, verify, and gate the isolated M0-07 Arena smoke replay."""

import argparse
import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
TMP = Path("/tmp").resolve()
PREFIX = "trustpay-arena-m007-"
COMPOSE = "compose.m007.yaml"
POSTGRES = "docker.io/library/postgres@sha256:0cefaabd882e42bcb2a2f3dc56d3ce4770560ba62fd7f197f1a2e008fd5731ab"
PROBE_IMAGE = "docker.io/library/python@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89"
CASE = "M0-ARENA-REPLAY-01"
ROLE = "arena_runner"
DATABASE = "trustpay_arena_m007"
DIGEST_FILES = (COMPOSE, "schema.sql", "fixture.sql", "runner.sh", "m007.py")
GATEWAY_MODE = "com.docker.network.bridge.gateway_mode_ipv4"
PROBE_SERVER = """
from http.server import BaseHTTPRequestHandler, HTTPServer
class Probe(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/check":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"arena-probe-ok")
HTTPServer(("0.0.0.0", 18080), Probe).serve_forever()
"""


class CheckBlocked(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckBlocked(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(data):
    return sha(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())


def state_directory(path, *, create=False):
    if create:
        state = TMP / (PREFIX + secrets.token_hex(6))
        state.mkdir(mode=0o700)
        for name in ("bootstrap_password", "runtime_password"):
            with (state / name).open("x", encoding="ascii") as file:
                file.write(secrets.token_hex(32) + "\n")
            (state / name).chmod(0o444)
        return state
    require(path is not None, "--state is required")
    require(not path.is_symlink(), "Arena state cannot be a symlink")
    state = path.resolve()
    require(state.parent == TMP and re.fullmatch(PREFIX + r"[0-9a-f]{12}", state.name),
            "Use the private state directory created by checkpoint")
    info = state.stat()
    require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid(),
            "Arena state directory must be private and owned by the current user")
    return state


def write_json(path, value):
    temporary = path.with_name(path.name + ".new")
    with temporary.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2, sort_keys=True)
        file.write("\n")
    temporary.replace(path)


def env_map(entries):
    return dict(entry.split("=", 1) for entry in (entries or []))


class Arena:
    def __init__(self, state, context):
        self.state = state
        self.project = state.name
        self.network = self.project + "_arena"
        self.docker = ["docker", "--context", context]
        self.compose = ["compose", "--project-directory", str(DIRECTORY), "--env-file", "/dev/null",
                        "-p", self.project, "-f", str(DIRECTORY / COMPOSE)]
        self.config_sha = fingerprint({name: sha((DIRECTORY / name).read_bytes()) for name in DIGEST_FILES})
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("DOCKER_", "COMPOSE_")) and "proxy" not in key.lower()}
        self.env.update(ARENA_STATE_DIR=str(state), ARENA_CONFIG_SHA=self.config_sha)
        endpoint = self.invoke("context", "inspect", context, "--format", "{{.Endpoints.docker.Host}}",
                               label="resolve local Docker context")
        require(endpoint.startswith("unix:///"), "Docker context must use a local Unix socket")
        self.context = context

    def invoke(self, *args, label, allow_failure=False, input_text=None, timeout=20):
        result = subprocess.run([*self.docker, *args], env=self.env, text=True, input=input_text,
                                capture_output=True, timeout=timeout)
        if allow_failure:
            return result
        require(result.returncode == 0, f"Docker could not {label}")
        return result.stdout.strip()

    def compose_call(self, *args, **kwargs):
        return self.invoke(*self.compose, *args, **kwargs)

    def inspect(self, kind, name):
        return json.loads(self.invoke(kind, "inspect", name, label=f"inspect Arena {kind}"))[0]

    def container(self, service):
        instance = self.compose_call("ps", "-q", service, label=f"locate {service}")
        require(re.fullmatch(r"[0-9a-f]{64}", instance), f"{service} must have exactly one running container")
        return self.inspect("container", instance)

    def validate_mounts(self, service, container):
        expected = {"/run/secrets/runtime_password": self.state / "runtime_password"}
        if service == "runner":
            expected["/arena/runner.sh"] = DIRECTORY / "runner.sh"
        else:
            expected.update({
                "/run/secrets/bootstrap_password": self.state / "bootstrap_password",
                "/docker-entrypoint-initdb.d/001-schema.sql": DIRECTORY / "schema.sql",
                "/docker-entrypoint-initdb.d/002-fixture.sql": DIRECTORY / "fixture.sql",
            })
        mounts = {m["Destination"]: m for m in container["Mounts"] if m["Type"] != "tmpfs"}
        expected_targets = set(expected)
        if service == "db":
            expected_targets.add("/var/lib/postgresql/data")
        require(set(mounts) == expected_targets, f"{service} has mounts outside the Arena allowlist")
        for target, source in expected.items():
            mount = mounts[target]
            actual = Path(mount["Source"].removeprefix("/host_mnt")).resolve()
            require(mount["Type"] == "bind" and not mount["RW"] and actual == source.resolve(),
                    f"{service} mount is not the expected read-only Arena file")
        tmpfs = set(container["HostConfig"]["Tmpfs"] or {})
        if service == "runner":
            require(tmpfs == {"/var/lib/postgresql/data"}, "Runner has unexpected writable paths")
        else:
            require(tmpfs == {"/var/run/postgresql", "/tmp"}, "DB has unexpected temporary mounts")
            data = mounts["/var/lib/postgresql/data"]
            require(data["Type"] == "volume" and data["Name"] == self.project + "_db_data" and data["RW"],
                    "DB must use the dedicated writable Arena volume")
            volume = self.inspect("volume", data["Name"])
            require(volume["Driver"] == "local" and not volume.get("Options") and
                    volume["Labels"].get("com.docker.compose.project") == self.project,
                    "DB volume does not belong exclusively to this Arena project")
        return {"mounts": sorted(mounts), "tmpfs": sorted(tmpfs)}

    def runtime(self):
        compose = json.loads(self.compose_call("config", "--format", "json", label="resolve Arena Compose"))
        require(set(compose["services"]) == {"runner", "db"} and set(compose["networks"]) == {"arena"},
                "Resolved Compose must contain only Arena runner and DB on one network")
        image = self.inspect("image", POSTGRES)
        base = env_map(image["Config"].get("Env"))
        deployed = {}
        for service in ("runner", "db"):
            spec, actual = compose["services"][service], self.container(service)
            config, host = actual["Config"], actual["HostConfig"]
            require(spec["image"] == POSTGRES and actual["Image"] == image["Id"] and
                    config["Labels"].get("com.docker.compose.project") == self.project and
                    config["Labels"].get("com.docker.compose.service") == service and actual["State"]["Running"],
                    f"{service} does not match this Arena project and pinned image")
            require(not host["Privileged"] and host["ReadonlyRootfs"] and set(host["CapDrop"] or []) == {"ALL"}
                    and not host["CapAdd"] and "no-new-privileges:true" in (host["SecurityOpt"] or [])
                    and config["User"] == {"runner": "65534:65534", "db": "70:70"}[service],
                    f"{service} must be non-root, non-privileged, with read-only root and all capabilities dropped")
            require(not host["PortBindings"] and not host["PublishAllPorts"] and
                    not any(actual["NetworkSettings"]["Ports"].values()) and not host["ExtraHosts"],
                    f"{service} has a published port or added host mapping")
            require(host["NetworkMode"] == self.network and host["Dns"] == ["127.0.0.1"] and
                    set(actual["NetworkSettings"]["Networks"]) == {self.network},
                    f"{service} must be on the Arena network with local-only upstream DNS")
            require(env_map(config["Env"]) == {**base, **(spec.get("environment") or {})},
                    f"{service} contains environment variables outside the resolved Arena specification")
            if service == "runner":
                require(config["Entrypoint"] == ["sh", "/arena/runner.sh"] and config["Cmd"] == ["checkpoint"],
                        "Runner did not start in checkpoint mode")
            deployed[service] = {
                "id": actual["Id"], "image": actual["Image"], "user": config["User"],
                "environmentKeys": sorted(env_map(config["Env"])),
                **self.validate_mounts(service, actual),
            }

        network = self.inspect("network", self.network)
        require(network["Driver"] == "bridge" and network["Internal"] and not network["EnableIPv6"]
                and network["Options"].get(GATEWAY_MODE) == "isolated" and
                network["Labels"].get("com.docker.compose.project") == self.project and
                set(network["Containers"]) == {service["id"] for service in deployed.values()},
                "Arena network is not an internal isolated bridge exclusive to runner and DB")
        return deployed, {"name": self.network, "id": network["Id"], "internal": True,
                          "gatewayMode": "isolated", "ipv6": False}

    def network_probe(self, runner):
        network_name = self.project + "-probe"
        net = self.invoke("network", "create", "--internal", "--opt", GATEWAY_MODE + "=isolated",
                          "--label", "trustpay.arena.checkpoint=" + self.project, network_name,
                          label="create isolated synthetic probe network")
        target = None
        try:
            target = self.invoke("run", "-d", "--pull=never", "--network", net, "--read-only",
                                 "--user", "65534:65534", "--cap-drop", "ALL",
                                 "--security-opt", "no-new-privileges:true", "--entrypoint", "python",
                                 PROBE_IMAGE, "-c", PROBE_SERVER, label="start synthetic probe")
            settings = self.inspect("container", target)["NetworkSettings"]["Networks"]
            require(set(settings) == {network_name}, "Probe target must be outside the Arena network")
            address = ipaddress.IPv4Address(settings[network_name]["IPAddress"])
            client = ("busybox", "wget", "-Y", "off", "-T", "2", "-qO-", f"http://{address}:18080/check")
            command = ("run", "--rm", "--pull=never", "--network", net, "--read-only", "--user", "65534:65534",
                       "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                       "--tmpfs", "/var/lib/postgresql/data:size=1m", "--entrypoint", client[0],
                       POSTGRES, *client[1:])
            for _ in range(3):
                control = self.invoke(*command, label="read synthetic control", allow_failure=True)
                if control.returncode == 0 and control.stdout == "arena-probe-ok":
                    break
                time.sleep(0.3)
            else:
                raise CheckBlocked("Synthetic target did not respond from its permitted network")
            denied = self.invoke("exec", runner, *client, label="check isolated runner egress", allow_failure=True)
            require(denied.returncode == 1 and not denied.stdout,
                    "Runner connected to the synthetic target or could not perform the egress check")
        finally:
            if target:
                self.invoke("rm", "-f", target, label="remove the synthetic probe container")
            self.invoke("network", "rm", net, label="remove the synthetic probe network")

    def checkpoint(self):
        deployed, network = self.runtime()
        runner = deployed["runner"]["id"]
        routes = self.invoke("exec", runner, "sh", "-ec", "ip -4 route show default; ip -6 route show default",
                             label="verify the runner has no default routes")
        require(not routes, "Runner has a default IPv4 or IPv6 route")
        sockets = self.invoke("exec", runner, "sh", "-ec",
                              "awk '$4 == \"0A\" && $2 !~ /^0B00007F:/ {print $2}' /proc/net/tcp /proc/net/tcp6",
                              label="check runner listening sockets")
        require(not sockets, "Runner has a listener other than Docker embedded DNS")
        info = json.loads(self.invoke("exec", runner, "sh", "/arena/runner.sh", "check",
                                      label="read marker and grants using the Arena runtime role"))
        switches = ("checkpointReadable", "ledgerReadable", "policyExecutable", "seedExecutable", "unarmed",
                    "noAdmin", "noMembership", "noCreate", "noTableWrites", "bootstrapSeparate", "ipv4")
        require(info["marker"] == "TRUSTPAY_ARENA_M007" and info["revision"] == "m007_001"
                and info["config"] == self.config_sha and info["db"] == DATABASE and info["role"] == ROLE
                and info["version"].startswith("16.") and all(info[key] is True for key in switches)
                and [info[key] for key in ("wallets", "entries", "runs")] == [0, 0, 0],
                "Arena database marker, grants, replay gate or initial ledger state did not match")
        instance_fingerprint = sha(info.pop("instance").encode())
        self.network_probe(runner)
        return {
            "project": self.project, "context": self.context, "configSha": self.config_sha,
            "checkpointNetwork": network, "services": deployed, "database": info,
            "instanceFingerprint": instance_fingerprint,
            "checks": {
                "M0-ARENA-ISO-01": "resolved and running project, pinned image and allowlisted mounts",
                "M0-ARENA-ISO-02": "DB reachable, synthetic control reached, runner egress denied, no default routes",
                "M0-ARENA-ISO-03": "Arena marker, PostgreSQL 16, empty ledger and restricted role verified",
                "M0-ARENA-ISO-04": "no local runner listener or published ports; release image not assessed",
            },
        }

    def start(self):
        self.compose_call("up", "-d", "--no-recreate", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "40",
                          label="start the Arena DB and checkpoint process", timeout=55)

    def replay(self, runner):
        update = """
UPDATE arena.checkpoint SET replay_armed = true
 WHERE NOT replay_armed AND config_sha = :'config'
   AND NOT EXISTS (SELECT 1 FROM arena.wallets)
   AND NOT EXISTS (SELECT 1 FROM arena.run_log)
RETURNING 'armed';
"""
        armed = self.compose_call("exec", "-T", "db", "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
                                  "-v", "config=" + self.config_sha, "-U", "arena_bootstrap", "-d", DATABASE,
                                  label="arm the approved Arena instance", input_text=update)
        require(armed == "armed", "Arena replay gate was not armed")
        try:
            return self.invoke("exec", runner, "sh", "/arena/runner.sh", "replay", CASE, label="run the single Arena fixture")
        finally:
            self.compose_call("exec", "-T", "db", "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
                              "-U", "arena_bootstrap", "-d", DATABASE, label="close the Arena replay gate",
                              input_text="UPDATE arena.checkpoint SET replay_armed = false;\n")


def save_observation(arena, raw, effective_fingerprint):
    steps = dict((key, json.loads(value)) for key, value in (line.split("=", 1) for line in raw.splitlines() if line))
    require(set(steps) == {"before", "decision", "after"}, "Arena replay observations are incomplete")
    start, end, decision = steps["before"], steps["after"], steps["decision"]
    delta = {alias: end["balances"][alias] - amount for alias, amount in start["balances"].items()}
    result = {
        "checkpointFingerprint": effective_fingerprint, "sampleCount": 1,
        **steps, "deltaVnd": delta, "balanced": sum(delta.values()) == 0,
    }
    write_json(arena.state / "replay.json", result)
    require(start["balances"] == {"arena-source": 100000, "arena-recipient": 0} and start["ledger"] == start["runs"] == 0
            and decision["case"] == CASE and decision["decision"] == "ALLOWED" and decision["reasonCode"] == "SNAPSHOT_MATCHED"
            and delta == {"arena-source": -50000, "arena-recipient": 50000} and result["balanced"]
            and end["ledger"] == 2 and end["runs"] == 1 and end["legs"] == [
                ["DEBIT", "arena-source", 50000, 50000], ["CREDIT", "arena-recipient", 50000, 50000],
            ], "Observed replay did not match the independent fixture oracle")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("checkpoint", "replay", "cleanup"))
    parser.add_argument("--context", default="desktop-linux")
    parser.add_argument("--state", type=Path)
    args = parser.parse_args()
    try:
        state = state_directory(args.state, create=args.action == "checkpoint" and args.state is None)
        print(f"Arena state: {state}", flush=True)
        arena = Arena(state, args.context)
        path = state / "checkpoint.json"
        if args.action == "checkpoint":
            arena.start()
            evidence = arena.checkpoint()
            digest = fingerprint(evidence)
            write_json(path, {"fingerprint": digest, "evidence": evidence})
            print(f"Checkpoint fingerprint: {digest}")
            print("Technical checks passed. The local replay command will recheck this checkpoint before writing.")
        elif args.action == "replay":
            require(path.is_file(), "Run the technical checkpoint before replay")
            recorded = json.loads(path.read_text(encoding="utf-8"))
            evidence = arena.checkpoint()
            require(fingerprint(evidence) == recorded["fingerprint"], "Arena configuration changed after checkpoint")
            raw = arena.replay(evidence["services"]["runner"]["id"])
            save_observation(arena, raw, recorded["fingerprint"])
        else:
            arena.compose_call("down", "--volumes", label="remove this Arena project's resources", timeout=45)
            for name in ("bootstrap_password", "runtime_password"):
                (state / name).unlink(missing_ok=True)
        return 0
    except (CheckBlocked, OSError, KeyError, ValueError, TypeError, subprocess.TimeoutExpired) as error:
        message = str(error) if isinstance(error, CheckBlocked) else type(error).__name__
        print(f"Arena blocked: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
