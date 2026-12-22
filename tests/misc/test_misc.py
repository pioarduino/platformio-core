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

# pylint: disable=unused-argument,protected-access

import socket

import pytest
import requests

from platformio import (
    __check_internet_hosts__,
    __registry_mirror_hosts__,
    app,
    http,
    proc,
)
from platformio.registry.client import RegistryClient


def test_platformio_cli():
    result = proc.exec_command(["pio", "--help"])
    assert result["returncode"] == 0
    # pylint: disable=unsupported-membership-test
    assert "Usage: pio [OPTIONS] COMMAND [ARGS]..." in result["out"]


def test_exec_command_closes_pipes_when_program_is_missing(tmp_path):
    # a reader thread left behind keeps the Python process from exiting
    pipes = [proc.LineBufferedAsyncPipe(lambda line: None) for _ in range(2)]
    try:
        with pytest.raises(OSError):
            proc.exec_command(
                [str(tmp_path / "missing")], stdout=pipes[0], stderr=pipes[1]
            )
        assert not any(pipe._thread.is_alive() for pipe in pipes)
    finally:
        for pipe in pipes:
            if pipe._thread.is_alive():
                pipe.close()


def test_ping_internet_ips():
    for host in __check_internet_hosts__:
        requests.get("http://%s" % host, allow_redirects=False, timeout=2)


def test_api_internet_offline(without_internet, isolated_pio_core):
    regclient = RegistryClient()
    with pytest.raises(http.InternetConnectionError):
        regclient.fetch_json_data("get", "/v3/search")


@pytest.fixture
def fresh_internet_check():
    # `_internet_on` is memoized for 10 s; don't let other tests see the patched result
    http._internet_on.reset()  # pylint: disable=no-member
    yield
    http._internet_on.reset()  # pylint: disable=no-member


@pytest.mark.usefixtures("fresh_internet_check")
def test_internet_check_reports_offline(monkeypatch):
    # every host fails over TCP and over the HTTPS fallback (issue #4980)
    def _fail_connect(*args, **kwargs):
        raise OSError("Network is unreachable")

    def _fail_request(*args, **kwargs):
        raise requests.exceptions.ConnectionError("Network is unreachable")

    monkeypatch.setattr(http.socket, "create_connection", _fail_connect)
    monkeypatch.setattr(http.requests, "get", _fail_request)
    assert http._internet_on() is False
    with pytest.raises(http.InternetConnectionError):
        http.ensure_internet_on(raise_exception=True)


@pytest.mark.usefixtures("fresh_internet_check")
def test_internet_check_keeps_default_socket_timeout(monkeypatch):
    timeouts = []

    def _connect(address, timeout=None, **kwargs):
        timeouts.append(timeout)
        return socket.socket()

    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.lower(), raising=False)
    monkeypatch.setattr(http.socket, "create_connection", _connect)
    default_timeout = socket.getdefaulttimeout()
    assert http._internet_on() is True
    assert socket.getdefaulttimeout() == default_timeout
    assert timeouts and timeouts[0] is not None


def test_api_all_endpoints_fail(monkeypatch):
    # the error names the cause and the host instead of an empty message
    def _fail_request(session, method, url, *args, **kwargs):
        raise requests.exceptions.ConnectionError(
            "Connection refused by %s" % session._x_base_url
        )

    monkeypatch.setattr(http, "ensure_internet_on", lambda **kwargs: True)
    monkeypatch.setattr(http.HTTPSession, "request", _fail_request)
    client = http.HTTPClient(
        ["https://first.example.com", "https://second.example.com"]
    )
    with pytest.raises(http.HTTPClientError) as exc_info:
        client.send_request("get", "/v3/search")
    assert str(exc_info.value) == (
        "Could not connect to second.example.com: "
        "Connection refused by https://second.example.com"
    )
    assert exc_info.value.response is None
    assert isinstance(exc_info.value.__cause__, requests.exceptions.ConnectionError)


def test_api_cache(monkeypatch, isolated_pio_core):
    regclient = RegistryClient()
    api_kwargs = {"method": "get", "path": "/v3/search", "x_cache_valid": "10s"}
    result = regclient.fetch_json_data(**api_kwargs)
    assert result and "total" in result
    monkeypatch.setattr(http, "_internet_on", lambda: False)
    assert regclient.fetch_json_data(**api_kwargs) == result


