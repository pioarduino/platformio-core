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


def get_core_dependencies():
    return {
        "contrib-piohome": (
            "https://github.com/pioarduino/registry/releases/"
            "download/0.0.1/contrib-piohome-3.4.4.tar.gz"
        ),
        "tool-scons": (
            "https://github.com/pioarduino/scons/releases/"
            "download/4.11.1/scons-local-4.11.1.tar.gz"
        ),
    }
