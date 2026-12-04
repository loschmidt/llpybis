#   Copyright ETH 2018 - 2024 Zürich, Scientific IT Services
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#        http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.
#
"""pybis's ``ServerInformation`` and ``Attachment``.

Adapted from pybis ``api-openbis-python3-pybis/src/python/pybis/pybis.py`` (``ServerInformation``)
and ``attachment.py`` (``Attachment``) in the openBIS repository
https://sissource.ethz.ch/sispub/openbis, commit ``f9a29a8fcf72b93c127aa6d04357fe260b0b1763``.
Modified: ``ServerInformation`` is a ``dict`` of the reformatted server answer, so code reading it
as the plain dict ``get_server_information()`` used to return keeps working.
"""

from __future__ import annotations

import base64
import os
from typing import Any

ATTRS = (
    "api_version",
    "archiving_configured",
    "authentication_service",
    "authentication_service.switch_aai.label",
    "authentication_service.switch_aai.link",
    "create_continuous_sample_codes",
    "enabled_technologies",
    "openbis_version",
    "openbis_support_email",
    "personal_access_tokens_enabled",
    "personal_access_tokens_max_validity_period",
    "personal_access_tokens_validity_warning_period",
    "project_samples_enabled",
)


class ServerInformation(dict[str, Any]):
    """What ``getServerInformation`` reports. ``info.api_version`` reads key ``api-version``."""

    def __init__(self, info: dict[str, Any]) -> None:
        super().__init__(_reformat(dict(info)))
        self.attrs = list(ATTRS)

    def __dir__(self) -> list[str]:
        return list(self.attrs)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return self.get(name.replace("_", "-"))

    def get_service_props(self) -> dict[str, str]:
        """The AS ``service.properties``, when the server exposes them."""
        result: dict[str, str] = {}
        if "as-service-properties" in self:
            props = str(self["as-service-properties"]).split("\n")[1:]
            result = {"_resolution_date": props[0]}
            for prop in props[1:]:
                split = prop.split("=")
                if len(split) > 1:
                    result[split[0]] = "=".join(split[1:])
        return result

    def get_major_version(self) -> int:
        return int(str(self["api-version"]).split(".")[0])

    def get_minor_version(self) -> int:
        return int(str(self["api-version"]).split(".")[1])

    def is_openbis_1605(self) -> bool:
        return (self.get_major_version() == 3) and (self.get_minor_version() <= 2)

    def is_openbis_1806(self) -> bool:
        return (self.get_major_version() == 3) and (self.get_minor_version() >= 5)

    def is_version_greater_than(self, major: int, minor: int) -> bool:
        """Whether the server's API version is above ``major.minor``."""
        current_major = self.get_major_version()
        current_minor = self.get_minor_version()
        return (current_major == major and current_minor > minor) or current_major > major

    def _repr_html_(self) -> str:
        rows = "".join(
            f"<tr> <td>{attr}</td> <td>{getattr(self, attr, '')}</td> </tr>" for attr in self.attrs
        )
        return (
            '<table border="1" class="dataframe"><thead><tr style="text-align: right;">'
            f"<th>attribute</th><th>value</th></tr></thead><tbody>{rows}</tbody></table>"
        )


def _reformat(info: dict[str, Any]) -> dict[str, Any]:
    for bool_field in (
        "archiving-configured", "project-samples-enabled", "personal-access-tokens-enabled",
    ):
        if bool_field in info:
            info[bool_field] = info[bool_field] == "true"
    if "enabled-technologies" in info:
        info["enabled-technologies"] = [
            item.strip() for item in str(info["enabled-technologies"]).split(",")
        ]
    for int_field in (
        "personal-access-tokens-max-validity-period",
        "personal-access-tokens-validity-warning-period",
    ):
        if int_field in info:
            info[int_field] = int(info[int_field])
    info["openbis-support-email"] = info.get("openbis.support.email", "")
    info.pop("openbis.support.email", "")
    return info


class Attachment:
    """A local file to attach to a sample, experiment or project."""

    def __init__(
        self, filename: str, title: str | None = None, description: str | None = None
    ) -> None:
        if not os.path.exists(filename):
            raise ValueError(f"File not found: {filename}")
        self.fileName = filename
        self.title = title
        self.description = description

    def get_data_short(self) -> dict[str, Any]:
        return {"fileName": self.fileName, "title": self.title, "description": self.description}

    def get_data(self) -> dict[str, Any]:
        """The ``AttachmentCreation`` JSON, content base64-encoded."""
        with open(self.fileName, "rb") as handle:
            content = base64.b64encode(handle.read()).decode()
        return {
            **self.get_data_short(),
            "content": content,
            "@type": "as.dto.attachment.create.AttachmentCreation",
        }
