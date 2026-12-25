"""Host-side Windows AppContainer filesystem broker and Python runtime staging.

This module grants a single AppContainer package SID access only to its staged
runtime, declared read-only inputs and per-run output directory. It does not
claim to enforce a hard output-volume quota or an open-handle ceiling; those
controls remain mandatory blockers for enabling Windows plugin execution.
"""

from __future__ import annotations

import configparser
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
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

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
    temp: Path
    python_executable: Path | None = None

    def worker_environment(self) -> dict[str, str]:
        """Return the minimal environment required to boot the staged Windows worker."""

        if self.python_executable is None or not self.python_executable.is_file():
            raise WindowsStagingError("The isolated Python runtime has not been staged")
        try:
            root_path = self.root.resolve(strict=True)
            temp_path = self.temp.resolve(strict=True)
        except OSError as exc:
            raise WindowsStagingError(
                "The per-run temporary directory must exist inside the private staging root"
            ) from exc
        if (
            not self.temp.is_absolute()
            or temp_path == root_path
            or not temp_path.is_relative_to(root_path)
            or not temp_path.is_dir()
        ):
            raise WindowsStagingError(
                "The per-run temporary directory must exist inside the private staging root"
            )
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
            "VOXRIGOR_WORKER_TEMP_DIR": str(self.temp),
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
        except OSError as exc:
            raise WindowsStagingError(
                "Could not prepare the OS-resolved AppContainer profile directory"
            ) from exc

        root = Path(tempfile.mkdtemp(prefix=f"VoxRigor-{uuid4().hex[:12]}-", dir=profile_data))
        self.root = root
        self.runtime = root / "runtime"
        self.inputs = root / "inputs"
        self.output = root / "output"
        self.temp = root / "temp"
        self.python_executable: Path | None = None
        self._closed = False

        try:
            # The worker may traverse the private root to reach known children,
            # but it cannot list the root or access arbitrary sibling paths.
            self.acl.apply_directory(self.root, "traverse")
            for directory in (self.runtime, self.inputs, self.output, self.temp):
                directory.mkdir()
            self.acl.apply_directory(self.runtime, "read_execute", inherit=True)
            self.acl.apply_directory(self.inputs, "read_execute", inherit=True)
            self.acl.apply_directory(self.output, "modify", inherit=True)
            self.acl.apply_directory(self.temp, "modify", inherit=True)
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
            temp=self.temp,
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

    def stage_python_runtime(self, plugin_id: str) -> Path:
        """Copy a relocatable interpreter, stdlib, installed wheels and one plugin.

        The selected plugin factory is never imported in the host. Installed
        site-packages are copied without executable .pth startup hooks; the
        VoxRigor package and the selected plugin's top-level source module are
        staged explicitly.
        """

        if self._closed:
            raise WindowsStagingError("The AppContainer staging layout is closed")
        matches = [
            item
            for item in importlib.metadata.entry_points(group=_PLUGIN_ENTRY_POINT_GROUP)
            if item.name == plugin_id
        ]
        if len(matches) != 1:
            raise WindowsStagingError(
                "The selected plugin must have exactly one installed entry point"
            )
        entry_point = matches[0]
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
                    # Copy the stdlib first; installed packages are staged below
                    # from both base and virtual-environment site-packages.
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

        staged_site_packages = self.runtime / "Lib" / "site-packages"
        staged_site_packages.mkdir(parents=True, exist_ok=True)
        site_packages = {
            Path(candidate).resolve()
            for candidate in site.getsitepackages()
            if isinstance(candidate, str) and Path(candidate).is_dir()
        }
        for source in sorted(site_packages):
            self._copy_tree_without_links(source, staged_site_packages)

        # Editable installs leave an absolute host-source .pth file. It is
        # intentionally omitted; copy the trusted core package and selected
        # plugin source explicitly instead.
        core_source = Path(__file__).resolve().parents[1]
        self._copy_tree_without_links(core_source, staged_site_packages / "voxrigor")
        self._copy_package_source(entry_point.module, staged_site_packages)

        # Preserve distribution metadata but expose only the selected plugin
        # to the worker's plugin entry-point resolver.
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

        # Re-apply protected ACLs after staging, so runtime files are not made
        # writable by metadata-copy operations or inherited source permissions.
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