@pytest.fixture
def no_ai_agent(monkeypatch, tmp_path):
    # Tests must not depend on the agent running the suite (e.g. Codex).
    for _, markers in proc.AI_AGENT_MARKERS:
        for marker in markers:
            monkeypatch.delenv(marker.partition("=")[0], raising=False)
    monkeypatch.delenv("AI_AGENT", raising=False)
    monkeypatch.delenv("AGENT", raising=False)
    monkeypatch.setattr(proc, "DEVIN_MARKER_FILE", str(tmp_path / ".devin"))


def _set_env_marker(monkeypatch, marker):
    name, sep, value = marker.partition("=")
    monkeypatch.setenv(name, value if sep else "1")


@pytest.mark.parametrize(
    "name,marker",
    [(name, marker) for name, markers in proc.AI_AGENT_MARKERS for marker in markers],
)
@pytest.mark.usefixtures("no_ai_agent")
def test_ai_agent_marker(monkeypatch, name, marker):
    _set_env_marker(monkeypatch, marker)
    assert proc.get_ai_agent() == name


@pytest.mark.usefixtures("no_ai_agent")
def test_ai_agent_devin(tmp_path):
    (tmp_path / ".devin").touch()
    assert proc.get_ai_agent() == "devin"


@pytest.mark.parametrize(
    "markers,expected",
    [
        (["CLAUDE_CODE_IS_COWORK", "CLAUDECODE"], "cowork"),
        (["CODEBUDDY", "CLAUDECODE"], "codebuddy"),
        (["KILO", "OPENCODE"], "kilo-code"),
        (["QWEN_CODE", "GEMINI_CLI"], "qwen-code"),
    ],
)
@pytest.mark.usefixtures("no_ai_agent")
def test_ai_agent_order(monkeypatch, markers, expected):
    for marker in markers:
        _set_env_marker(monkeypatch, marker)
    assert proc.get_ai_agent() == expected


@pytest.mark.usefixtures("no_ai_agent")
def test_ai_agent_not_detected(monkeypatch):
    assert proc.get_ai_agent() is None
    monkeypatch.setenv("CLAUDECODE", "")
    monkeypatch.setenv("AGENT", "1")
    monkeypatch.setenv("AI_AGENT", "  ")
    assert proc.get_ai_agent() is None


@pytest.mark.usefixtures("no_ai_agent")
def test_ai_agent_value_marker_is_exact(monkeypatch):
    monkeypatch.setenv("CURSOR_EXTENSION_HOST_ROLE", "user")
    monkeypatch.setenv("AGENT", "goose-fork")
    assert proc.get_ai_agent() is None


@pytest.mark.usefixtures("no_ai_agent")
def test_ai_agent_fallback(monkeypatch):
    monkeypatch.setenv("AI_AGENT", " claude-code_2.1.3_agent ")
    assert proc.get_ai_agent() == "claude-code_2.1.3_agent"
    monkeypatch.setenv("AI_AGENT", "my agent/v1@corp")
    assert proc.get_ai_agent() == "my-agent-v1@corp"
    monkeypatch.setenv("AI_AGENT", "x" * 100)
    assert proc.get_ai_agent() == "x" * 64
    monkeypatch.setenv("CLAUDECODE", "1")
    assert proc.get_ai_agent() == "claude-code"


@pytest.mark.usefixtures("no_ai_agent")
def test_detected_agent_is_not_added_to_user_agent(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")

    assert proc.get_ai_agent() == "claude-code"
    assert "Agent/" not in app.get_user_agent()


def test_internet_check_reaches_registry_when_github_is_blocked(monkeypatch):
    def _connect(address, timeout=None, **kwargs):
        if address[0] not in __registry_mirror_hosts__:
            raise OSError("blocked")
        return socket.socket()

    def _fail_request(*args, **kwargs):
        raise requests.exceptions.ConnectionError("blocked")

    monkeypatch.setattr(http, "is_proxy_set", lambda: False)
    monkeypatch.setattr(http.socket, "create_connection", _connect)
    monkeypatch.setattr(http.requests, "get", _fail_request)
    http._internet_on.reset()  # pylint: disable=no-member
    try:
        assert http._internet_on() is True
    finally:
        http._internet_on.reset()  # pylint: disable=no-member
