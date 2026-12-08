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

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

from platformio.commands import upgrade as upgrade_module


def _pip_calls(calls, *cmd):
    return [
        c for c in calls if c[1:3] == ["-m", "pip"] and all(part in c for part in cmd)
    ]


def _patch_common(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.lower(), raising=False)
    monkeypatch.setattr(upgrade_module, "VERSION", (6, 2, 0, "post1"))
    monkeypatch.setattr(upgrade_module, "__version__", "6.2.0.post1")
    monkeypatch.setattr(upgrade_module, "update_core_packages", lambda: None)
    monkeypatch.setattr(upgrade_module, "get_latest_version", lambda: "6.2.1")
    monkeypatch.setattr(upgrade_module, "get_pythonexe_path", lambda: "python")


def test_post_release_uses_stable_package(clirunner, monkeypatch):
    _patch_common(monkeypatch)
    monkeypatch.setattr(upgrade_module, "is_stock_platformio_installed", lambda: False)
    calls = []

    def mock_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.0.post1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    install_calls = _pip_calls(calls, "install")
    assert len(install_calls) == 1, calls
    assert install_calls[0][4:7] == ["--upgrade", "--upgrade-strategy", "eager"]
    assert install_calls[0][-1] == "pioarduino"


def test_upgrade_to_development_package(clirunner, monkeypatch):
    _patch_common(monkeypatch)
    monkeypatch.setattr(upgrade_module, "is_stock_platformio_installed", lambda: False)
    calls = []

    def mock_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.0.post1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)
    result = clirunner.invoke(upgrade_module.cli, ["--dev"])

    assert result.exit_code == 0, result.output
    install_calls = _pip_calls(calls, "install")
    assert len(install_calls) == 1
    assert install_calls[0][-1] == upgrade_module.DEVELOP_ZIP_URL


def test_upgrade_adds_socks_support(clirunner, monkeypatch):
    _patch_common(monkeypatch)
    monkeypatch.setattr(upgrade_module, "is_stock_platformio_installed", lambda: False)
    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    calls = []

    def mock_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.0.post1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)
    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    install_calls = _pip_calls(calls, "install")
    assert len(install_calls) == 1
    assert install_calls[0][-2:] == ["pioarduino", "requests[socks]"]


def test_upgrade_does_not_add_socks_support_for_http_proxy(clirunner, monkeypatch):
    _patch_common(monkeypatch)
    monkeypatch.setattr(upgrade_module, "is_stock_platformio_installed", lambda: False)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    calls = []

    def mock_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.0.post1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)
    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    install_calls = _pip_calls(calls, "install")
    assert len(install_calls) == 1
    assert install_calls[0][-1] == "pioarduino"


def test_upgrade_up_to_date_skips_pip(clirunner, monkeypatch):
    _patch_common(monkeypatch)
    monkeypatch.setattr(upgrade_module, "is_stock_platformio_installed", lambda: False)
    monkeypatch.setattr(upgrade_module, "get_latest_version", lambda: "6.2.0.post1")
    calls = []
    monkeypatch.setattr(
        upgrade_module.subprocess, "run", lambda args, **_kwargs: calls.append(args)
    )

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    assert "You're up-to-date!" in result.output
    assert not calls


class _FakeDist:
    def __init__(self, root, files):
        self._root = root
        self.files = files

    def locate_file(self, file):
        return os.path.normpath(os.path.join(self._root, file))


def _setup_fake_env(tmp_path):
    # venv-like layout: site-packages is three levels below env/, so that
    # RECORD entries like ../../../bin/pio resolve into env/bin
    sitepackages = tmp_path / "env" / "lib" / "python3.13" / "site-packages"
    scripts = tmp_path / "env" / "bin"
    pkg_dir = sitepackages / "platformio"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("ORIGINAL = True\n")
    for dist_info in (
        "pioarduino-6.2.0.post1.dist-info",
        "platformio-6.2.0.dist-info",
    ):
        info_dir = sitepackages / dist_info
        info_dir.mkdir()
        (info_dir / "METADATA").write_text("Name: pio\n")
        (info_dir / "RECORD").write_text("")
    scripts.mkdir(parents=True)
    for name in ("pio", "platformio", "piodebuggdb"):
        (scripts / name).write_text("#!/bin/sh\n")
    return sitepackages, scripts


