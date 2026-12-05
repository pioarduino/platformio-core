# Copyright (c) 2014-present PlatformIO <contact@platformio.org>
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from importlib.metadata import PackageNotFoundError, distribution
from importlib.metadata import version as get_dist_version

import click

from platformio import VERSION, __version__, app, exception
from platformio.dependencies import get_pip_dependencies
from platformio.http import fetch_remote_content
from platformio.package.manager.core import update_core_packages
from platformio.proc import get_pythonexe_path

PYPI_JSON_URL = "https://pypi.org/pypi/pioarduino/json"
DEVELOP_ZIP_URL = "https://github.com/pioarduino/platformio-core/archive/pioarduino.zip"
DEVELOP_INIT_SCRIPT_URL = (
    "https://raw.githubusercontent.com/pioarduino/platformio-core"
    "/pioarduino/platformio/__init__.py"
)


@click.command("upgrade", short_help="Upgrade PlatformIO Core to the latest version")
@click.option("--dev", is_flag=True, help="Use development branch")
@click.option("--only-dependencies", is_flag=True)
@click.option("--verbose", "-v", is_flag=True)
def cli(dev, only_dependencies, verbose):
    if only_dependencies:
        return upgrade_pip_dependencies(verbose)

    update_core_packages()

    stock_platformio_installed = is_stock_platformio_installed()
    if not dev and __version__ == get_latest_version():
        if not stock_platformio_installed:
            return click.secho(
                "You're up-to-date!\nPlatformIO %s is currently the "
                "newest version available." % __version__,
                fg="green",
            )
        click.secho("Stock PlatformIO installation detected. Repairing...", fg="yellow")

    click.secho("Please wait while upgrading PlatformIO Core ...", fg="yellow")

    python_exe = get_pythonexe_path()
    to_develop = dev or any(
        isinstance(part, str) and not re.fullmatch(r"post\d+", part)
        for part in VERSION[3:]
    )
    pkg_spec = DEVELOP_ZIP_URL if to_develop else "pioarduino"

    try:
        if stock_platformio_installed:
            install_pioarduino_core(pkg_spec, python_exe, verbose)
        else:
            # PIO Core
            subprocess.run(
                [python_exe, "-m", "pip", "install", "--upgrade", pkg_spec],
                check=True,
                stdout=subprocess.PIPE if not verbose else None,
            )

        # PyPI dependencies
        subprocess.run(
            [python_exe, "-m", "platformio", "upgrade", "--only-dependencies"],
            check=False,
            stdout=subprocess.PIPE,
        )

        # Check version
        output = subprocess.run(
            [python_exe, "-m", "platformio", "--version"],
            check=True,
            stdout=subprocess.PIPE,
        ).stdout.decode()
        assert "version" in output
        actual_version = output.split("version", 1)[1].strip()
        click.secho(
            "PlatformIO has been successfully upgraded to %s" % actual_version,
            fg="green",
        )
        click.echo("Release notes: ", nl=False)
        click.secho("https://github.com/pioarduino/platformio-core/releases", fg="cyan")
        if app.get_session_var("caller_id"):
            click.secho(
                "Warning! Please restart IDE to affect PIO Home changes", fg="yellow"
            )
    except (AssertionError, OSError, subprocess.CalledProcessError) as exc:
        click.secho(
            "\nWarning!!! Could not automatically upgrade the PlatformIO Core.",
            fg="red",
        )
        click.secho(
            "Please upgrade it manually using the following command:\n",
            fg="red",
        )
        click.secho(f'"{python_exe}" -m pip install -U {pkg_spec}\n', fg="cyan")
        raise exception.ReturnErrorCode(1) from exc

    return True


def is_stock_platformio_installed():
    # The stock `platformio` distribution shares the `platformio` package
    # directory with pioarduino and must not linger alongside it
    try:
        get_dist_version("platformio")
        return True
    except PackageNotFoundError:
        return False


