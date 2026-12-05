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
from types import SimpleNamespace

from platformio.commands import upgrade as upgrade_module


def _pip_calls(calls, *cmd):
    return [
        c
        for c in calls
        if c[1:3] == ["-m", "pip"] and all(part in c for part in cmd)
    ]


def _patch_common(monkeypatch):
    monkeypatch.setattr(upgrade_module, "VERSION", (6, 2, 0, "post1"))
    monkeypatch.setattr(upgrade_module, "__version__", "6.2.0.post1")
    monkeypatch.setattr(upgrade_module, "update_core_packages", lambda: None)
    monkeypatch.setattr(upgrade_module, "get_latest_version", lambda: "6.2.1")
    monkeypatch.setattr(upgrade_module, "get_pythonexe_path", lambda: "python")


def test_post_release_uses_stable_package(clirunner, monkeypatch):
    _patch_common(monkeypatch)
    monkeypatch.setattr(
        upgrade_module, "is_stock_platformio_installed", lambda: False
    )
    calls = []

    def mock_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.0.post1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    install_calls = _pip_calls(calls, "install")
    assert install_calls, calls
    assert install_calls[0][-1] == "pioarduino"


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


def _fake_distribution(sitepackages):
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
        name: _FakeDist(str(sitepackages), files)
        for name in ("pioarduino", "platformio")
    }

    def fake_distribution(name):
        if name in dists:
            return dists[name]
        raise upgrade_module.PackageNotFoundError(name)

    return fake_distribution


def _migration_mocks(monkeypatch, sitepackages, calls, on_install):
    monkeypatch.setattr(
        upgrade_module, "distribution", _fake_distribution(sitepackages)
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
            on_install(sitepackages, args[-1])
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)


def test_stock_platformio_triggers_clean_reinstall(clirunner, monkeypatch, tmp_path):
    _patch_common(monkeypatch)
    sitepackages, _scripts = _setup_fake_env(tmp_path)
    calls = []

    def simulate_install(sitepackages, artifact):
        assert artifact.endswith(".whl")
        pkg_dir = sitepackages / "platformio"
        pkg_dir.mkdir(exist_ok=True)
        (pkg_dir / "__init__.py").write_text("NEW = True\n")
        new_dist_info = sitepackages / "pioarduino-6.2.1.dist-info"
        new_dist_info.mkdir()
        (new_dist_info / "METADATA").write_text("Name: pioarduino\n")

    _migration_mocks(monkeypatch, sitepackages, calls, simulate_install)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    assert _pip_calls(calls, "download")
    assert not _pip_calls(calls, "uninstall")
    install_calls = _pip_calls(calls, "install")
    assert install_calls
    assert install_calls[0][-1].endswith(".whl")
    assert (sitepackages / "platformio" / "__init__.py").read_text() == (
        "NEW = True\n"
    )
    assert (sitepackages / "pioarduino-6.2.1.dist-info" / "METADATA").exists()
    assert not (sitepackages / "pioarduino-6.2.0.post1.dist-info" / "METADATA").exists()
    assert not (sitepackages / "platformio-6.2.0.dist-info" / "METADATA").exists()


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
        raise subprocess.CalledProcessError(1, ["pip", "install"])

    _migration_mocks(monkeypatch, sitepackages, calls, failing_install)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    # previous installation restored
    assert (sitepackages / "platformio" / "__init__.py").read_text() == (
        "ORIGINAL = True\n"
    )
    assert not (sitepackages / "platformio" / "partial.tmp").exists()
    assert (sitepackages / "pioarduino-6.2.0.post1.dist-info" / "METADATA").exists()
    assert (sitepackages / "platformio-6.2.0.dist-info" / "METADATA").exists()
    assert not (sitepackages / "pioarduino-9.9.9.dist-info" / "METADATA").exists()
    for name in ("pio", "platformio", "piodebuggdb"):
        assert (scripts / name).exists()
