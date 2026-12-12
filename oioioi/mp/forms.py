import datetime

from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator
from django.forms import ValidationError
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

from oioioi.mp.models import USES_AI_CHOICES, USES_AI_PROMPT, MP2025Registration, MP2026Registration, MPRegistration
from oioioi.oi.forms import SchoolSelect


class MPRegistrationForm(forms.ModelForm):
    class Meta:
        model = MPRegistration
        exclude = ["participant"]

    def set_terms_accepted_text(self, terms_accepted_phrase):
        if terms_accepted_phrase is None:
            self.fields["terms_accepted"].label = _(
                "I declare that I have read the contest rules and the technical arrangements. I fully understand them and accept them unconditionally."
            )
        else:
            self.fields["terms_accepted"].label = mark_safe(terms_accepted_phrase.text)

    def clean_terms_accepted(self):
        if not self.cleaned_data["terms_accepted"]:
            raise ValidationError(_("Terms not accepted"))
        return True


class MP2025RegistrationForm(MPRegistrationForm):
    class Media:
        js = ("oi/reg.js",)

    class Meta:
        model = MP2025Registration
        exclude = ["participant"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        this_year = datetime.date.today().year
        self.fields["birth_year"].validators.extend(
            [
                MinValueValidator(this_year - 100),
                MaxValueValidator(this_year),
            ]
        )
        self.fields["school"].widget = SchoolSelect()
        self.fields["school"].label += f" ({_('optional')})"
        self.fields["teacher"].label += f" ({_('optional')})"


class MP2026RegistrationForm(MP2025RegistrationForm):
    # Participants can't change their AI declaration once registered.
    lock_uses_ai = True

    class Meta(MP2025RegistrationForm.Meta):
        model = MP2026Registration

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        field = self.fields["uses_ai"]
        field.widget = forms.RadioSelect()
        field.choices = USES_AI_CHOICES
        field.label = USES_AI_PROMPT
        if self.lock_uses_ai and self.instance.pk:
            field.disabled = True

    def set_uses_ai_texts(self, uses_ai_phrase):
        if uses_ai_phrase is None:
            return
        field = self.fields["uses_ai"]
        if uses_ai_phrase.prompt_text:
            field.label = uses_ai_phrase.prompt_text
        default_label = dict(USES_AI_CHOICES)  # option value (False / True) -> its default text
        field.choices = [
            (False, uses_ai_phrase.no_ai_text or default_label[False]),
            (True, uses_ai_phrase.ai_text or default_label[True]),
        ]


class MP2026RegistrationAdminForm(MP2026RegistrationForm):
    # Contest admins may correct a participant's AI declaration.
    lock_uses_ai = False