def _pio_install_state():
    # Find all locations occupied by either distribution. The distributions
    # share the `platformio` package, so back up that directory as a whole in
    # addition to metadata and any recorded files outside the package root.
    paths = set()
    install_roots = []
    scripts_by_root = {}
    for name in ("platformio", "pioarduino"):
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            continue
        dist_base = os.path.normpath(str(dist.locate_file("")))
        install_roots.append(dist_base)
        scripts_by_root[dist_base] = set()
        paths.add(os.path.join(dist_base, "platformio"))

        recorded = dist.files or []
        for file in recorded:
            path = os.path.normpath(str(dist.locate_file(file)))
            if not path.startswith(dist_base + os.sep):
                # RECORD entries outside site-packages are normally the
                # distribution's generated console scripts.
                paths.add(path)
        for pattern in (
            "%s-*.dist-info" % name,
            "%s*.egg-info" % name,
        ):
            paths.update(glob.glob(os.path.join(dist_base, pattern)))

        for file in recorded:
            path = os.path.normpath(str(dist.locate_file(file)))
            if not path.startswith(dist_base + os.sep):
                scripts_by_root[dist_base].add(os.path.dirname(path))

        # If RECORD is missing or incomplete, match the install root against
        # Python's known schemes and discover active console-script folders.
        for scheme in sysconfig.get_scheme_names():
            scheme_paths = sysconfig.get_paths(scheme=scheme)
            if os.path.normcase(
                os.path.normpath(scheme_paths.get("purelib", ""))
            ) == os.path.normcase(dist_base):
                scripts_by_root[dist_base].add(scheme_paths["scripts"])
        active_script = os.path.abspath(sys.argv[0])
        if os.path.basename(active_script) in (
            "pio",
            "pio.exe",
            "platformio",
            "platformio.exe",
            "piodebuggdb",
            "piodebuggdb.exe",
        ):
            scripts_by_root[dist_base].add(os.path.dirname(active_script))
        for script_dir in scripts_by_root[dist_base]:
            for name in ("pio", "platformio", "piodebuggdb"):
                for suffix in (
                    "",
                    ".exe",
                    ".exe.manifest",
                    "-script.py",
                    "-script.pyw",
                    ".py",
                    ".pyw",
                ):
                    path = os.path.join(script_dir, name + suffix)
                    if os.path.lexists(path):
                        paths.add(path)

    # Prefer the stock distribution's location: that is the installation
    # which the repair was explicitly asked to replace.
    target_root = install_roots[0] if install_roots else sysconfig.get_path("purelib")
    script_dirs = set().union(*scripts_by_root.values()) if scripts_by_root else set()
    return list(paths), install_roots, scripts_by_root, script_dirs, target_root


