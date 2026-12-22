"""The entry point of the `auth` feature: the one object the application needs from it."""

from onsite_floor.core.feature import Feature
from onsite_floor.features.auth.presentation.router import router

auth_feature = Feature(name="auth", router=router)
