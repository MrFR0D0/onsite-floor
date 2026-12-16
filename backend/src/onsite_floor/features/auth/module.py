"""The entry point of the `auth` feature: the one object the application needs from it."""

from fastapi import APIRouter

from onsite_floor.core.feature import Feature

router = APIRouter(prefix="/api/auth", tags=["auth"])

auth_feature = Feature(name="auth", router=router)
