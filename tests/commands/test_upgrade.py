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

import json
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


def _patch_common(clirunner, monkeypatch):
    monkeypatch.setattr(upgrade_module, "VERSION", (6, 2, 0, "post1"))
    monkeypatch.setattr(upgrade_module, "__version__", "6.2.0.post1")
    monkeypatch.setattr(upgrade_module, "update_core_packages", lambda: None)
    monkeypatch.setattr(upgrade_module, "get_latest_version", lambda: "6.2.1")
    monkeypatch.setattr(upgrade_module, "get_pythonexe_path", lambda: "python")


def test_post_release_uses_stable_package(clirunner, monkeypatch):
    _patch_common(clirunner, monkeypatch)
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


def _setup_fake_env(tmp_path):
    purelib = tmp_path / "purelib"
    scripts = tmp_path / "scripts"
    pkg_dir = purelib / "platformio"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("ORIGINAL = True\n")
    old_dist_info = purelib / "pioarduino-6.2.0.post1.dist-info"
    old_dist_info.mkdir()
    (old_dist_info / "METADATA").write_text("Name: pioarduino\n")
    stock_dist_info = purelib / "platformio-6.2.0.dist-info"
    stock_dist_info.mkdir()
    (stock_dist_info / "METADATA").write_text("Name: platformio\n")
    scripts.mkdir()
    for name in ("pio", "platformio", "piodebuggdb"):
        (scripts / name).write_text("#!/bin/sh\n")
    return purelib, scripts


def _migration_mocks(monkeypatch, purelib, scripts, calls, on_install):
    def mock_dist_version(name):
        return {"platformio": "6.2.0", "pioarduino": "6.2.0.post1"}[name]

    monkeypatch.setattr(upgrade_module, "get_dist_version", mock_dist_version)

    def mock_run(args, **_kwargs):
        calls.append(list(args))
        if "-c" in args:
            return SimpleNamespace(
                stdout=json.dumps(
                    {"purelib": str(purelib), "scripts": str(scripts)}
                ).encode()
            )
        if "download" in args:
            target = args[args.index("-d") + 1]
            with open(
                os.path.join(target, "pioarduino-6.2.1-py3-none-any.whl"), "wb"
            ) as f:
                f.write(b"")
            return SimpleNamespace(stdout=b"")
        if "install" in args:
            on_install(purelib, scripts, args[-1])
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)


def test_stock_platformio_triggers_clean_reinstall(clirunner, monkeypatch, tmp_path):
    _patch_common(clirunner, monkeypatch)
    purelib, scripts = _setup_fake_env(tmp_path)
    calls = []

    def simulate_install(purelib, scripts, artifact):
        assert artifact.endswith(".whl")
        (purelib / "platformio").mkdir()
        (purelib / "platformio" / "__init__.py").write_text("NEW = True\n")
        new_dist_info = purelib / "pioarduino-6.2.1.dist-info"
        new_dist_info.mkdir()
        (new_dist_info / "METADATA").write_text("Name: pioarduino\n")

    _migration_mocks(monkeypatch, purelib, scripts, calls, simulate_install)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    assert _pip_calls(calls, "download")
    assert not _pip_calls(calls, "uninstall")
    install_calls = _pip_calls(calls, "install")
    assert install_calls
    assert install_calls[0][-1].endswith(".whl")
    assert (purelib / "platformio" / "__init__.py").read_text() == "NEW = True\n"
    assert (purelib / "pioarduino-6.2.1.dist-info" / "METADATA").exists()
    assert not (purelib / "pioarduino-6.2.0.post1.dist-info").exists()
    assert not (purelib / "platformio-6.2.0.dist-info").exists()


def test_failed_install_restores_previous_installation(
    clirunner, monkeypatch, tmp_path
):
    _patch_common(clirunner, monkeypatch)
    purelib, scripts = _setup_fake_env(tmp_path)
    calls = []

    def failing_install(purelib, scripts, artifact):
        # simulate a partial install before the failure
        (purelib / "platformio").mkdir()
        (purelib / "platformio" / "partial.tmp").write_text("x")
        partial_dist_info = purelib / "pioarduino-9.9.9.dist-info"
        partial_dist_info.mkdir()
        (partial_dist_info / "METADATA").write_text("Name: pioarduino\n")
        raise subprocess.CalledProcessError(1, ["pip", "install"])

    _migration_mocks(monkeypatch, purelib, scripts, calls, failing_install)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 1, result.output
    # previous installation restored
    assert (purelib / "platformio" / "__init__.py").read_text() == (
        "ORIGINAL = True\n"
    )
    assert not (purelib / "platformio" / "partial.tmp").exists()
    assert (purelib / "pioarduino-6.2.0.post1.dist-info" / "METADATA").exists()
    assert (purelib / "platformio-6.2.0.dist-info" / "METADATA").exists()
    assert not (purelib / "pioarduino-9.9.9.dist-info").exists()
    for name in ("pio", "platformio", "piodebuggdb"):
        assert (scripts / name).exists()
