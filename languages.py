"""Language requirements shared by the model router and task scheduler."""

from typing import Annotated

from pydantic import Field

Tag = Annotated[
    str, Field(pattern=r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8}){0,4}$", max_length=35)
]


def supports(offered, required):
    capability = {tag.casefold() for tag in offered}
    for target in required:
        if not target:
            continue
        tag = target.casefold()
        if tag not in capability and tag.split("-", 1)[0] not in capability:
            return False
    return True


def technologies(offered, required):
    capability = {tag.casefold() for tag in offered}
    return all(tag.casefold() in capability for tag in required)
