"""Fixed artifact checks for built-in and operator-provisioned toolchains."""

import ast
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import HTTPException

ProfileName = Literal[
    "json-document", "python-syntax", "javascript-syntax", "typescript-check"
]


@dataclass(frozen=True)
class Profile:
    language: str
    suffix: str
    command: tuple[str, ...] = ()
    image_setting: str = ""

    @property
    def environment(self):
        return "container" if self.command else "built-in"


PROFILES = {
    "json-document": Profile("JSON", ".json"),
    "python-syntax": Profile("Python", ".py"),
    "javascript-syntax": Profile(
        "JavaScript",
        ".mjs",
        ("node", "--check", "/input/artifact.mjs"),
        "MESH_JAVASCRIPT_CHECK_IMAGE",
    ),
    "typescript-check": Profile(
        "TypeScript",
        ".ts",
        (
            "tsc",
            "--pretty",
            "false",
            "--noEmit",
            "--strict",
            "--target",
            "es2022",
            "--skipLibCheck",
            "/input/artifact.ts",
        ),
        "MESH_TYPESCRIPT_CHECK_IMAGE",
    ),
}
MAX_INPUT = 96 * 1024
TIMEOUT = 20
IMAGE_DIGEST = re.compile(r"(?:[a-zA-Z0-9._:/-]+@)?sha256:[a-f0-9]{64}")


def container_config(profile):
    backend = os.getenv("MESH_CHECK_CONTAINER", "")
    if backend not in ("docker", "podman"):
        return None
    binary = shutil.which(backend)
    image = os.getenv(profile.image_setting, "")
    if not binary or not IMAGE_DIGEST.fullmatch(image):
        return None
    return binary, image


def discover():
    return [
        {
            "id": name,
            "language": profile.language,
            "environment": profile.environment,
            "configured": not profile.command or container_config(profile) is not None,
            "max_input_bytes": MAX_INPUT,
            "timeout_seconds": TIMEOUT if profile.command else None,
        }
        for name, profile in PROFILES.items()
    ]


def inspect_document(profile_name, content):
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        return {"passed": False, "diagnostic": "Expected a UTF-8 artifact."}
    try:
        if profile_name == "json-document":
            value = json.loads(text)
            return {"passed": True, "diagnostic": f"Valid JSON {type(value).__name__}."}
        ast.parse(text, filename="artifact.py")
    except SyntaxError as exc:
        # Keep diagnostics independent of the source contents.
        return {
            "passed": False,
            "diagnostic": f"Invalid Python syntax on line {exc.lineno or 0}.",
        }
    except (ValueError, RecursionError, MemoryError):
        return {
            "passed": False,
            "diagnostic": "Invalid or excessively nested document.",
        }
    return {"passed": True, "diagnostic": "Python parsed successfully."}


def command(binary, image, profile, directory, name):
    return [
        binary,
        "run",
        "--rm",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--ipc=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=32",
        "--memory=256m",
        "--cpus=1",
        "--user=65534:65534",
        "--workdir=/input",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=16777216",
        "--mount",
        f"type=bind,source={directory},destination=/input,readonly",
        "--entrypoint",
        profile.command[0],
        image,
        *profile.command[1:],
    ]


def check_environment(profile):
    settings = container_config(profile)
    if settings is None:
        raise HTTPException(
            503, "Configure the local container runtime and the pinned toolchain image."
        )
    return settings


def runtime_env():
    return {
        name: os.environ[name]
        for name in ("PATH", "HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME")
        if name in os.environ
    }


def check(profile_name, content, job):
    profile = PROFILES[profile_name]
    if len(content) > MAX_INPUT:
        return {
            "passed": False,
            "diagnostic": "Artifact exceeds the check input limit.",
        }
    if not profile.command:
        return inspect_document(profile_name, content)
    binary, image = check_environment(profile)
    name = "costramesh-check-" + job.hex
    with TemporaryDirectory(prefix="costramesh-artifact-") as directory:
        root = Path(directory)
        root.chmod(0o755)
        artifact = root / ("artifact" + profile.suffix)
        artifact.write_bytes(content)
        artifact.chmod(0o444)
        try:
            # Compiler output can include source text. The persisted receipt uses
            # only exit status, never stdout or stderr from the submitted file.
            result = subprocess.run(
                command(binary, image, profile, root, name),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=runtime_env(),
                timeout=TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            try:
                subprocess.run(
                    [binary, "rm", "-f", name],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=runtime_env(),
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            return {"passed": False, "diagnostic": "The check timed out."}
        except OSError:
            return {
                "passed": False,
                "diagnostic": "The container command could not start.",
            }
    if result.returncode == 0:
        return {
            "passed": True,
            "diagnostic": f"{profile.language} toolchain accepted the artifact.",
        }
    if result.returncode in (125, 126, 127):
        return {
            "passed": False,
            "diagnostic": "The runtime or toolchain image could not start.",
        }
    return {
        "passed": False,
        "diagnostic": f"{profile.language} toolchain reported a failed check.",
    }
