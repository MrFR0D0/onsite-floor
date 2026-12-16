"""The description of a feature, as the application sees it."""

from dataclasses import dataclass

from fastapi import APIRouter


@dataclass(frozen=True, slots=True)
class Feature:
    """A self-contained part of the service that the application plugs in.

    Every feature package (`features/<name>/`) exposes one `Feature` in its `module.py`. The application knows
    nothing else about the feature's insides: it only includes the router. Plugins will use the same object.

    Attributes:
        name: Short unique name of the feature, for example `auth`.
        router: Routes of the feature. Each route path starts with `/api/<something>`.
    """

    name: str
    router: APIRouter
