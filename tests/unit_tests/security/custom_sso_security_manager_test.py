# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.
import ast
import logging
from pathlib import Path
from typing import Any

from superset.custom_sso_security_manager import CustomSsoSecurityManager

REPO_ROOT = Path(__file__).resolve().parents[3]


def _get_top_level_bool_assignment(file_path: Path, name: str) -> Any:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    values: list[Any] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    values.append(ast.literal_eval(node.value))
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            values.append(ast.literal_eval(node.value))
    assert values, f"{name} not assigned in {file_path}"
    return values[-1]


def test_auth_user_db_is_disallowed(caplog: Any) -> None:
    sm = CustomSsoSecurityManager.__new__(CustomSsoSecurityManager)
    with caplog.at_level(logging.WARNING, logger="superset.custom_sso_security_manager"):
        result = sm.auth_user_db("admin", "secret")

    assert result is None
    assert "Rejected DB provider authentication attempt for username=admin" in caplog.text


def test_multi_provider_api_login_disabled_in_configs() -> None:
    for rel_path in (
        "superset/config.py",
        "docker/pythonpath_dev/superset_config.py",
    ):
        value = _get_top_level_bool_assignment(
            REPO_ROOT / rel_path,
            "AUTH_API_LOGIN_ALLOW_MULTIPLE_PROVIDERS",
        )
        assert value is False, f"Expected False in {rel_path}, got {value!r}"