def _isolate_script_discovery(monkeypatch, script_dir, purelib, path_dirs=None):
    monkeypatch.setattr(
        upgrade_module.sys,
        "argv",
        [upgrade_module.sys.executable, "-m", "platformio"],
    )
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, path_dirs or [])))
    monkeypatch.setattr(upgrade_module.sysconfig, "get_scheme_names", lambda: ("test",))
    monkeypatch.setattr(
        upgrade_module.sysconfig,
        "get_paths",
        lambda scheme: {"purelib": str(purelib), "scripts": str(script_dir)},
    )
    monkeypatch.setattr(
        upgrade_module.sysconfig,
        "get_path",
        lambda name: str(script_dir if name == "scripts" else purelib),
    )


def _fake_distribution(
    sitepackages, files=None, distribution_roots=None, distribution_files=None
):
    if files is None:
        files = [
            "platformio/__init__.py",
            "pioarduino-6.2.0.post1.dist-info/METADATA",
            "pioarduino-6.2.0.post1.dist-info/RECORD",
            "platformio-6.2.0.dist-info/METADATA",
            "platformio-6.2.0.dist-info/RECORD",
            "../../../bin/pio",
            "../../../bin/platformio",
            "../../../bin/piodebuggdb",
        ]
    dists = {
        name: _FakeDist(
            str((distribution_roots or {}).get(name, sitepackages)),
            (distribution_files or {}).get(name, files),
        )
        for name in ("pioarduino", "platformio")
    }

    def fake_distribution(name):
        if name in dists:
            return dists[name]
        raise upgrade_module.PackageNotFoundError(name)

    return fake_distribution


def _migration_mocks(
    monkeypatch, sitepackages, calls, on_install, distribution_config=None
):
    distribution_config = distribution_config or {}
    monkeypatch.setattr(
        upgrade_module,
        "distribution",
        _fake_distribution(sitepackages, **distribution_config),
    )

    def mock_dist_version(name):
        return {"platformio": "6.2.0", "pioarduino": "6.2.0.post1"}[name]

    monkeypatch.setattr(upgrade_module, "get_dist_version", mock_dist_version)

    def mock_run(args, **_kwargs):
        calls.append(list(args))
        if "download" in args:
            target = args[args.index("-d") + 1]
            with open(
                os.path.join(target, "pioarduino-6.2.1-py3-none-any.whl"), "wb"
            ) as f:
                f.write(b"")
            return SimpleNamespace(stdout=b"")
        if "install" in args:
            target = Path(args[args.index("--target") + 1])
            artifact = next(part for part in args if str(part).endswith(".whl"))
            on_install(target, artifact)
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)


def _assert_stock_install_migrated(result, calls, install_paths):
    sitepackages, scripts, pioarduino_scripts, old_requests_info = install_paths
    assert result.exit_code == 0, result.output
    assert _pip_calls(calls, "download")
    assert not _pip_calls(calls, "uninstall")
    install_calls = _pip_calls(calls, "install")
    assert install_calls
    assert "--upgrade-strategy" in install_calls[0]
    assert install_calls[0][install_calls[0].index("--upgrade-strategy") + 1] == "eager"
    assert "--no-deps" not in install_calls[0]
    assert "--ignore-installed" in install_calls[0]
    assert any(part.endswith(".whl") for part in install_calls[0])
    staged_target = Path(install_calls[0][install_calls[0].index("--target") + 1])
    assert staged_target.name == "staged"
    assert staged_target.parent != sitepackages
    assert (sitepackages / "platformio" / "__init__.py").read_text() == ("NEW = True\n")
    assert not (sitepackages / "bin").exists()
    for name in ("pio", "platformio", "piodebuggdb"):
        assert (scripts / name).read_text() == "#!/bin/sh\n"
        assert not (pioarduino_scripts / name).exists()
    assert (sitepackages / "pioarduino-6.2.1.dist-info" / "METADATA").exists()
    assert not (sitepackages / "pioarduino-6.2.0.post1.dist-info" / "METADATA").exists()
    assert not (sitepackages / "platformio-6.2.0.dist-info" / "METADATA").exists()
    assert (
        sitepackages / "requests" / "__init__.py"
    ).read_text() == "VERSION = 'new'\n"
    assert not old_requests_info.exists()
    assert len(list(sitepackages.glob("requests-*.dist-info"))) == 1
    assert (sitepackages / "requests-2.32.0.dist-info" / "METADATA").exists()


