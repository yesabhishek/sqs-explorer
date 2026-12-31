"""Region names, from the list that ships with botocore, so new regions appear on upgrade."""

import re
from functools import cache

from .gateway import LOADER

PUBLIC = ("aws", "aws-cn", "aws-us-gov", "aws-eusc")


@cache
def regions() -> dict[str, str]:
    """Region code to name, such as 'us-east-1' to 'US East (N. Virginia)'."""
    found = {}
    for partition in LOADER.load_data("endpoints")["partitions"]:
        if partition["partition"] in PUBLIC:
            for code, info in sorted(partition["regions"].items(), key=lambda item: item[1]["description"]):
                found[code] = info["description"]
    return found


def short_name(code: str) -> str:
    """'N. Virginia' for 'us-east-1'."""
    name = regions().get(code, code)
    inside = re.search(r"\((.+)\)", name)
    return inside[1] if inside else name
