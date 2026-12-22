"""The rules of permissions: how a code is written and what the permissions of a user allow."""

import re
from collections.abc import Collection

ALL_PERMISSIONS = "*"
"""The permission that stands for every other one, present and future."""

# The table `role_permissions` checks the same format, so a code that passes here can also be stored there.
_CODE = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


def check_permission_code(code: str) -> None:
    """Make sure that a permission an endpoint asks for is written as `<area>.<action>`, like `equipment.write`.

    `*` is refused too: it is something a role has, and an endpoint must say what exactly it needs.

    Raises:
        ValueError: When the code is written in any other way.
    """
    if _CODE.fullmatch(code) is None:
        msg = f"a permission must look like `equipment.write`, got {code!r}"
        raise ValueError(msg)


def is_allowed(permissions: Collection[str], required: str) -> bool:
    """Tell whether somebody with these permissions may do what needs the `required` one."""
    return ALL_PERMISSIONS in permissions or required in permissions