def test_stock_platformio_triggers_clean_reinstall(clirunner, monkeypatch, tmp_path):
    _patch_common(monkeypatch)
    sitepackages, scripts = _setup_fake_env(tmp_path)
    pioarduino_scripts = sitepackages.parents[2] / "aaa-bin"
    pioarduino_scripts.mkdir()
    for name in ("pio", "platformio", "piodebuggdb"):
        (pioarduino_scripts / name).write_text("#!/bin/sh\n")
    old_requests = sitepackages / "requests"
    old_requests.mkdir()
    (old_requests / "__init__.py").write_text("VERSION = 'old'\n")
    old_requests_info = sitepackages / "requests-2.31.0.dist-info"
    old_requests_info.mkdir()
    (old_requests_info / "METADATA").write_text("Name: requests\nVersion: 2.31.0\n")
    calls = []

    def simulate_install(sitepackages, artifact):
        assert artifact.endswith(".whl")
        pkg_dir = sitepackages / "platformio"
        pkg_dir.mkdir(exist_ok=True)
        (pkg_dir / "__init__.py").write_text("NEW = True\n")
        target_scripts = sitepackages / "bin"
        target_scripts.mkdir()
        for name in ("pio", "platformio", "piodebuggdb"):
            (target_scripts / name).write_text("#!/bin/sh\n")
        new_dist_info = sitepackages / "pioarduino-6.2.1.dist-info"
        new_dist_info.mkdir()
        (new_dist_info / "METADATA").write_text("Name: pioarduino\n")
        new_requests = sitepackages / "requests"
        new_requests.mkdir()
        (new_requests / "__init__.py").write_text("VERSION = 'new'\n")
        new_requests_info = sitepackages / "requests-2.32.0.dist-info"
        new_requests_info.mkdir()
        (new_requests_info / "METADATA").write_text("Name: requests\nVersion: 2.32.0\n")

    common_files = [
        "platformio/__init__.py",
        "pioarduino-6.2.0.post1.dist-info/METADATA",
        "pioarduino-6.2.0.post1.dist-info/RECORD",
        "platformio-6.2.0.dist-info/METADATA",
        "platformio-6.2.0.dist-info/RECORD",
    ]
    _migration_mocks(
        monkeypatch,
        sitepackages,
        calls,
        simulate_install,
        {
            "files": [],
            "distribution_files": {
                "platformio": [
                    *common_files,
                    "../../../bin/pio",
                    "../../../bin/platformio",
                    "../../../bin/piodebuggdb",
                ],
                "pioarduino": [
                    *common_files,
                    "../../../aaa-bin/pio",
                    "../../../aaa-bin/platformio",
                    "../../../aaa-bin/piodebuggdb",
                ],
            },
        },
    )

    result = clirunner.invoke(upgrade_module.cli)
    _assert_stock_install_migrated(
        result,
        calls,
        (sitepackages, scripts, pioarduino_scripts, old_requests_info),
    )