def _remove_install_path(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.remove(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _remove_install_leftovers(install_roots, script_dirs, target_root):
    # Only remove files belonging to these distributions. In particular, do
    # not recursively delete package roots that were not first backed up.
    candidates = set()
    for purelib in set(install_roots) | {target_root}:
        candidates.add(os.path.join(purelib, "platformio"))
        for pattern in (
            "pioarduino-*.dist-info",
            "platformio-*.dist-info",
            "pioarduino*.egg-info",
            "platformio*.egg-info",
        ):
            candidates.update(glob.glob(os.path.join(purelib, pattern)))
    for script_dir in script_dirs:
        for name in ("pio", "platformio", "piodebuggdb"):
            for suffix in (
                "",
                ".exe",
                ".exe.manifest",
                "-script.py",
                "-script.pyw",
                ".py",
                ".pyw",
            ):
                candidates.add(os.path.join(script_dir, name + suffix))
    for path in candidates:
        if not os.path.lexists(path):
            continue
        try:
            _remove_install_path(path)
        except OSError as exc:
            click.secho(
                "Warning: could not remove leftover file %s: %s" % (path, exc),
                fg="yellow",
            )


def _restore_backups(moved):
    # Leave any backup that cannot be put back at its original path in place;
    # the caller will retain and report the temporary directory in that case.
    unrestored = []
    for path, backup_path in moved:
        if not os.path.lexists(backup_path):
            continue
        if os.path.lexists(path):
            unrestored.append((path, backup_path))
            continue
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            shutil.move(backup_path, path)
        except Exception:  # pylint: disable=broad-exception-caught
            unrestored.append((path, backup_path))
    return unrestored


def _move_target_scripts(target_root, scripts_by_root):
    # `pip --target` puts generated console scripts in target/bin (or
    # target/Scripts on Windows). Move them into the installation's normal
    # script directory so the `pio` command remains available.
    target_scripts = scripts_by_root.get(target_root, set())
    if not target_scripts:
        target_scripts = {sysconfig.get_path("scripts")}
    script_dir = sorted(target_scripts)[0]
    os.makedirs(script_dir, exist_ok=True)
    for dirname in ("bin", "Scripts"):
        source_dir = os.path.join(target_root, dirname)
        if not os.path.isdir(source_dir):
            continue
        for name in os.listdir(source_dir):
            if any(
                name == script + suffix
                for script in ("pio", "platformio", "piodebuggdb")
                for suffix in (
                    "",
                    ".exe",
                    ".exe.manifest",
                    "-script.py",
                    "-script.pyw",
                    ".py",
                    ".pyw",
                )
            ):
                shutil.move(os.path.join(source_dir, name), script_dir)
        try:
            os.rmdir(source_dir)
        except OSError:
            pass


def install_pioarduino_core(pkg_spec, python_exe, verbose):
    # Both the stock `platformio` and `pioarduino` distributions own files in
    # the shared `platformio` package directory, so they are moved aside
    # before installing: a plain `pip install --upgrade` could leave stale
    # stock files or skip the reinstall with "already satisfied". The
    # previous installation is restored if anything fails, preserving the
    # working installation.
    tmpdir = tempfile.mkdtemp(prefix="pioarduino-core-upgrade-")
    retain_tmpdir = False
    try:
        # Prepare the replacement before touching the installation
        download_dir = os.path.join(tmpdir, "download")
        os.mkdir(download_dir)
        subprocess.run(
            [
                python_exe,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "-d",
                download_dir,
                pkg_spec,
            ],
            check=True,
            stdout=subprocess.PIPE if not verbose else None,
        )
        artifact = os.path.join(download_dir, os.listdir(download_dir)[0])

        backup_dir = os.path.join(tmpdir, "backup")
        os.mkdir(backup_dir)
        (
            recorded_paths,
            install_roots,
            scripts_by_root,
            script_dirs,
            target_root,
        ) = _pio_install_state()
        install_paths = [path for path in recorded_paths if os.path.lexists(path)]
        moved = []
        install_started = False
        try:
            for index, path in enumerate(install_paths):
                backup_path = os.path.join(backup_dir, str(index))
                shutil.move(path, backup_path)
                moved.append((path, backup_path))
            install_started = True
            subprocess.run(
                [
                    python_exe,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-deps",
                    "--no-warn-script-location",
                    "--target",
                    target_root,
                    artifact,
                ],
                check=True,
                stdout=subprocess.PIPE if not verbose else None,
            )
            _move_target_scripts(target_root, scripts_by_root)
        except BaseException:  # pylint: disable=broad-exception-caught
            # Leftover cleanup only applies once installation has started;
            # before that, only the completed moves recorded in `moved` are
            # restored and untouched paths are left alone
            if install_started:
                _remove_install_leftovers(install_roots, script_dirs, target_root)
            unrestored = _restore_backups(moved)
            if unrestored:
                retain_tmpdir = True
                click.secho(
                    "Some previous installation files could not be restored. "
                    "Their backups were retained in %s" % tmpdir,
                    fg="yellow",
                )
            raise
    finally:
        if not retain_tmpdir:
            try:
                shutil.rmtree(tmpdir)
            except OSError as exc:
                click.secho(
                    "Warning: could not remove temporary upgrade files %s: %s"
                    % (tmpdir, exc),
                    fg="yellow",
                )


def upgrade_pip_dependencies(verbose):
    subprocess.run(
        [
            get_pythonexe_path(),
            "-m",
            "pip",
            "install",
            "--upgrade",
            *get_pip_dependencies(),
        ],
        check=True,
        stdout=subprocess.PIPE if not verbose else None,
    )


def get_latest_version():
    try:
        if not str(VERSION[2]).isdigit():
            try:
                return get_develop_latest_version()
            except:  # pylint: disable=bare-except
                pass
        return get_pypi_latest_version()
    except Exception as exc:
        raise exception.GetLatestVersionError() from exc


def get_develop_latest_version():
    version = None
    content = fetch_remote_content(DEVELOP_INIT_SCRIPT_URL)
    for line in content.split("\n"):
        line = line.strip()
        if not line.startswith("VERSION"):
            continue
        match = re.match(r"VERSION\s*=\s*\(([^\)]+)\)", line)
        if not match:
            continue
        version = match.group(1)
        for c in (" ", "'", '"'):
            version = version.replace(c, "")
        version = ".".join(version.split(","))
    assert version
    return version


def get_pypi_latest_version():
    content = fetch_remote_content(PYPI_JSON_URL)
    return json.loads(content)["info"]["version"]
