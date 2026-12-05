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
from types import SimpleNamespace

from platformio.commands import upgrade as upgrade_module


def _pip_calls(calls, *cmd):
    return [
        c
        for c in calls
        if c[1:3] == ["-m", "pip"] and all(part in c for part in cmd)
    ]


def test_post_release_uses_stable_package(clirunner, monkeypatch):
    monkeypatch.setattr(upgrade_module, "VERSION", (6, 2, 0, "post1"))
    monkeypatch.setattr(upgrade_module, "__version__", "6.2.0.post1")
    monkeypatch.setattr(upgrade_module, "update_core_packages", lambda: None)
    monkeypatch.setattr(upgrade_module, "get_latest_version", lambda: "6.2.1")
    monkeypatch.setattr(upgrade_module, "get_pythonexe_path", lambda: "python")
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


def test_stock_platformio_triggers_clean_reinstall(clirunner, monkeypatch):
    monkeypatch.setattr(upgrade_module, "VERSION", (6, 2, 0, "post1"))
    monkeypatch.setattr(upgrade_module, "__version__", "6.2.0.post1")
    monkeypatch.setattr(upgrade_module, "update_core_packages", lambda: None)
    monkeypatch.setattr(upgrade_module, "get_latest_version", lambda: "6.2.1")
    monkeypatch.setattr(upgrade_module, "get_pythonexe_path", lambda: "python")

    def mock_dist_version(name):
        return {"platformio": "6.2.0", "pioarduino": "6.2.0.post1"}[name]

    monkeypatch.setattr(upgrade_module, "get_dist_version", mock_dist_version)
    calls = []

    def mock_run(args, **_kwargs):
        calls.append(args)
        if "download" in args:
            target = args[args.index("-d") + 1]
            artifact = os.path.join(
                target, "pioarduino-6.2.1-py3-none-any.whl"
            )
            with open(artifact, "wb") as f:
                f.write(b"")
        return SimpleNamespace(stdout=b"PlatformIO version 6.2.1")

    monkeypatch.setattr(upgrade_module.subprocess, "run", mock_run)

    result = clirunner.invoke(upgrade_module.cli)

    assert result.exit_code == 0, result.output
    assert _pip_calls(calls, "download")
    assert _pip_calls(calls, "uninstall")
    install_calls = _pip_calls(calls, "install")
    assert install_calls
    assert install_calls[0][-1].endswith(".whl")
