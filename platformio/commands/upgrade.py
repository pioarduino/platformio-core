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
from platformio.compat import is_proxy_set
from platformio.http import fetch_remote_content
from platformio.package.manager.core import update_core_packages
from platformio.proc import get_pythonexe_path

PYPI_JSON_URL = "https://pypi.org/pypi/pioarduino/json"
DEVELOP_ZIP_URL = "https://github.com/pioarduino/platformio-core/archive/pioarduino.zip"
DEVELOP_INIT_SCRIPT_URL = (
    "https://raw.githubusercontent.com/pioarduino/platformio-core"
    "/pioarduino/platformio/__init__.py"
)
CONSOLE_SCRIPTS = ("pio", "platformio", "piodebuggdb")
CONSOLE_SCRIPT_SUFFIXES = (
    "",
    ".exe",
    ".exe.manifest",
    "-script.py",
    "-script.pyw",
    ".py",
    ".pyw",
)
CONSOLE_SCRIPT_FILENAMES = tuple(
    script + suffix for script in CONSOLE_SCRIPTS for suffix in CONSOLE_SCRIPT_SUFFIXES
)


@click.command("upgrade", short_help="Upgrade PlatformIO Core to the latest version")
@click.option("--dev", is_flag=True, help="Use development branch")
@click.option("--verbose", "-v", is_flag=True)
def cli(dev, verbose):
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
            output = install_pioarduino_core(
                pkg_spec,
                python_exe,
                verbose,
                lambda: _validate_upgrade(python_exe),
            )
        else:
            subprocess.run(
                get_pip_install_args(python_exe, pkg_spec),
                check=True,
                stdout=subprocess.PIPE if not verbose else None,
            )
            output = _validate_upgrade(python_exe)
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
        manual_args = [
            f'"{python_exe}"',
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--upgrade-strategy",
            "eager",
            pkg_spec,
        ]
        if is_proxy_set(socks=True):
            manual_args.append("requests[socks]")
        click.secho(" ".join(manual_args) + "\n", fg="cyan")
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


def _console_script_paths(script_dir):
    return (
        os.path.join(script_dir, name + suffix)
        for name in CONSOLE_SCRIPTS
        for suffix in CONSOLE_SCRIPT_SUFFIXES
    )


def _script_uses_current_python(path):
    try:
        with open(path, "rb") as script:
            shebang = script.readline().decode(errors="replace").strip()
    except OSError:
        return False
    return shebang.startswith("#!") and os.path.normcase(
        os.path.abspath(shebang[2:].strip())
    ) == os.path.normcase(os.path.abspath(sys.executable))


def _distribution_script_dirs(dist, dist_base, recorded):
    script_dirs = set()
    for file in recorded:
        path = os.path.normpath(str(dist.locate_file(file)))
        if not path.startswith(dist_base + os.sep):
            script_dirs.add(os.path.dirname(path))

    # If RECORD is missing or incomplete, use matching Python schemes and the
    # active console script to find the script directory.
    for scheme in sysconfig.get_scheme_names():
        scheme_paths = sysconfig.get_paths(scheme=scheme)
        if os.path.normcase(
            os.path.normpath(scheme_paths.get("purelib", ""))
        ) == os.path.normcase(dist_base):
            script_dirs.add(scheme_paths["scripts"])
    active_script = os.path.abspath(sys.argv[0])
    if os.path.basename(active_script) in CONSOLE_SCRIPTS + tuple(
        script + ".exe" for script in CONSOLE_SCRIPTS
    ):
        script_dirs.add(os.path.dirname(active_script))
    if not recorded:
        for script_dir in os.environ.get("PATH", "").split(os.pathsep):
            if script_dir and any(
                _script_uses_current_python(path)
                for path in _console_script_paths(script_dir)
            ):
                script_dirs.add(os.path.normpath(script_dir))
    return script_dirs


def _distribution_install_paths(name):
    try:
        dist = distribution(name)
    except PackageNotFoundError:
        return None

    dist_base = os.path.normpath(str(dist.locate_file("")))
    recorded = dist.files or []
    paths = {os.path.join(dist_base, "platformio")}
    for file in recorded:
        path = os.path.normpath(str(dist.locate_file(file)))
        if not path.startswith(dist_base + os.sep):
            # RECORD entries outside site-packages are normally generated
            # console scripts.
            paths.add(path)
    for pattern in ("%s-*.dist-info" % name, "%s*.egg-info" % name):
        paths.update(glob.glob(os.path.join(dist_base, pattern)))

    script_dirs = _distribution_script_dirs(dist, dist_base, recorded)
    for script_dir in script_dirs:
        paths.update(
            path for path in _console_script_paths(script_dir) if os.path.lexists(path)
        )
    return dist_base, paths, script_dirs


