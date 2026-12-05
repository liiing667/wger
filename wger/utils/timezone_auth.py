# This file is part of wger Workout Manager.
#
# wger Workout Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# wger Workout Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License

# Django
from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone

# Third Party
from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import (
    AuthenticationFailed,
    PermissionDenied,
)
from rest_framework.permissions import SAFE_METHODS
from rest_framework_simplejwt.authentication import JWTAuthentication


def activate_user_timezone(user) -> None:
    """
    Activates the user's timezone for the rest of the request

    TimezoneMiddleware runs before DRF resolves token credentials and only
    sees the session user, so a token-authenticated request would otherwise
    run in the instance zone: the same date filter would answer differently
    depending on how the caller logged in.
    """
    # Best effort, rendering comfort must never break authentication: a JWT
    # can outlive its user's profile
    try:
        timezone.activate(user.userprofile.zone_info)
    except ObjectDoesNotExist:
        timezone.deactivate()


class TimezoneActivationMixin:
    """Activates the authenticated user's timezone, see activate_user_timezone"""

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None:
            activate_user_timezone(result[0])
        return result


class TimezoneTokenAuthentication(TimezoneActivationMixin, TokenAuthentication):
    """
    Token authentication that also accepts a rotated key during its read-only grace period
    """

    def authenticate(self, request):
        self._request = request
        return super().authenticate(request)

    def authenticate_credentials(self, key):
        try:
            return super().authenticate_credentials(key)
        except AuthenticationFailed:
            # Imported lazily: the model module imports settings and other apps,
            # and this authentication class is loaded very early.
            from wger.core.models import RetiredApiToken

            retired = (
                RetiredApiToken.objects.select_related('user')
                .filter(
                    key=key,
                    read_only_until__gt=timezone.now(),
                )
                .first()
            )
            if retired is None or not retired.user.is_active:
                raise

            # Clients may keep reading with the old credential while the
            # downstream service and the client finish the release.
            request = getattr(self, '_request', None)
            if request is None or request.method not in SAFE_METHODS:
                raise PermissionDenied(
                    'This API key was rotated and is read-only during its grace period'
                )

            return retired.user, retired


class TimezoneJWTAuthentication(TimezoneActivationMixin, JWTAuthentication):
    pass


class TimezoneJWTScheme(SimpleJWTScheme):
    """
    Keeps the jwtAuth entry in the schema: the simplejwt extension targets the
    original class and does not match subclasses
    """

    target_class = 'wger.utils.timezone_auth.TimezoneJWTAuthentication'
