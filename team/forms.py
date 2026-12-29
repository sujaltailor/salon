from django import forms
from django.contrib.auth import get_user_model, password_validation

from catalog.models import Specialty

User = get_user_model()


class StaffAccountForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    mobile_number = forms.CharField(max_length=20, required=False)
    full_name = forms.CharField(max_length=150, required=False)
    password = forms.CharField(strip=False)
    specialty_ids = forms.ModelMultipleChoiceField(
        queryset=Specialty.objects.filter(is_active=True),
        required=False,
    )

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("That username is unavailable.")
        return username

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("That email address is already registered.")
        return email

    def clean_mobile_number(self):
        mobile = self.cleaned_data.get("mobile_number", "").strip()
        if mobile and User.objects.filter(mobile_number=mobile).exists():
            raise forms.ValidationError("That mobile number is already registered.")
        return mobile

    def clean_password(self):
        password = self.cleaned_data["password"]
        password_validation.validate_password(password)
        return password


class StaffConversionForm(forms.Form):
    full_name = forms.CharField(max_length=150, required=False)
    mobile_number = forms.CharField(max_length=20, required=False)
    specialty_ids = forms.ModelMultipleChoiceField(
        queryset=Specialty.objects.filter(is_active=True),
        required=False,
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_mobile_number(self):
        mobile = self.cleaned_data.get("mobile_number", "").strip()
        if mobile and User.objects.exclude(pk=self.user.pk).filter(
            mobile_number=mobile
        ).exists():
            raise forms.ValidationError("That mobile number is already registered.")
        return mobile
