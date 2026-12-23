"""Ask the kernel, from inside, what a container of an isolated agent really is.

python -m examples.isolation_check --engine docker --image sha256:...

The worker's own code decides how a container starts. This check does not read that code.
It starts one in the same way and reports what the kernel says there. It needs no model."""

import argparse
import os
import subprocess
import sys

from bridges.isolation import Container

SECRET = "COSTRAMESH_CHECK_SECRET"
PROBE = r"""
grep -E '^(Uid|CapEff|CapBnd|NoNewPrivs|Seccomp):' /proc/self/status | tr '\t' ' '
echo "interfaces: $(tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' ' | tr '\n' ' ')"
echo "routes: $(tail -n +2 /proc/net/route | wc -l)"
echo "root: $(awk '$2=="/"{print $4}' /proc/mounts | cut -d, -f1)"
cd /sys/fs/cgroup
if [ -e memory.max ]; then
 echo "memory: $(cat memory.max)"; echo "swap: $(cat memory.swap.max)"
 echo "processes: $(cat pids.max)"
else # The first version of control groups counts memory and swap together.
 most=$(cat memory/memory.limit_in_bytes)
 echo "memory: $most"; echo "swap: $(($(cat memory/memory.memsw.limit_in_bytes)-most))"
 echo "processes: $(cat pids/pids.max)"
fi
echo "engine: $(ls /var/run/docker.sock /run/docker.sock /run/podman 2>/dev/null | wc -l)"
echo "secret: $(env | grep -c COSTRAMESH_CHECK_SECRET)"
echo "others: $(ls /proc | grep -c '^[0-9]')"
"""


def ask(container):
    """What the probe prints, as names and values."""
    os.environ[SECRET] = "must stay outside"
    done = subprocess.run(
        [
            *container.arguments("costramesh-check-" + os.urandom(6).hex(), "check"),
            "--entrypoint=sh",
            container.image,
            "-c",
            PROBE,
        ],
        env=container.environment() | {SECRET: os.environ[SECRET]},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return {
        name: value.strip()
        for name, _, value in (line.partition(":") for line in done.stdout.splitlines())
    }


def judge(found, container):
    """Each boundary with whether it holds."""
    limit = str(container.memory * 1024 * 1024)
    return {
        "It is not root": found["Uid"].split()[:1] != ["0"],
        "It has no capability": int(found["CapEff"], 16) == 0,
        "It can never get one": int(found["CapBnd"], 16) == 0,
        "It cannot gain privileges": found["NoNewPrivs"] == "1",
        "System calls are filtered": found["Seccomp"] == "2",
        "It has no network": found["interfaces"] == "lo" and found["routes"] == "0",
        "Its system files are read only": found["root"] == "ro",
        "Its memory is limited": found["memory"] == limit,
        "It has no swap": found["swap"] == "0",
        "Its processes are limited": found["processes"] == str(container.processes),
        "It cannot reach the engine": found["engine"] == "0",
        "It does not see the worker's environment": found["secret"] == "0",
        "It does not see other processes": int(found["others"]) < 12,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("--image", required=True, help="sha256 digest of the image")
    chosen = parser.parse_args()
    container = Container.configure(chosen.engine, chosen.image)
    result = judge(ask(container), container)
    for name, holds in result.items():
        print(("ok      " if holds else "FAILED  ") + name)
    sys.exit(not all(result.values()))


if __name__ == "__main__":
    main()