def test_failed_install_restores_previous_installation(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(monkeypatch)
    sitepackages, scripts = _setup_fake_env(tmp_path)
    calls = []

    def failing_install(sitepackages, _artifact):
        # simulate a partial install before the failure
        pkg_dir = sitepackages / "platformio"
        pkg_dir.mkdir(exist_ok=True)
        (pkg_dir / "partial.tmp").write_text("x")
        partial_dist_info = sitepackages / "pioarduino-9.9.9.dist-info"
        partial_dist_info.mkdir()
        (partial_dist_info / "METADATA").write_text("Name: pioarduino\n")
        target_scripts = sitepackages / "bin"
        target_scripts.mkdir()
        for name in ("pio", "platformio", "piodebuggdb"):
            (target_scripts / name).write_text("partial script\n")
        raise subprocess.CalledProcessError(1, ["pip", "install"])

    # Simulate files not listed in RECORD and ensure rollback preserves them.
    (sitepackages / "platformio" / "custom.py").write_text("CUSTOM = True\n")
    script_content = "#!%s\n" % upgrade_module.sys.executable
    for name in ("pio", "platformio", "piodebuggdb"):
        (scripts / name).write_text(script_content)
    _isolate_script_discovery(monkeypatch, scripts, sitepackages, [scripts])
    _migration_mocks(monkeypatch, sitepackages, calls, failing_install, {"files": []})

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    # previous installation restored
    assert (sitepackages / "platformio" / "__init__.py").read_text() == (
        "ORIGINAL = True\n"
    )
    assert (sitepackages / "platformio" / "custom.py").read_text() == (
        "CUSTOM = True\n"
    )
    assert not (sitepackages / "platformio" / "partial.tmp").exists()
    assert (sitepackages / "pioarduino-6.2.0.post1.dist-info" / "METADATA").exists()
    assert (sitepackages / "platformio-6.2.0.dist-info" / "METADATA").exists()
    assert not (sitepackages / "pioarduino-9.9.9.dist-info" / "METADATA").exists()
    for name in ("pio", "platformio", "piodebuggdb"):
        assert (scripts / name).read_text() == script_content
        assert not (sitepackages / "bin" / name).exists()


def test_recordless_python_module_preserves_other_venv_scripts(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(monkeypatch)
    sitepackages, scripts = _setup_fake_env(tmp_path)
    other_scripts = tmp_path / "aaa-other-venv" / "bin"
    other_scripts.mkdir(parents=True)
    other_python = other_scripts / "python"
    current_script = "#!%s\n" % upgrade_module.sys.executable
    other_script = "#!%s\n# other environment\n" % other_python
    for name in ("pio", "platformio", "piodebuggdb"):
        (scripts / name).write_text(current_script)
        (other_scripts / name).write_text(other_script)
    _isolate_script_discovery(
        monkeypatch, scripts, sitepackages, [other_scripts, scripts]
    )

    # Model two venv interpreters that resolve to the same shared binary.
    realpath = upgrade_module.os.path.realpath

    def shared_base_python(path, *args, **kwargs):
        if os.path.abspath(path) == os.path.abspath(other_python):
            return realpath(upgrade_module.sys.executable, *args, **kwargs)
        return realpath(path, *args, **kwargs)

    monkeypatch.setattr(upgrade_module.os.path, "realpath", shared_base_python)
    calls = []

    def simulate_install(target_root, _artifact):
        package_dir = target_root / "platformio"
        package_dir.mkdir()
        (package_dir / "__init__.py").write_text("NEW = True\n")
        metadata_dir = target_root / "pioarduino-6.2.1.dist-info"
        metadata_dir.mkdir()
        (metadata_dir / "METADATA").write_text("Name: pioarduino\n")
        target_scripts = target_root / "bin"
        target_scripts.mkdir()
        for name in ("pio", "platformio", "piodebuggdb"):
            (target_scripts / name).write_text("new script\n")

    _migration_mocks(monkeypatch, sitepackages, calls, simulate_install, {"files": []})

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    for name in ("pio", "platformio", "piodebuggdb"):
        assert (scripts / name).read_text() == "new script\n"
        assert (other_scripts / name).read_text() == other_script


def test_script_relocation_failure_cleans_new_scripts(clirunner, monkeypatch, tmp_path):
    _patch_common(monkeypatch)
    sitepackages, scripts = _setup_fake_env(tmp_path)
    script_content = "#!%s\n" % upgrade_module.sys.executable
    for name in ("pio", "platformio", "piodebuggdb"):
        (scripts / name).write_text(script_content)
    _isolate_script_discovery(monkeypatch, scripts, sitepackages, [scripts])
    calls = []

    def simulate_install(target_root, _artifact):
        package_dir = target_root / "platformio"
        package_dir.mkdir()
        (package_dir / "__init__.py").write_text("NEW = True\n")
        metadata_dir = target_root / "pioarduino-6.2.1.dist-info"
        metadata_dir.mkdir()
        (metadata_dir / "METADATA").write_text("Name: pioarduino\n")
        target_scripts = target_root / "bin"
        target_scripts.mkdir()
        for name in ("pio", "platformio", "piodebuggdb"):
            (target_scripts / name).write_text("new script\n")

    _migration_mocks(monkeypatch, sitepackages, calls, simulate_install, {"files": []})
    move = upgrade_module.shutil.move
    moved_scripts = []

    def fail_after_one_script(src, dst, *args, **kwargs):
        if Path(src).parent.parent.name == "staged" and Path(src).parent.name in (
            "bin",
            "Scripts",
        ):
            if moved_scripts:
                raise OSError("simulated script relocation failure")
            moved_scripts.append(Path(src).name)
        return move(src, dst, *args, **kwargs)

    monkeypatch.setattr(upgrade_module.shutil, "move", fail_after_one_script)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    assert moved_scripts
    for name in ("pio", "platformio", "piodebuggdb"):
        assert (scripts / name).read_text() == script_content
        assert not (sitepackages / "bin" / name).exists()


def test_version_failure_restores_fallback_destination_scripts(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(monkeypatch)
    sitepackages = _setup_fake_env(tmp_path)[0]
    old_requests = sitepackages / "requests"
    old_requests.mkdir()
    (old_requests / "__init__.py").write_text("VERSION = 'old'\n")
    old_requests_info = sitepackages / "requests-2.31.0.dist-info"
    old_requests_info.mkdir()
    (old_requests_info / "METADATA").write_text("Name: requests\nVersion: 2.31.0\n")
    destination_scripts = sitepackages / "bin"
    destination_scripts.mkdir()
    script_names = ("pio", "platformio", "piodebuggdb")
    for name in script_names:
        (destination_scripts / name).write_text("original %s\n" % name)
    _isolate_script_discovery(monkeypatch, destination_scripts, sitepackages, [])

    def make_temp_dir(prefix):
        assert prefix == "pioarduino-core-upgrade-"
        (tmp_path / "version-check-backup").mkdir()
        return str(tmp_path / "version-check-backup")

    def simulate_install(target_root, _artifact):
        package_dir = target_root / "platformio"
        package_dir.mkdir()
        (package_dir / "__init__.py").write_text("NEW = True\n")
        metadata_dir = target_root / "pioarduino-6.2.1.dist-info"
        metadata_dir.mkdir()
        (metadata_dir / "METADATA").write_text("Name: pioarduino\n")
        requests_dir = target_root / "requests"
        requests_dir.mkdir()
        (requests_dir / "__init__.py").write_text("VERSION = 'new'\n")
        requests_info = target_root / "requests-2.32.0.dist-info"
        requests_info.mkdir()
        (requests_info / "METADATA").write_text("Name: requests\nVersion: 2.32.0\n")
        staged_scripts = target_root / "bin"
        staged_scripts.mkdir()
        for name in script_names:
            (staged_scripts / name).write_text("new script\n")

    _migration_mocks(monkeypatch, sitepackages, [], simulate_install, {"files": []})
    mock_run = upgrade_module.subprocess.run

    def fail_version_validation(args, **kwargs):
        if "--version" in args:
            backup_dir = tmp_path / "version-check-backup" / "backup"
            assert backup_dir.exists()
            assert any(backup_dir.iterdir())
            raise subprocess.CalledProcessError(1, args)
        return mock_run(args, **kwargs)  # pylint: disable=subprocess-run-check

    monkeypatch.setattr(upgrade_module.tempfile, "mkdtemp", make_temp_dir)
    monkeypatch.setattr(upgrade_module.subprocess, "run", fail_version_validation)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    for name in script_names:
        assert (destination_scripts / name).read_text() == "original %s\n" % name
    assert (sitepackages / "platformio" / "__init__.py").read_text() == (
        "ORIGINAL = True\n"
    )
    assert not (sitepackages / "pioarduino-6.2.1.dist-info").exists()
    assert (
        sitepackages / "requests" / "__init__.py"
    ).read_text() == "VERSION = 'old'\n"
    assert old_requests_info.exists()
    assert not (sitepackages / "requests-2.32.0.dist-info").exists()
    assert not (tmp_path / "version-check-backup").exists()


def test_empty_target_script_directory_is_removed(clirunner, monkeypatch, tmp_path):
    _patch_common(monkeypatch)
    sitepackages, _scripts = _setup_fake_env(tmp_path)
    destination_scripts = sitepackages / "bin"
    _isolate_script_discovery(monkeypatch, destination_scripts, sitepackages, [])
    calls = []

    def simulate_install(target_root, _artifact):
        package_dir = target_root / "platformio"
        package_dir.mkdir()
        (package_dir / "__init__.py").write_text("NEW = True\n")
        metadata_dir = target_root / "pioarduino-6.2.1.dist-info"
        metadata_dir.mkdir()
        (metadata_dir / "METADATA").write_text("Name: pioarduino\n")

    _migration_mocks(monkeypatch, sitepackages, calls, simulate_install, {"files": []})

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    assert not destination_scripts.exists()


def test_failed_staged_install_preserves_each_install_root(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(monkeypatch)
    stock_root = tmp_path / "user-site"
    pioarduino_root = tmp_path / "system-site"
    distribution_roots = {
        "platformio": stock_root,
        "pioarduino": pioarduino_root,
    }
    scripts = tmp_path / "isolated-scripts"
    scripts.mkdir()
    _isolate_script_discovery(monkeypatch, scripts, stock_root, [scripts])
    for root, metadata in (
        (stock_root, "platformio-6.2.0.dist-info"),
        (pioarduino_root, "pioarduino-6.2.0.post1.dist-info"),
    ):
        (root / "platformio").mkdir(parents=True)
        (root / "platformio" / "__init__.py").write_text("ORIGINAL = True\n")
        (root / metadata).mkdir()
        (root / metadata / "METADATA").write_text("Name: pio\n")

    calls = []

    def failing_install(staging_root, _artifact):
        (staging_root / "platformio").mkdir()
        (staging_root / "platformio" / "partial.tmp").write_text("x")
        raise subprocess.CalledProcessError(1, ["pip", "install"])

    _migration_mocks(
        monkeypatch,
        stock_root,
        calls,
        failing_install,
        {"files": [], "distribution_roots": distribution_roots},
    )

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    for root, metadata in (
        (stock_root, "platformio-6.2.0.dist-info"),
        (pioarduino_root, "pioarduino-6.2.0.post1.dist-info"),
    ):
        assert (root / "platformio" / "__init__.py").read_text() == (
            "ORIGINAL = True\n"
        )
        assert not (root / "platformio" / "partial.tmp").exists()
        assert (root / metadata / "METADATA").exists()
    assert not (pioarduino_root / "pioarduino-9.9.9.dist-info").exists()


def test_unrestored_backups_are_retained_when_cleanup_fails(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(monkeypatch)
    sitepackages, _scripts = _setup_fake_env(tmp_path)
    calls = []
    retained_dir = tmp_path / "retained-upgrade-backup"

    def simulate_install(staging_root, _artifact):
        package_dir = staging_root / "platformio"
        package_dir.mkdir()
        (package_dir / "__init__.py").write_text("NEW = True\n")
        metadata_dir = staging_root / "pioarduino-6.2.1.dist-info"
        metadata_dir.mkdir()
        (metadata_dir / "METADATA").write_text("Name: pioarduino\n")

    def make_temp_dir(prefix):
        assert prefix == "pioarduino-core-upgrade-"
        retained_dir.mkdir()
        return str(retained_dir)

    remove_directory = upgrade_module.shutil.rmtree

    def fail_package_cleanup(path, *args, **kwargs):
        if path == str(sitepackages / "platformio"):
            raise OSError("simulated cleanup failure")
        remove_directory(path, *args, **kwargs)

    monkeypatch.setattr(upgrade_module.tempfile, "mkdtemp", make_temp_dir)
    monkeypatch.setattr(upgrade_module.shutil, "rmtree", fail_package_cleanup)
    _migration_mocks(monkeypatch, sitepackages, calls, simulate_install)
    mock_run = upgrade_module.subprocess.run

    def fail_version_validation(args, **kwargs):
        if "--version" in args:
            raise subprocess.CalledProcessError(1, args)
        return mock_run(args, **kwargs)  # pylint: disable=subprocess-run-check

    monkeypatch.setattr(upgrade_module.subprocess, "run", fail_version_validation)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    assert "backups were retained" in result.output
    assert retained_dir.exists()
    retained_package_files = list(retained_dir.rglob("__init__.py"))
    assert any(
        path.read_text() == "ORIGINAL = True\n" for path in retained_package_files
    )


def test_partial_backup_move_failure_retains_copied_backup(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(monkeypatch)
    sitepackages, _scripts = _setup_fake_env(tmp_path)
    calls = []
    retained_dir = tmp_path / "retained-partial-move-backup"

    def make_temp_dir(prefix):
        assert prefix == "pioarduino-core-upgrade-"
        retained_dir.mkdir()
        return str(retained_dir)

    original_move = upgrade_module.shutil.move
    package_dir = sitepackages / "platformio"

    def fail_after_backup_copy(src, dst, *args, **kwargs):
        if Path(src) == package_dir:
            upgrade_module.shutil.copytree(src, dst)
            raise OSError("simulated source removal failure")
        return original_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(upgrade_module.tempfile, "mkdtemp", make_temp_dir)
    monkeypatch.setattr(upgrade_module.shutil, "move", fail_after_backup_copy)
    _migration_mocks(monkeypatch, sitepackages, calls, lambda *_args: None)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    assert "backups were retained" in result.output
    assert (package_dir / "__init__.py").read_text() == "ORIGINAL = True\n"
    retained_package_files = list(retained_dir.rglob("__init__.py"))
    assert len(retained_package_files) == 1
    assert retained_package_files[0].read_text() == "ORIGINAL = True\n"


def test_rollback_restores_backups_when_warning_write_fails(
    monkeypatch, tmp_path
):  # pylint: disable=protected-access
    original_path = tmp_path / "original"
    backup_path = tmp_path / "backup"
    partially_installed_path = tmp_path / "partial"
    backup_path.write_text("original contents")
    partially_installed_path.write_text("partial contents")
    transaction = {
        "installed_paths": [str(partially_installed_path)],
        "moved": [(str(original_path), str(backup_path))],
        "retain_tmpdir": [False],
        "tmpdir": str(tmp_path),
    }

    def fail_remove(_path):
        raise OSError("simulated cleanup failure")

    def fail_warning_write(*_args, **_kwargs):
        raise BrokenPipeError("simulated closed output stream")

    restore_backups = upgrade_module._restore_backups

    def check_retention_before_restore(moved):
        assert transaction["retain_tmpdir"][0]
        return restore_backups(moved)

    monkeypatch.setattr(upgrade_module, "_remove_install_path", fail_remove)
    monkeypatch.setattr(upgrade_module.click, "secho", fail_warning_write)
    monkeypatch.setattr(
        upgrade_module, "_restore_backups", check_retention_before_restore
    )

    upgrade_module._rollback_upgrade(None, False, transaction)

    assert original_path.read_text() == "original contents"
    assert not backup_path.exists()
    assert transaction["retain_tmpdir"][0] is False
