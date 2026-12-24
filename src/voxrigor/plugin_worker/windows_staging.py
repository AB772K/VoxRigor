"""Host-side Windows AppContainer filesystem broker and Python runtime staging.

This module grants a single AppContainer package SID access only to its staged
runtime, declared read-only inputs and per-run output directory. It does not
claim to enforce a hard output-volume quota or an open-handle ceiling; those
controls remain mandatory blockers for enabling Windows plugin execution.
"""

from __future__ import annotations

import base64
import configparser
import csv
import ctypes
import hashlib
import importlib.metadata
import os
import shutil
import site
import stat
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.metadata import Distribution, EntryPoint
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast
from uuid import uuid4

from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from voxrigor.plugin_worker.protocol import StagedInputReference

_ACL_DACL_SECURITY_INFORMATION = 0x00000004
_ACL_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_READ_EXECUTE_MASK = "0x1200a9"
_MODIFY_MASK = "0x1301bf"
_PLUGIN_ENTRY_POINT_GROUP = "voxrigor.plugins"


class _CaseSensitiveConfigParser(configparser.ConfigParser):
    """Preserve the exact installed entry-point names while filtering metadata."""

    def optionxform(self, optionstr: str) -> str:
        return optionstr


class WindowsStagingError(RuntimeError):
    """Raised when a Windows AppContainer staging boundary cannot be established."""


@dataclass(frozen=True, slots=True)
class WindowsStagingLayout:
    """Private host paths prepared for one AppContainer worker run."""

    root: Path
    runtime: Path
    inputs: Path
    output: Path
    python_executable: Path | None = None

    def worker_environment(self) -> dict[str, str]:
        """Return the minimal environment required to boot the staged Windows worker."""

        if self.python_executable is None or not self.python_executable.is_file():
            raise WindowsStagingError("The isolated Python runtime has not been staged")
        system_root = os.environ.get("SYSTEMROOT")
        if not system_root or not Path(system_root).is_dir():
            raise WindowsStagingError("The Windows system root is not available")
        return {
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "PATH": os.pathsep.join((str(self.runtime), str(self.runtime / "DLLs"))),
            "PYTHONHOME": str(self.runtime),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "VOXRIGOR_WORKER_INPUTS_DIR": str(self.inputs),
            "VOXRIGOR_WORKER_OUTPUT_DIR": str(self.output),
        }


