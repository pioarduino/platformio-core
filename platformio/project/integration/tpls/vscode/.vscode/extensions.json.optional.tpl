% import json
% import os
% import re
%
% recommendations = set(["pioarduino.pioarduino-ide", "Jason2866.esp-decoder"])
% unwantedRecommendations = set(["ms-vscode.cpptools-extension-pack", "platformio.platformio-ide"])
% previous_json = os.path.join(project_dir, ".vscode", "extensions.json")
% if os.path.isfile(previous_json):
%   fp = open(previous_json)
%   contents = re.sub(r"^\s*//.*$", "", fp.read(), flags=re.M).strip()
%   fp.close()
%   if contents:
%       try:
%           data = json.loads(contents)
%           recommendations |= set(data.get("recommendations", []))
%           unwantedRecommendations |= set(data.get("unwantedRecommendations", []))
%       except ValueError:
%           pass
%       end
%   end
% end
{
    "recommendations": [
% for i, item in enumerate(sorted(recommendations)):
        "{{ item }}"{{ ("," if (i + 1) < len(recommendations) else "") }}
% end
    ],
    "unwantedRecommendations": [
% for i, item in enumerate(sorted(unwantedRecommendations)):
        "{{ item }}"{{ ("," if (i + 1) < len(unwantedRecommendations) else "") }}
% end
    ]
}
