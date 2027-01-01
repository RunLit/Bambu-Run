"""WSGI config for Bambu Run standalone deployment."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "standalone.settings")

application = get_wsgi_application()

# Read-only deployments (SESSION_ENGINE=signed_cookies) point at a database
# whose user has no write access. Django writes to auth_user.last_login on
# every successful login by default, which would error out against such a
# user and break login entirely — so skip that write here.
from django.conf import settings  # noqa: E402

if settings.SESSION_ENGINE == "django.contrib.sessions.backends.signed_cookies":
    from django.contrib.auth.models import update_last_login
    from django.contrib.auth.signals import user_logged_in

    user_logged_in.disconnect(update_last_login, dispatch_uid="update_last_login")

    # Django's check_password() transparently re-hashes and saves the password
    # whenever it decides the stored hash's hasher/iteration count is outdated.
    # Against a read-only DB user that write fails with "permission denied for
    # table auth_user" and breaks login entirely — so drop the setter that
    # would trigger it, leaving verification itself untouched.
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.hashers import check_password as _check_password

    def _check_password_read_only(self, raw_password):
        return _check_password(raw_password, self.password)

    AbstractBaseUser.check_password = _check_password_read_only