class WindowsAppContainerAcl:
    """Apply protected NTFS DACLs for the current user and one AppContainer SID."""

    def __init__(self, profile: Any) -> None:
        if os.name != "nt":
            raise WindowsStagingError("Windows AppContainer ACLs are available only on Windows")
        self._profile = profile
        self._advapi32 = profile._advapi32
        self._kernel32 = profile._kernel32
        self._configure_apis()

    def _configure_apis(self) -> None:
        signatures = (
            (
                self._advapi32,
                "ConvertSidToStringSidW",
                [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.c_int,
            ),
            (
                self._advapi32,
                "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                [
                    ctypes.c_wchar_p,
                    ctypes.c_uint32,
                    ctypes.POINTER(ctypes.c_void_p),
                    ctypes.POINTER(ctypes.c_uint32),
                ],
                ctypes.c_int,
            ),
            (
                self._advapi32,
                "SetFileSecurityW",
                [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p],
                ctypes.c_int,
            ),
            (
                self._kernel32,
                "LocalFree",
                [ctypes.c_void_p],
                ctypes.c_void_p,
            ),
        )
        for library, name, arguments, result in signatures:
            function = getattr(library, name)
            if hasattr(function, "argtypes"):
                function.argtypes = arguments
                function.restype = result

    def _last_error(self, operation: str) -> WindowsStagingError:
        get_last_error = cast(Any, getattr(ctypes, "get_last_error", lambda: 0))
        return WindowsStagingError(f"{operation} failed (Win32 error {get_last_error()})")

    def appcontainer_sid_string(self) -> str:
        """Return the canonical string representation of the profile package SID."""

        output = ctypes.c_void_p()
        if not self._advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(self._profile.sid),
            ctypes.byref(output),
        ):
            raise self._last_error("ConvertSidToStringSidW(AppContainer)")
        if not output.value:
            raise WindowsStagingError("ConvertSidToStringSidW returned a null SID string")
        try:
            return ctypes.wstring_at(output.value)
        finally:
            if self._kernel32.LocalFree(output):
                raise self._last_error("LocalFree(AppContainer SID string)")

    def security_descriptor_sddl(
        self,
        access: Literal["traverse", "read_execute", "modify"],
        *,
        inherit: bool = False,
    ) -> str:
        """Build a protected DACL with user/SYSTEM access and one package-SID grant.

        The current user remains the trusted host principal. The AppContainer
        package SID receives only the requested per-directory access. AppContainer
        access checks intersect the user and package identities, so neither ACE
        by itself grants the worker access.
        """

        if access not in {"traverse", "read_execute", "modify"}:
            raise ValueError("Unknown AppContainer filesystem access level")
        sid = self.appcontainer_sid_string()
        inheritance = "OICI" if inherit else ""
        if access == "traverse":
            package_rights = "GX"
            inheritance = ""
        elif access == "read_execute":
            package_rights = _READ_EXECUTE_MASK
        else:
            package_rights = _MODIFY_MASK

        trusted = "".join(f"(A;{inheritance};FA;;;{principal})" for principal in ("SY", "BA", "OW"))
        package = f"(A;{inheritance};{package_rights};;;{sid})"
        return f"D:P{trusted}{package}"

    def _set_path_sddl(self, path: Path, sddl: str) -> None:
        descriptor = ctypes.c_void_p()
        descriptor_size = ctypes.c_uint32()
        if not self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl,
            1,
            ctypes.byref(descriptor),
            ctypes.byref(descriptor_size),
        ):
            raise self._last_error("ConvertStringSecurityDescriptorToSecurityDescriptorW")
        try:
            security_information = (
                _ACL_DACL_SECURITY_INFORMATION | _ACL_PROTECTED_DACL_SECURITY_INFORMATION
            )
            if not self._advapi32.SetFileSecurityW(
                str(path),
                security_information,
                descriptor,
            ):
                raise self._last_error(f"SetFileSecurityW({path.name})")
        finally:
            if descriptor.value and self._kernel32.LocalFree(descriptor):
                raise self._last_error("LocalFree(file security descriptor)")

    @staticmethod
    def _assert_plain_path(path: Path, *, directory: bool) -> None:
        try:
            metadata = path.lstat()
        except OSError as exc:
            raise WindowsStagingError("Could not inspect a staging path") from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        if (
            stat.S_ISLNK(metadata.st_mode)
            or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
            or (directory and not stat.S_ISDIR(metadata.st_mode))
            or (not directory and not stat.S_ISREG(metadata.st_mode))
        ):
            raise WindowsStagingError(
                "Staging paths must be ordinary files/directories, not reparse points"
            )

    def apply_directory(
        self,
        path: Path,
        access: Literal["traverse", "read_execute", "modify"],
        *,
        inherit: bool = False,
    ) -> None:
        """Set a protected DACL on one existing directory."""

        selected = Path(path)
        if not selected.is_absolute():
            raise ValueError("staging directory paths must be absolute")
        self._assert_plain_path(selected, directory=True)
        self._set_path_sddl(
            selected,
            self.security_descriptor_sddl(access, inherit=inherit),
        )

    def apply_file_read_execute(self, path: Path) -> None:
        """Set a protected read/execute DACL on one staged regular file."""

        selected = Path(path)
        if not selected.is_absolute():
            raise ValueError("staged file paths must be absolute")
        self._assert_plain_path(selected, directory=False)
        self._set_path_sddl(
            selected,
            self.security_descriptor_sddl("read_execute"),
        )


