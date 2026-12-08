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

import builtins

import pytest

from platformio import exception
from platformio.device.list import util


def test_mdns_install_failure_is_reported_without_second_import(monkeypatch):
    original_import = builtins.__import__
    imports = []

    def missing_zeroconf(name, *args, **kwargs):
        if name == "zeroconf":
            imports.append(name)
            raise ImportError("zeroconf unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_zeroconf)
    monkeypatch.setattr(util.proc, "get_pythonexe_path", lambda: "python")
    monkeypatch.setattr(
        util.proc,
        "exec_command",
        lambda *_args: {"returncode": 1, "err": "permission denied"},
    )

    with pytest.raises(exception.PlatformioException, match="Could not install") as exc:
        util.list_mdns_services()

    assert "permission denied" in str(exc.value)
    assert imports == ["zeroconf"]
