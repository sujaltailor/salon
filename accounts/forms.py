from django import forms
from django.contrib.auth import get_user_model, password_validation

from .validators import validate_profile_image

User = get_user_model()


class CustomerRegistrationForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    mobile_number = forms.CharField(max_length=20)
    password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    confirm_password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("That username is unavailable.")
        return username

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("That email address is already registered.")
        return email

    def clean_mobile_number(self):
        mobile = self.cleaned_data["mobile_number"].strip()
        if not mobile:
            raise forms.ValidationError("Enter a mobile number.")
        if User.objects.filter(mobile_number=mobile).exists():
            raise forms.ValidationError("That mobile number is already registered.")
        return mobile

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")
        if password and confirm_password and password != confirm_password:
            self.add_error("confirm_password", "The passwords do not match.")
        if password:
            try:
                password_validation.validate_password(password)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return cleaned_data


class ProfileUpdateForm(forms.Form):
    username = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(required=False)
    mobile_number = forms.CharField(max_length=20, required=False)
    full_name = forms.CharField(max_length=150, required=False)
    profile_image = forms.ImageField(required=False, validators=[validate_profile_image])

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_username(self):
        username = self.cleaned_data.get("username")
        if username and User.objects.exclude(pk=self.user.pk).filter(
            username__iexact=username
        ).exists():
            raise forms.ValidationError("That username is unavailable.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get("email")
        if email:
            email = email.strip().lower()
        if email and User.objects.exclude(pk=self.user.pk).filter(
            email__iexact=email
        ).exists():
            raise forms.ValidationError("That email address is already registered.")
        return email

    def clean_mobile_number(self):
        mobile = self.cleaned_data.get("mobile_number", "").strip()
        if not mobile:
            return mobile
        if mobile and User.objects.exclude(pk=self.user.pk).filter(
            mobile_number=mobile
        ).exists():
            raise forms.ValidationError("That mobile number is already registered.")
        return mobile


class PasswordChangeForm(forms.Form):
    current_password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    new_password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    confirm_password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        password = self.cleaned_data["current_password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("The current password is incorrect.")
        return password

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("new_password")
        confirmation = cleaned_data.get("confirm_password")
        if password and confirmation and password != confirmation:
            self.add_error("confirm_password", "The passwords do not match.")
        if password:
            try:
                password_validation.validate_password(password, self.user)
            except forms.ValidationError as exc:
                self.add_error("new_password", exc)
        return cleaned_data


class PasswordResetForm(forms.Form):
    new_password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    confirm_password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("new_password")
        confirmation = cleaned_data.get("confirm_password")
        if password and confirmation and password != confirmation:
            self.add_error("confirm_password", "The passwords do not match.")
        if password:
            try:
                password_validation.validate_password(password, self.user)
            except forms.ValidationError as exc:
                self.add_error("new_password", exc)
        return cleaned_data
