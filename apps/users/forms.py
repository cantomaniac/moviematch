"""Admin forms for the custom user model.

Django's built-in user forms are written for a model with a ``username`` field,
so the admin needs versions that use ``email`` instead.
"""

from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm

from .models import User


class UserAdminCreationForm(AdminUserCreationForm):
    class Meta:
        model = User
        fields = ("email",)


class UserAdminChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = ("email", "display_name", "country", "streaming_services")