class WindowsAppContainerStaging:
    """Create a per-profile staging root with explicit runtime/input/output ACLs."""

    def __init__(self, profile: Any) -> None:
        if os.name != "nt":
            raise WindowsStagingError("Windows AppContainer staging is available only on Windows")
        self.profile = profile
        self.acl = WindowsAppContainerAcl(profile)
        profile_data = Path(profile.local_data_folder())
        if not profile_data.is_absolute():
            raise WindowsStagingError("The OS-resolved AppContainer profile path is not absolute")
        try:
            profile_data.mkdir(parents=True, exist_ok=True)
            self.acl._assert_plain_path(profile_data, directory=True)
            self.acl.apply_directory(profile_data, "traverse")
            self.temp_directory = profile_data / "Temp"
            self.temp_directory.mkdir(exist_ok=True)
        except OSError as exc:
            raise WindowsStagingError(
                "Could not prepare the OS-resolved AppContainer profile and temp directories"
            ) from exc
        self.acl.apply_directory(self.temp_directory, "modify", inherit=True)

        root = Path(tempfile.mkdtemp(prefix=f"VoxRigor-{uuid4().hex[:12]}-", dir=profile_data))
        self.root = root
        self.runtime = root / "runtime"
        self.inputs = root / "inputs"
        self.output = root / "output"
        self.python_executable: Path | None = None
        self._closed = False

        try:
            # The worker may traverse the private root to reach known children,
            # but it cannot list the root or access arbitrary sibling paths.
            self.acl.apply_directory(self.root, "traverse")
            for directory in (self.runtime, self.inputs, self.output):
                directory.mkdir()
            self.acl.apply_directory(self.runtime, "read_execute", inherit=True)
            self.acl.apply_directory(self.inputs, "read_execute", inherit=True)
            self.acl.apply_directory(self.output, "modify", inherit=True)
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise

    @property
    def layout(self) -> WindowsStagingLayout:
        """Return the staged directories without exposing a mutable broker object."""

        return WindowsStagingLayout(
            root=self.root,
            runtime=self.runtime,
            inputs=self.inputs,
            output=self.output,
            python_executable=self.python_executable,
        )

    @staticmethod
    def _copy_regular_file(source: Path, destination: Path) -> None:
        try:
            metadata = source.lstat()
        except OSError as exc:
            raise WindowsStagingError("A runtime/input source file is unavailable") from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or stat.S_ISLNK(metadata.st_mode)
            or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise WindowsStagingError("Runtime and input staging reject links and reparse points")
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with source.open("rb") as input_stream, destination.open("xb") as output_stream:
                shutil.copyfileobj(input_stream, output_stream, length=1024 * 1024)
        except OSError as exc:
            raise WindowsStagingError("Could not copy a runtime/input file into staging") from exc

    @staticmethod
    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    @classmethod
    def _copy_tree_without_links(cls, source: Path, destination: Path) -> None:
        """Copy a tree without following symlinks, junctions or other reparse points."""

        source = Path(source)
        cls._assert_source_directory(source)
        destination.mkdir(parents=True, exist_ok=True)
        for current_root, directory_names, file_names in os.walk(
            source, topdown=True, followlinks=False
        ):
            current = Path(current_root)
            relative = current.relative_to(source)
            target_root = destination / relative
            target_root.mkdir(parents=True, exist_ok=True)

            selected_directories: list[str] = []
            for name in directory_names:
                if name == "__pycache__":
                    continue
                source_directory = current / name
                cls._assert_source_directory(source_directory)
                selected_directories.append(name)
            directory_names[:] = selected_directories

            for name in file_names:
                if (
                    name.endswith((".pyc", ".pyo", ".pth", ".egg-link"))
                    or name == "direct_url.json"
                    or name.startswith("__editable__")
                ):
                    continue
                source_file = current / name
                try:
                    metadata = source_file.lstat()
                except OSError as exc:
                    raise WindowsStagingError("Could not inspect a runtime source file") from exc
                attributes = getattr(metadata, "st_file_attributes", 0)
                if (
                    not stat.S_ISREG(metadata.st_mode)
                    or stat.S_ISLNK(metadata.st_mode)
                    or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    raise WindowsStagingError(
                        "Runtime staging rejects symlinks and Windows reparse-point files"
                    )
                destination_file = target_root / name
                if destination_file.exists():
                    existing = destination_file.lstat()
                    existing_attributes = getattr(existing, "st_file_attributes", 0)
                    if (
                        not stat.S_ISREG(existing.st_mode)
                        or stat.S_ISLNK(existing.st_mode)
                        or existing_attributes & _FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        raise WindowsStagingError(
                            "A runtime staging destination contains a non-regular path"
                        )
                    if cls._sha256_file(source_file) != cls._sha256_file(destination_file):
                        raise WindowsStagingError(
                            "Runtime staging found conflicting files from installed distributions"
                        )
                else:
                    cls._copy_regular_file(source_file, destination_file)

    @staticmethod
    def _assert_source_directory(path: Path) -> None:
        try:
            metadata = path.lstat()
        except OSError as exc:
            raise WindowsStagingError("A runtime source directory is unavailable") from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or stat.S_ISLNK(metadata.st_mode)
            or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise WindowsStagingError(
                "Runtime staging rejects symlink/junction directories and reparse points"
            )

    @staticmethod
    def _copy_package_source(module_name: str, destination: Path) -> None:
        """Copy a plugin's top-level import package without importing its code."""

        if not module_name or any(not part.isidentifier() for part in module_name.split(".")):
            raise WindowsStagingError("The selected plugin entry-point module is invalid")
        top_level = module_name.split(".", 1)[0]
        copied = False
        for raw_root in sys.path:
            root = Path(raw_root or os.getcwd())
            if not root.is_absolute():
                root = root.resolve()
            package = root / top_level
            module_file = root / f"{top_level}.py"
            if package.is_dir():
                WindowsAppContainerStaging._copy_tree_without_links(
                    package,
                    destination / top_level,
                )
                copied = True
            elif module_file.is_file():
                WindowsAppContainerStaging._copy_regular_file(
                    module_file,
                    destination / module_file.name,
                )
                copied = True
        if not copied:
            raise WindowsStagingError(
                f"Could not locate installed source for plugin module {top_level!r} without importing it"
            )

    @staticmethod
    def _distribution_name(distribution: Distribution) -> str:
        try:
            name = distribution.metadata["Name"]
        except KeyError as exc:
            raise WindowsStagingError(
                "An installed distribution has no valid Name metadata"
            ) from exc
        if not name:
            raise WindowsStagingError("An installed distribution has no valid Name metadata")
        return canonicalize_name(name)

    @classmethod
    def _installed_distribution_index(
        cls,
        site_package_roots: tuple[Path, ...],
    ) -> dict[str, list[Distribution]]:
        """Index only distributions visible in the interpreter's managed site-packages roots."""

        try:
            installed = importlib.metadata.distributions(
                path=[str(root) for root in site_package_roots]
            )
            index: dict[str, list[Distribution]] = {}
            for distribution in installed:
                name = cls._distribution_name(distribution)
                index.setdefault(name, []).append(distribution)
        except (OSError, ValueError) as exc:
            raise WindowsStagingError(
                "Could not enumerate installed Python distribution metadata"
            ) from exc
        return index

    @classmethod
    def _one_installed_distribution(
        cls,
        index: dict[str, list[Distribution]],
        name: str,
    ) -> Distribution:
        normalized = canonicalize_name(name)
        matches = index.get(normalized, [])
        if len(matches) != 1:
            raise WindowsStagingError(
                f"Expected exactly one installed distribution for {normalized!r}; "
                f"found {len(matches)}"
            )
        return matches[0]

    @classmethod
    def _resolve_distribution_closure(
        cls,
        plugin_id: str,
        site_package_roots: tuple[Path, ...],
    ) -> tuple[EntryPoint, tuple[Distribution, ...]]:
        """Resolve the selected plugin and VoxRigor runtime dependencies from installed metadata.

        Requirements are evaluated for the current Windows/Python environment.
        Extras requested on the plugin entry point are included recursively.
        Direct-URL requirements and ambiguous/missing distributions fail closed.
        """

        index = cls._installed_distribution_index(site_package_roots)
        entry_points: list[tuple[Distribution, EntryPoint]] = []
        for distributions_for_name in index.values():
            for distribution in distributions_for_name:
                for entry_point in distribution.entry_points:
                    if (
                        entry_point.group == _PLUGIN_ENTRY_POINT_GROUP
                        and entry_point.name == plugin_id
                    ):
                        entry_points.append((distribution, entry_point))
        if len(entry_points) != 1:
            raise WindowsStagingError(
                "The selected plugin must have exactly one installed distribution entry point"
            )
        plugin_distribution, plugin_entry_point = entry_points[0]
        core_distribution = cls._one_installed_distribution(index, "voxrigor")

        selected: dict[str, tuple[Distribution, set[str]]] = {}
        pending: list[str] = []

        def enqueue(distribution: Distribution, extras: Iterable[str]) -> None:
            name = cls._distribution_name(distribution)
            requested = set(extras)
            current = selected.get(name)
            if current is None:
                selected[name] = (distribution, requested)
                pending.append(name)
                return
            current_extras = current[1]
            new_extras = requested - current_extras
            if new_extras:
                current_extras.update(new_extras)
                pending.append(name)

        enqueue(core_distribution, ())
        enqueue(plugin_distribution, plugin_entry_point.extras)
        processed_extras: dict[str, set[str]] = {}
        marker_environment: dict[str, str] = {
            key: str(value) for key, value in default_environment().items()
        }

        while pending:
            name = pending.pop(0)
            distribution, requested_extras = selected[name]
            previously_processed = processed_extras.get(name)
            if previously_processed is not None and requested_extras <= previously_processed:
                continue
            processed_extras.setdefault(name, set()).update(requested_extras)

            try:
                requirements = distribution.requires or ()
                Version(distribution.version)
            except InvalidVersion as exc:
                raise WindowsStagingError(
                    f"Distribution {name!r} has an invalid installed version"
                ) from exc

            extras_to_evaluate = requested_extras or {""}
            for raw_requirement in requirements:
                try:
                    requirement = Requirement(raw_requirement)
                except InvalidRequirement as exc:
                    raise WindowsStagingError(
                        f"Distribution {name!r} contains invalid Requires-Dist metadata"
                    ) from exc
                if requirement.url is not None:
                    raise WindowsStagingError(
                        f"Direct-URL dependency {requirement.name!r} is not accepted "
                        "for the staged Windows runtime"
                    )

                if requirement.marker is not None and not any(
                    requirement.marker.evaluate({**marker_environment, "extra": selected_extra})
                    for selected_extra in extras_to_evaluate
                ):
                    continue

                dependency = cls._one_installed_distribution(index, requirement.name)
                try:
                    dependency_version = Version(dependency.version)
                except InvalidVersion as exc:
                    raise WindowsStagingError(
                        f"Dependency {requirement.name!r} has an invalid installed version"
                    ) from exc
                if not requirement.specifier.contains(dependency_version):
                    raise WindowsStagingError(
                        f"Installed dependency {requirement.name!r} version "
                        f"{dependency_version} does not satisfy {requirement.specifier}"
                    )
                enqueue(dependency, requirement.extras)

        ordered_names = sorted(selected)
        return (
            plugin_entry_point,
            tuple(selected[name][0] for name in ordered_names),
        )

    @classmethod
    def _copy_distribution_files(
        cls,
        distribution: Distribution,
        destination: Path,
        site_package_roots: tuple[Path, ...],
        *,
        allow_external_files: bool = False,
    ) -> int:
        """Copy one distribution's RECORD-listed files without following links or host paths."""

        package_files = distribution.files
        name = cls._distribution_name(distribution)
        if package_files is None:
            raise WindowsStagingError(
                f"Distribution {name!r} has no installed file manifest; refusing broad copy"
            )
        copied = 0
        resolved_roots = tuple(root.resolve() for root in site_package_roots)
        for package_file in package_files:
            relative_text = str(package_file)
            relative = PurePosixPath(relative_text)
            if (
                not relative_text
                or relative.is_absolute()
                or "\\" in relative_text
                or relative.as_posix() != relative_text
                or any(part in {"", ".", ".."} for part in relative.parts)
            ):
                raise WindowsStagingError(
                    f"Distribution {name!r} contains an unsafe installed file path"
                )
            if (
                "__pycache__" in relative.parts
                or relative.name.endswith((".pyc", ".pyo", ".pth", ".egg-link"))
                or relative.name == "direct_url.json"
                or relative.name.startswith("__editable__")
            ):
                continue

            source = Path(str(distribution.locate_file(package_file)))
            try:
                metadata = source.lstat()
                resolved_source = source.resolve(strict=True)
            except OSError as exc:
                raise WindowsStagingError(
                    f"An installed file listed by distribution {name!r} is unavailable"
                ) from exc
            attributes = getattr(metadata, "st_file_attributes", 0)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or stat.S_ISLNK(metadata.st_mode)
                or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise WindowsStagingError(
                    f"Distribution {name!r} contains a non-regular or reparse-point file"
                )

            matching_roots = [
                root for root in resolved_roots if resolved_source.is_relative_to(root)
            ]
            if not matching_roots:
                if allow_external_files:
                    continue
                raise WindowsStagingError(
                    f"Dependency {name!r} resolves files outside managed site-packages"
                )
            site_root = max(matching_roots, key=lambda item: len(str(item)))
            relative_to_site = resolved_source.relative_to(site_root)
            target = destination / relative_to_site
            cls._copy_regular_file(source, target)
            copied += 1

        return copied

    @classmethod
    def _rewrite_distribution_record(
        cls,
        distribution: Distribution,
        destination: Path,
        site_package_roots: tuple[Path, ...],
    ) -> None:
        """Rewrite RECORD so it describes only staged files and their staged bytes."""

        package_files = distribution.files
        name = cls._distribution_name(distribution)
        if package_files is None:
            raise WindowsStagingError(f"Distribution {name!r} has no installed file manifest")
        record_path: Path | None = None
        for package_file in package_files:
            relative = PurePosixPath(str(package_file))
            if relative.name == "RECORD" and relative.parent.suffix == ".dist-info":
                source_record = Path(str(distribution.locate_file(package_file)))
                resolved = source_record.resolve(strict=True)
                matching_roots = [
                    root.resolve()
                    for root in site_package_roots
                    if resolved.is_relative_to(root.resolve())
                ]
                if matching_roots:
                    root = max(matching_roots, key=lambda item: len(str(item)))
                    record_path = destination / resolved.relative_to(root)
                    break
        if record_path is None or not record_path.is_file():
            raise WindowsStagingError(f"Distribution {name!r} has no staged RECORD file")

        try:
            with record_path.open("r", encoding="utf-8", newline="") as stream:
                rows = list(csv.reader(stream))
        except (OSError, UnicodeError, csv.Error) as exc:
            raise WindowsStagingError(
                f"Could not read staged RECORD for distribution {name!r}"
            ) from exc

        rewritten: dict[str, tuple[str, str]] = {}
        for row in rows:
            if not row:
                continue
            relative_text = row[0]
            relative = PurePosixPath(relative_text)
            if (
                not relative_text
                or relative.is_absolute()
                or "\\" in relative_text
                or relative.as_posix() != relative_text
                or any(part in {"", ".", ".."} for part in relative.parts)
            ):
                raise WindowsStagingError(f"Distribution {name!r} has an unsafe path in RECORD")
            staged_file = destination / Path(*relative.parts)
            if not staged_file.is_file() or staged_file.is_symlink():
                continue
            if staged_file == record_path:
                rewritten[relative_text] = ("", "")
                continue
            file_digest = hashlib.sha256(staged_file.read_bytes()).digest()
            encoded = base64.urlsafe_b64encode(file_digest).rstrip(b"=").decode("ascii")
            rewritten[relative_text] = (f"sha256={encoded}", str(staged_file.stat().st_size))

        record_relative = record_path.relative_to(destination).as_posix()
        rewritten[record_relative] = ("", "")
        try:
            with record_path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                for relative_text in sorted(rewritten):
                    digest_text, size = rewritten[relative_text]
                    writer.writerow((relative_text, digest_text, size))
        except OSError as exc:
            raise WindowsStagingError(
                f"Could not rewrite staged RECORD for distribution {name!r}"
            ) from exc

    @staticmethod
    def _module_is_staged(module_name: str, site_packages: Path) -> bool:
        if not module_name or any(not part.isidentifier() for part in module_name.split(".")):
            return False
        module_path = site_packages.joinpath(*module_name.split("."))
        return module_path.with_suffix(".py").is_file() or (module_path / "__init__.py").is_file()

    def stage_python_runtime(self, plugin_id: str) -> Path:
        """Stage a minimal RECORD/metadata dependency closure and the selected plugin module.

        The selected plugin is discovered from distribution metadata without
        importing it in the host. Only VoxRigor, that plugin distribution and
        recursively required runtime dependencies are copied. Editable source
        is accepted only for VoxRigor itself and the selected plugin module;
        unrelated host paths and editable dependencies are rejected.
        """

        if self._closed:
            raise WindowsStagingError("The AppContainer staging layout is closed")
        base_prefix = Path(sys.base_prefix)
        self._assert_source_directory(base_prefix)

        python_executable = base_prefix / "python.exe"
        if not python_executable.is_file():
            raise WindowsStagingError("The base Python installation has no python.exe")
        self._copy_regular_file(python_executable, self.runtime / "python.exe")

        for candidate in sorted(base_prefix.glob("python*.dll")) + sorted(
            base_prefix.glob("vcruntime*.dll")
        ):
            if candidate.is_file():
                self._copy_regular_file(candidate, self.runtime / candidate.name)

        for directory_name in ("DLLs", "Lib"):
            source = base_prefix / directory_name
            if source.is_dir():
                destination = self.runtime / directory_name
                if directory_name == "Lib":
                    destination.mkdir(parents=True, exist_ok=True)
                    for child in source.iterdir():
                        if child.name == "site-packages":
                            continue
                        target = destination / child.name
                        if child.is_dir():
                            self._copy_tree_without_links(child, target)
                        elif child.is_file() and child.suffix.lower() not in {
                            ".pyc",
                            ".pyo",
                            ".pth",
                        }:
                            self._copy_regular_file(child, target)
                else:
                    self._copy_tree_without_links(source, destination)

        site_package_roots = tuple(
            sorted(
                {
                    Path(candidate).resolve()
                    for candidate in site.getsitepackages()
                    if isinstance(candidate, str) and Path(candidate).is_dir()
                },
                key=str,
            )
        )
        if not site_package_roots:
            raise WindowsStagingError("No managed Python site-packages directory was found")

        staged_site_packages = self.runtime / "Lib" / "site-packages"
        staged_site_packages.mkdir(parents=True, exist_ok=True)
        entry_point, closure = self._resolve_distribution_closure(
            plugin_id,
            site_package_roots,
        )
        for distribution in closure:
            allow_external = self._distribution_name(distribution) == "voxrigor"
            self._copy_distribution_files(
                distribution,
                staged_site_packages,
                site_package_roots,
                allow_external_files=allow_external,
            )

        # Editable VoxRigor installs may not list source files in RECORD. Always
        # copy the trusted in-tree framework source; matching installed files
        # must be byte-identical or staging fails closed.
        core_source = Path(__file__).resolve().parents[1]
        self._copy_tree_without_links(core_source, staged_site_packages / "voxrigor")

        # Plugin code must be present in its selected distribution's installed
        # RECORD manifest. Do not search arbitrary host sys.path entries for it.
        if not self._module_is_staged(entry_point.module, staged_site_packages):
            raise WindowsStagingError(
                "The selected plugin module is absent from its installed distribution files"
            )

        # Keep distribution metadata for the closure, but expose only the selected
        # plugin in VoxRigor's plugin entry-point group.
        selected_entry_points = 0
        for entry_file in staged_site_packages.rglob("entry_points.txt"):
            parser = _CaseSensitiveConfigParser(interpolation=None)
            try:
                parser.read(entry_file, encoding="utf-8")
            except (OSError, configparser.Error) as exc:
                raise WindowsStagingError("Could not read installed entry-point metadata") from exc
            if not parser.has_section(_PLUGIN_ENTRY_POINT_GROUP):
                continue
            selected = parser.get(_PLUGIN_ENTRY_POINT_GROUP, plugin_id, fallback=None)
            parser.remove_section(_PLUGIN_ENTRY_POINT_GROUP)
            if selected is not None:
                parser.add_section(_PLUGIN_ENTRY_POINT_GROUP)
                parser.set(_PLUGIN_ENTRY_POINT_GROUP, plugin_id, selected)
                selected_entry_points += 1
            with entry_file.open("w", encoding="utf-8", newline="\n") as stream:
                parser.write(stream)
        if selected_entry_points != 1:
            raise WindowsStagingError(
                "The staged runtime does not contain exactly one selected plugin entry point"
            )

        for distribution in closure:
            self._rewrite_distribution_record(
                distribution,
                staged_site_packages,
                site_package_roots,
            )

        self.acl.apply_directory(self.runtime, "read_execute", inherit=True)
        self.acl.apply_directory(staged_site_packages, "read_execute", inherit=True)
        self.python_executable = self.runtime / "python.exe"
        return self.python_executable

    def stage_inputs(
        self,
        items: Iterable[tuple[StagedInputReference, Path]],
    ) -> tuple[Path, ...]:
        """Copy host inputs by opaque ID, verifying size/digest and preserving read-only ACLs."""

        if self._closed:
            raise WindowsStagingError("The AppContainer staging layout is closed")
        references: set[str] = set()
        staged: list[Path] = []
        for reference, source_path in items:
            if reference.input_id in references:
                raise WindowsStagingError("Staged input IDs must be unique")
            references.add(reference.input_id)
            source = Path(source_path)
            if not source.is_absolute():
                raise WindowsStagingError("Staged input source paths must be absolute")
            destination = self.inputs / reference.input_id
            digest = hashlib.sha256()
            copied = 0
            try:
                metadata = source.lstat()
                attributes = getattr(metadata, "st_file_attributes", 0)
                if (
                    not stat.S_ISREG(metadata.st_mode)
                    or stat.S_ISLNK(metadata.st_mode)
                    or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    raise WindowsStagingError("Staged input must be a regular non-reparse file")
                with source.open("rb") as input_stream, destination.open("xb") as output_stream:
                    while block := input_stream.read(1024 * 1024):
                        copied += len(block)
                        if copied > reference.size_bytes:
                            raise WindowsStagingError("Staged input exceeded its declared size")
                        digest.update(block)
                        output_stream.write(block)
            except WindowsStagingError:
                destination.unlink(missing_ok=True)
                raise
            except OSError as exc:
                destination.unlink(missing_ok=True)
                raise WindowsStagingError("Could not copy a declared staged input") from exc
            if copied != reference.size_bytes or digest.hexdigest() != reference.sha256:
                destination.unlink(missing_ok=True)
                raise WindowsStagingError(
                    "Staged input did not match its declared size and SHA-256"
                )
            try:
                self.acl.apply_file_read_execute(destination)
            except BaseException:
                destination.unlink(missing_ok=True)
                raise
            staged.append(destination)
        return tuple(staged)

    def verify_directory_acl(
        self,
        path: Path,
        access: Literal["traverse", "read_execute", "modify"],
        *,
        inherit: bool = False,
    ) -> None:
        """Reapply the intended protected DACL before a worker is launched."""

        if self._closed:
            raise WindowsStagingError("The AppContainer staging layout is closed")
        self.acl.apply_directory(path, access, inherit=inherit)

    def close(self) -> None:
        """Remove the per-run stage after the worker Job Object has been closed."""

        if self._closed:
            return
        try:
            shutil.rmtree(self.root)
        except OSError as exc:
            raise WindowsStagingError(
                "Could not remove the Windows worker staging directory"
            ) from exc
        self._closed = True

    def __enter__(self) -> WindowsAppContainerStaging:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
