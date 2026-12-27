from __future__ import annotations

import importlib.metadata
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


def run(command: list[str], *, cwd: Path) -> None:
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def environment_python(environment: Path) -> Path:
    if os.name == "nt":
        return environment / "Scripts" / "python.exe"
    return environment / "bin" / "python"


def validate_distribution(distribution: Path, label: str, workspace: Path) -> None:
    environment = workspace / f"venv-{label}"
    venv.EnvBuilder(with_pip=True, clear=True).create(environment)
    python = environment_python(environment)

    run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            str(distribution.resolve()),
        ],
        cwd=workspace,
    )
    run([str(python), "-m", "pip", "check"], cwd=workspace)

    check_metadata = (
        "import importlib.metadata as m; "
        "from pathlib import Path; "
        "d=m.distribution('voxrigor'); "
        "assert d.version == '0.2.0.dev0', d.version; "
        "assert Path(d.locate_file('voxrigor')).is_dir(); "
        "print('installed voxrigor', d.version)"
    )
    run([str(python), "-c", check_metadata], cwd=workspace)
    run(
        [
            str(python),
            "-c",
            "import voxrigor; "
            "from voxrigor.plugins import PLUGIN_API_VERSION; "
            "assert PLUGIN_API_VERSION; "
            "print('imported', voxrigor.__name__)",
        ],
        cwd=workspace,
    )

    scripts = environment / ("Scripts" if os.name == "nt" else "bin")
    cli = scripts / ("voxrigor.exe" if os.name == "nt" else "voxrigor")
    if not cli.is_file():
        raise RuntimeError(f"Installed CLI entry point is missing: {cli}")
    result = subprocess.run(
        [str(cli), "--help"],
        cwd=workspace,
        check=True,
        text=True,
        capture_output=True,
    )
    if "Usage" not in result.stdout and "usage" not in result.stdout.lower():
        raise RuntimeError(f"CLI help output did not contain usage text: {result.stdout!r}")
    print(f"{label}: metadata, import, pip check and CLI smoke passed", flush=True)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: validate_distributions.py DIST_DIRECTORY")
    dist = Path(sys.argv[1]).resolve()
    if not dist.is_dir():
        raise SystemExit(f"Distribution directory does not exist: {dist}")

    wheels = sorted(dist.glob("voxrigor-*.whl"))
    sdists = sorted(dist.glob("voxrigor-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(
            f"Expected exactly one VoxRigor wheel and sdist; found "
            f"{len(wheels)} wheel(s), {len(sdists)} sdist(s)"
        )

    with tempfile.TemporaryDirectory(prefix="voxrigor-package-check-") as temporary:
        workspace = Path(temporary)
        validate_distribution(wheels[0], "wheel", workspace)
        validate_distribution(sdists[0], "sdist", workspace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
