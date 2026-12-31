"""Checks what people type. Every message says what to do about it."""

import re

from django import forms

from .aws.regions import regions
from .aws.types import NewQueue

MAX_BODY = 1024 * 1024
DELAYS = [(0, "Send now"), (10, "10 seconds"), (60, "1 minute"), (300, "5 minutes"), (900, "15 minutes")]
# SQS rejects any other control character.
NOT_ALLOWED = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")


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


class SendForm(forms.Form):
    body = forms.CharField(strip=False, error_messages={"required": "Type something to send."})
    copies = forms.IntegerField(
        min_value=1,
        max_value=10000,
        error_messages=dict.fromkeys(("required", "invalid", "min_value", "max_value"), "Send 1 to 10,000 copies."),
    )
    delay = forms.TypedChoiceField(choices=DELAYS, coerce=int, required=False, empty_value=0)
    group = forms.CharField(required=False, max_length=128)

    def clean_body(self):
        # Browsers send Windows line endings from a text box.
        body = self.cleaned_data["body"].replace("\r\n", "\n")
        if not body.strip():
            raise forms.ValidationError("Type something to send.")
        if len(body.encode(errors="replace")) > MAX_BODY:
            raise forms.ValidationError("That’s over 1 MB, the most SQS takes in one message.")
        if NOT_ALLOWED.search(body):
            raise forms.ValidationError("The message has a hidden character SQS doesn’t accept. Try retyping it.")
        return body

    def clean_group(self):
        group = self.cleaned_data["group"]
        if group and not re.fullmatch(r"[\w!\"#$%&'()*+,\-./:;<=>?@\[\\\]^`{|}~]+", group, re.ASCII):
            raise forms.ValidationError("A group name can’t have spaces or accents.")
        return group


class NewQueueForm(forms.Form):
    name = forms.CharField(max_length=80, error_messages={"required": "Give the queue a name."})
    order = forms.ChoiceField(choices=[("standard", ""), ("fifo", "")])
    set_aside = forms.BooleanField(required=False)
    visibility = forms.TypedChoiceField(
        choices=[
            (30, "30 seconds"),
            (60, "1 minute"),
            (120, "2 minutes"),
            (300, "5 minutes"),
            (900, "15 minutes"),
            (3600, "1 hour"),
            (43200, "12 hours"),
        ],
        coerce=int,
    )
    retention = forms.TypedChoiceField(
        choices=[(86400, "1 day"), (345600, "4 days"), (604800, "7 days"), (1209600, "14 days")],
        coerce=int,
        initial=345600,
    )

    def clean(self):
        data = super().clean()
        name = data.get("name", "").removesuffix(".fifo")
        # Leave room for "-failed" and ".fifo" inside the 80 characters SQS allows.
        if name and not re.fullmatch(r"[\w-]{1,68}", name, re.ASCII):
            self.add_error("name", "Use up to 68 letters, numbers, dashes and underscores.")
        data["name"] = name + (".fifo" if data.get("order") == "fifo" else "")
        return data

    def new_queue(self) -> NewQueue:
        data = self.cleaned_data
        return NewQueue(
            name=data["name"],
            visibility=data["visibility"],
            retention=data["retention"],
            max_receives=3 if data["set_aside"] else 0,
        )
