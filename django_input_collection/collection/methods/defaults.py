from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from .base import InputMethod
from .form import FormFieldMethod


__all__ = [
    "CharMethod",
    "IntegerMethod",
    "FloatMethod",
    "DateMethod",
    "DateTimeMethod",
    "EvidenceMethod",
    "EVIDENCE_TYPE",
    "EVIDENCE_INPUT",
    "EVIDENCE_KINDS",
]

EVIDENCE_TYPE = "evidence"
EVIDENCE_INPUT = "Uploaded"  # what an evidence answer stores; its files are the answer
EVIDENCE_KINDS = ("photo", "video", "document")
_EVIDENCE_ERROR = _("An evidence question is answered by uploading a file.")


class CharMethod(InputMethod):
    cleaner = str  # FIXME: Definitely an encoding bug waiting to happen


class IntegerMethod(InputMethod):
    cleaner = int
    errors = {
        Exception: _("Please enter a valid integer."),
    }


class FloatMethod(InputMethod):
    cleaner = float
    errors = {
        Exception: _("Please enter a valid float."),
    }


class _TemporalMethod(FormFieldMethod):
    def clean(self, data):
        # Non-text API values must not reach the form field's string parser.
        if not isinstance(data, (str, date)):
            raise ValidationError(self.errors[ValidationError])
        return super().clean(data)

    def serialize(self, instrument, **kwargs):
        data = super().serialize(instrument, **kwargs)
        # Django supplies lazy date formats and an iterator for datetimes.
        data["input_formats"] = list(data["input_formats"])
        return data


class DateMethod(_TemporalMethod):
    data_type = "date"
    formfield = forms.DateField
    errors = {ValidationError: _("Please enter a valid date.")}


class DateTimeMethod(_TemporalMethod):
    data_type = "datetime"
    formfield = forms.DateTimeField
    errors = {ValidationError: _("Please enter a valid date and time.")}


class EvidenceMethod(InputMethod):
    """An evidence question: no value to type or choose, only the marker that files arrived."""

    errors = {
        ValidationError: _EVIDENCE_ERROR,
    }

    def clean(self, data):
        if data != EVIDENCE_INPUT:
            raise ValidationError(_EVIDENCE_ERROR)
        return data
