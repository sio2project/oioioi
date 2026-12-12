import re

from django import forms
from django.template.loader import render_to_string

from oioioi.base.tests import TestCase


class ChoicesForm(forms.Form):
    single = forms.ChoiceField(choices=[(1, "Red"), (2, "Green"), (3, "Blue")], widget=forms.RadioSelect)
    multi = forms.MultipleChoiceField(choices=[(1, "One"), (2, "Two"), (3, "Three")], widget=forms.CheckboxSelectMultiple)
    name = forms.CharField()


class TestChoiceFieldsInFormTemplates(TestCase):
    """Radio and checkbox lists in ``ingredients/form.html`` and ``form-horizontal.html`` (#1047)."""

    templates = ["ingredients/form.html", "ingredients/form-horizontal.html"]

    def _inputs(self, template, form):
        """``{(field name, value): <input> tag}`` for the choice fields of the rendered form."""
        inputs = {}
        for tag in re.findall(r"<input[^>]*>", render_to_string(template, {"form": form})):
            name = re.search(r'name="(single|multi)"', tag)
            if name:
                inputs[(name.group(1), re.search(r'value="([^"]*)"', tag).group(1))] = tag
        return inputs

    def _checked(self, inputs):
        return {key for key, tag in inputs.items() if re.search(r"\bchecked\b", tag)}

    def test_input_types(self):
        for template in self.templates:
            with self.subTest(template=template):
                inputs = self._inputs(template, ChoicesForm())
                self.assertTrue(all('type="radio"' in inputs[("single", value)] for value in "123"))
                self.assertTrue(all('type="checkbox"' in inputs[("multi", value)] for value in "123"))

    def test_stored_values_are_checked(self):
        for template in self.templates:
            with self.subTest(template=template):
                inputs = self._inputs(template, ChoicesForm(initial={"single": 2, "multi": [1, 3]}))
                self.assertEqual(self._checked(inputs), {("single", "2"), ("multi", "1"), ("multi", "3")})

    def test_choices_kept_after_validation_error(self):
        for template in self.templates:
            with self.subTest(template=template):
                form = ChoicesForm(data={"single": "2", "multi": ["1", "3"]})
                self.assertFalse(form.is_valid())  # "name" is missing
                self.assertEqual(self._checked(self._inputs(template, form)), {("single", "2"), ("multi", "1"), ("multi", "3")})

    def test_disabled_field(self):
        for template in self.templates:
            with self.subTest(template=template):
                form = ChoicesForm(initial={"single": 2})
                form.fields["single"].disabled = True
                inputs = self._inputs(template, form)
                self.assertTrue(all(re.search(r"\bdisabled\b", inputs[("single", value)]) for value in "123"))
                self.assertFalse(any(re.search(r"\bdisabled\b", inputs[("multi", value)]) for value in "123"))