def _preferred_script_dir(script_dirs):
    if not script_dirs:
        return None
    active_script = os.path.abspath(sys.argv[0])
    active_dir = os.path.dirname(active_script)
    if os.path.basename(active_script) in CONSOLE_SCRIPT_FILENAMES:
        if active_dir in script_dirs:
            return active_dir
    for script_dir in sorted(script_dirs):
        if any(
            os.path.lexists(os.path.join(script_dir, script))
            for script in CONSOLE_SCRIPTS
        ):
            return script_dir
    return sorted(script_dirs)[0]


def _pio_install_state():
    # The distributions share the `platformio` package. Back up that whole
    # directory as well as metadata and recorded files outside the package.
    paths = set()
    install_roots = []
    scripts_by_root = {}
    target_script_dir = None
    for name in ("platformio", "pioarduino"):
        distribution_paths = _distribution_install_paths(name)
        if not distribution_paths:
            continue
        dist_base, dist_paths, script_dirs = distribution_paths
        install_roots.append(dist_base)
        paths.update(dist_paths)
        scripts_by_root.setdefault(dist_base, set()).update(script_dirs)
        if target_script_dir is None:
            target_script_dir = _preferred_script_dir(script_dirs)

    # Prefer the stock distribution's location, which is the installation
    # the repair was explicitly asked to replace.
    target_root = install_roots[0] if install_roots else sysconfig.get_path("purelib")
    if target_script_dir is None:
        target_script_dir = sysconfig.get_path("scripts")
    script_dirs = set().union(*scripts_by_root.values()) if scripts_by_root else set()
    script_dirs.add(target_script_dir)
    paths.update(
        path
        for path in _console_script_paths(target_script_dir)
        if os.path.lexists(path)
    )
    return (
        list(paths),
        install_roots,
        scripts_by_root,
        script_dirs,
        target_root,
        target_script_dir,
    )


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
    for dirname in ("bin", "Scripts"):
        candidates.update(_console_script_paths(os.path.join(target_root, dirname)))
    for script_dir in script_dirs:
        candidates.update(_console_script_paths(script_dir))
    for path in candidates:
        if not os.path.lexists(path):
            continue
        try:
            _remove_install_path(path)
        except OSError as exc:
            _warn_rollback(
                "Warning: could not remove leftover file %s: %s" % (path, exc)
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


def _warn_rollback(message):
    try:
        click.secho(message, fg="yellow")
    except Exception:  # pylint: disable=broad-exception-caught
        # A closed or broken output stream must not interrupt file recovery.
        pass


def _distribution_name_from_info(path):
    metadata_path = os.path.join(path, "METADATA")
    try:
        with open(metadata_path, encoding="utf8") as metadata:
            for line in metadata:
                if line.lower().startswith("name:"):
                    return re.sub(r"[-_.]+", "-", line.split(":", 1)[1].strip()).lower()
    except (OSError, UnicodeError):
        pass

    # Older or incomplete metadata may lack METADATA; infer the normalized
    # project name from the standard dist-info directory name as a fallback.
    match = re.match(r"(.+)-\d.*\.dist-info$", os.path.basename(path))
    return re.sub(r"[-_.]+", "-", match.group(1)).lower() if match else None


def _download_upgrade_artifact(pkg_spec, python_exe, verbose, tmpdir):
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
    return os.path.join(download_dir, os.listdir(download_dir)[0])


def _backup_install_paths(paths, backup_dir, moved):
    for path in paths:
        if not os.path.lexists(path):
            continue
        backup_path = os.path.join(backup_dir, str(len(moved)))
        moved.append((path, backup_path))
        shutil.move(path, backup_path)


def _install_downloaded_core(artifact, python_exe, verbose, staging_root):
    subprocess.run(
        get_pip_install_args(python_exe, artifact, staging_root),
        check=True,
        stdout=subprocess.PIPE if not verbose else None,
    )


def _commit_staged_install(staging_root, target_root, script_dir, transaction):
    staged_entries = [
        name for name in os.listdir(staging_root) if name not in ("bin", "Scripts")
    ]
    destinations = {os.path.join(target_root, name) for name in staged_entries}

    # pip --target may leave the prior version's differently named dist-info
    # directory behind. Back it up along with the new files so each updated
    # distribution has exactly one metadata directory after commit.
    staged_distributions = {
        _distribution_name_from_info(os.path.join(staging_root, name))
        for name in staged_entries
        if name.endswith(".dist-info")
    }
    staged_distributions.discard(None)
    for existing_info in glob.glob(os.path.join(target_root, "*.dist-info")):
        if _distribution_name_from_info(existing_info) in staged_distributions:
            destinations.add(existing_info)

    staged_scripts = []
    for dirname in ("bin", "Scripts"):
        source_dir = os.path.join(staging_root, dirname)
        if not os.path.isdir(source_dir):
            continue
        for name in os.listdir(source_dir):
            source = os.path.join(source_dir, name)
            destination = os.path.join(script_dir, name)
            staged_scripts.append((source, destination))
            destinations.add(destination)

    _backup_install_paths(
        sorted(destinations), transaction["backup_dir"], transaction["moved"]
    )

    for name in staged_entries:
        source = os.path.join(staging_root, name)
        destination = os.path.join(target_root, name)
        transaction["installed_paths"].append(destination)
        shutil.move(source, destination)

    if staged_scripts:
        os.makedirs(script_dir, exist_ok=True)
        for source, destination in staged_scripts:
            transaction["installed_paths"].append(destination)
            shutil.move(source, destination)


def _rollback_upgrade(state, install_started, transaction):
    transaction["retain_tmpdir"][0] = True
    for path in reversed(transaction["installed_paths"]):
        if not os.path.lexists(path):
            continue
        try:
            _remove_install_path(path)
        except OSError as exc:
            _warn_rollback(
                "Warning: could not remove partially upgraded file %s: %s" % (path, exc)
            )
    if install_started:
        _remove_install_leftovers(state[1], state[3], state[4])
    unrestored = _restore_backups(transaction["moved"])
    if unrestored:
        _warn_rollback(
            "Some previous installation files could not be restored. "
            "Their backups were retained in %s" % transaction["tmpdir"]
        )
    else:
        transaction["retain_tmpdir"][0] = False


def _replace_core_with_backup(artifact, python_exe, verbose, transaction):
    # Stage dependencies independently, then replace the shared distribution
    # files so the stock distribution cannot leave stale package contents.
    state = _pio_install_state()
    install_paths = [path for path in state[0] if os.path.lexists(path)]
    transaction["moved"] = []
    transaction["installed_paths"] = []
    install_started = False
    try:
        staging_root = os.path.join(transaction["tmpdir"], "staged")
        os.mkdir(staging_root)
        _install_downloaded_core(artifact, python_exe, verbose, staging_root)
        # Do not touch the live installation until pip has resolved and staged
        # the Core wheel and its complete dependency set successfully.
        _backup_install_paths(
            install_paths, transaction["backup_dir"], transaction["moved"]
        )
        install_started = True
        _commit_staged_install(
            staging_root,
            state[4],
            state[5],
            transaction,
        )
        return transaction["validate_install"]()
    except BaseException:  # pylint: disable=broad-exception-caught
        _rollback_upgrade(state, install_started, transaction)
        raise


def _run_upgrade_transaction(pkg_spec, python_exe, verbose, validate_install):
    tmpdir = tempfile.mkdtemp(prefix="pioarduino-core-upgrade-")
    retain_tmpdir = [False]
    try:
        # Prepare the replacement before touching the installation
        artifact = _download_upgrade_artifact(pkg_spec, python_exe, verbose, tmpdir)
        backup_dir = os.path.join(tmpdir, "backup")
        os.mkdir(backup_dir)
        transaction = {
            "backup_dir": backup_dir,
            "tmpdir": tmpdir,
            "retain_tmpdir": retain_tmpdir,
            "validate_install": validate_install,
        }
        return _replace_core_with_backup(artifact, python_exe, verbose, transaction)
    finally:
        if not retain_tmpdir[0]:
            try:
                shutil.rmtree(tmpdir)
            except OSError as exc:
                click.secho(
                    "Warning: could not remove temporary upgrade files %s: %s"
                    % (tmpdir, exc),
                    fg="yellow",
                )


def install_pioarduino_core(pkg_spec, python_exe, verbose, validate_install):
    # The previous installation is restored from local backups if the update
    # or its validation fails; recovery does not need another package-index lookup.
    return _run_upgrade_transaction(pkg_spec, python_exe, verbose, validate_install)


def _validate_upgrade(python_exe):
    output = subprocess.run(
        [python_exe, "-m", "platformio", "--version"],
        check=True,
        stdout=subprocess.PIPE,
    ).stdout.decode()
    assert "version" in output
    return output


def get_pip_install_args(python_exe, pkg_spec, target_dir=None):
    # "eager" also upgrades the dependencies to the latest allowed versions.
    args = [
        python_exe,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--upgrade-strategy",
        "eager",
    ]
    if target_dir:
        # Stage a complete resolved dependency set independently of packages
        # currently installed in the live environment.
        args.extend(
            ["--ignore-installed", "--no-warn-script-location", "--target", target_dir]
        )
    args.append(pkg_spec)
    if is_proxy_set(socks=True):
        args.append("requests[socks]")
    return args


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
