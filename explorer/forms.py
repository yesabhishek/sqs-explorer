"""Checks what people type. Every message says what to do about it."""

import re

from django import forms

from .aws.regions import regions
from .aws.types import NewQueue


def first_error(form: forms.Form) -> str:
    return next(iter(form.errors.values()))[0]


class ConnectForm(forms.Form):
    name = forms.CharField(required=False, max_length=40)
    access_key = forms.CharField(
        max_length=128, error_messages={"required": "Add your access key ID. It starts with AKIA or ASIA."}
    )
    secret_key = forms.CharField(
        max_length=128,
        error_messages={"required": "Add your secret access key too. It’s the longer of the two."},
    )
    token = forms.CharField(required=False, max_length=4096)
    region = forms.ChoiceField(
        choices=lambda: list(regions().items()), error_messages={"invalid_choice": "Pick a region from the list."}
    )

    def clean_access_key(self):
        key = self.cleaned_data["access_key"].upper()
        if not re.fullmatch(r"A[KS]IA[A-Z0-9]{12,}", key):
            raise forms.ValidationError("That access key ID doesn’t look right. It should start with AKIA or ASIA.")
        return key

    def clean(self):
        data = super().clean()
        if data.get("access_key", "").startswith("ASIA") and not data.get("token"):
            self.add_error("token", "Keys that start with ASIA are temporary. Add the session token too.")
        return data

    def connection(self) -> dict:
        data = self.cleaned_data
        found = {key: data[key] for key in ("access_key", "secret_key", "region")}
        if data["token"]:
            found["token"] = data["token"]
        return {**found, "name": data["name"] or "My account"}
