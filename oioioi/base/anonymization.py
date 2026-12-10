"""Rules for anonymizing a copy of the database (``manage.py anonymize``).

Every app that stores data which may identify a person describes it in its own
``anonymization.py`` module, which is imported by :func:`autodiscover`::

    from oioioi.base.anonymization import KEEP, TEXT, Const, Pseudonym, register

    register(
        "oi.OIRegistration",
        {
            "address": Pseudonym("Street {pk}"),
            "birthday": Const(datetime.date(2000, 1, 1)),
            "t_shirt_size": KEEP,
        },
    )
    register("ipdnsauth.IpToUser", delete=True)

A model is either deleted as a whole or has its fields rewritten in place with
bulk ``UPDATE`` statements. :func:`unclassified_fields` lists every field which
looks like it may hold personal data (by its type or name) and has no rule;
``manage.py anonymize`` refuses to run while there are any, and
``oioioi.base.tests.test_anonymization`` fails on them.

Deployments with apps outside this repository register rules for them in the
same way.
"""

import re
import secrets
from dataclasses import dataclass, field
from typing import Any

from django.apps import apps
from django.db import models
from django.db.models import CharField, Value
from django.db.models.functions import Cast, Concat, Left
from django.utils.module_loading import autodiscover_modules

# Field types that never hold personal data, even though they subclass CharField.
NON_PERSONAL_FIELD_TYPES = (
    "oioioi.contests.fields.ScoreField",
    "oioioi.base.utils.color.ColorField",
)

# Field types whose values may hold personal data.
PERSONAL_FIELD_TYPES = (
    models.CharField,
    models.TextField,
    models.GenericIPAddressField,
    models.JSONField,
    models.BinaryField,
    models.FileField,
)

# Field names which suggest personal data, whatever the type (e.g. ``birth_year``).
PERSONAL_NAME_RE = re.compile(r"(^|_)(name|e?mail|phone|address|postal|city|birth\w*|gender|sex|pesel|ip|school|teacher)(_|$)")


@dataclass
class AnonymizationContext:
    """Options of one anonymization run, available to rules."""

    keep_usernames: frozenset = frozenset()
    token: str = field(default_factory=lambda: secrets.token_hex(4))


class Strategy:
    """How to rewrite one field.

    ``preserve_empty`` leaves empty strings and NULLs as they are, so that
    optional fields stay optional.
    """

    preserve_empty = False

    def expression(self, model, model_field, ctx):
        raise NotImplementedError

    def describe(self):
        return type(self).__name__


class Keep(Strategy):
    """The field holds no personal data and is left as it is."""

    def describe(self):
        return "keep"


class Const(Strategy):
    """Replace every value with a constant."""

    def __init__(self, value, preserve_empty=False):
        self.value = value
        self.preserve_empty = preserve_empty

    def expression(self, model, model_field, ctx):
        return Value(self.value, output_field=model_field)

    def describe(self):
        return f"const {self.value!r}"


class Pseudonym(Strategy):
    """Replace every value with a string derived from the primary key.

    ``fmt`` may contain ``{pk}``, ``{field}`` (field name) and ``{model}``
    (model name), e.g. ``"user{pk}"``. The result is cut to the field's
    ``max_length``.
    """

    def __init__(self, fmt, preserve_empty=False):
        self.fmt = fmt
        self.preserve_empty = preserve_empty

    def expression(self, model, model_field, ctx):
        return _format_expression(self.fmt, model, model_field)

    def describe(self):
        return f"pseudonym {self.fmt!r}"


class Expression(Strategy):
    """Replace every value with the result of a custom database expression.

    ``func`` is called with ``(model, model_field, ctx)``.
    """

    def __init__(self, func, preserve_empty=False):
        self.func = func
        self.preserve_empty = preserve_empty

    def expression(self, model, model_field, ctx):
        return self.func(model, model_field, ctx)

    def describe(self):
        return "expression"


KEEP = Keep()
BLANK = Const("")
NULL = Const(None)
# Default for free text written by users or by the jury about users.
TEXT = Pseudonym("Anonymized {field} #{pk}", preserve_empty=True)


def _format_expression(fmt, model, model_field):
    fmt = fmt.replace("{field}", model_field.name).replace("{model}", model.__name__)
    parts = fmt.split("{pk}")
    pieces = []
    for i, part in enumerate(parts):
        if part:
            pieces.append(Value(part, output_field=CharField()))
        if i < len(parts) - 1:
            pieces.append(Cast("pk", output_field=CharField()))
    if len(pieces) == 1:
        expr = pieces[0]
    else:
        expr = Concat(*pieces, output_field=CharField())
    max_length = getattr(model_field, "max_length", None)
    if max_length and isinstance(model_field, models.CharField):
        expr = Left(expr, max_length)
    return expr


@dataclass
class ModelRule:
    label: str
    fields: dict[str, Strategy]
    delete: bool = False
    queryset: Any = None  # callable (queryset, ctx) -> queryset

    @property
    def model(self):
        return apps.get_model(self.label)

    def get_queryset(self, ctx, using=None):
        qs = self.model._base_manager.using(using)
        if self.queryset is not None:
            qs = self.queryset(qs, ctx)
        return qs


_registry: dict[str, ModelRule] = {}


def _label(model):
    if isinstance(model, str):
        app_label, model_name = model.split(".")
        return f"{app_label}.{model_name.lower()}"
    return model._meta.label_lower


def register(model, fields=None, *, delete=False, queryset=None):
    """Registers anonymization rules for a model.

    ``model`` is a model class or an ``"app_label.ModelName"`` string; rules
    for models which are not installed are ignored, so rules for optional
    third-party apps can be registered unconditionally.

    Either ``delete=True`` (all rows are deleted, with ORM cascades) or
    ``fields``, a mapping from field name to a :class:`Strategy`.
    ``queryset`` optionally narrows the rows which are rewritten.
    """
    if delete and fields:
        raise ValueError("A model is either deleted or has field rules, not both")
    label = _label(model)
    if label in _registry:
        raise ValueError(f"Anonymization rules for {label} are already registered")
    _registry[label] = ModelRule(label=label, fields=dict(fields or {}), delete=delete, queryset=queryset)


def unregister(model):
    """Removes rules for a model, e.g. to replace them in a deployment-specific app."""
    _registry.pop(_label(model), None)


_discovered = False


def autodiscover():
    global _discovered
    if not _discovered:
        autodiscover_modules("anonymization")
        _discovered = True


def get_rules():
    """Returns rules for installed models, deletions first."""
    autodiscover()
    installed = {m._meta.label_lower for m in apps.get_models(include_auto_created=True)}
    rules = [rule for label, rule in _registry.items() if label in installed]
    return sorted(rules, key=lambda r: (not r.delete, r.label))


def _type_path(cls):
    return f"{cls.__module__}.{cls.__qualname__}"


def needs_rule(model_field):
    """Tells whether a field may hold personal data and so must be classified."""
    if model_field.primary_key or model_field.is_relation:
        return False
    if any(_type_path(cls) in NON_PERSONAL_FIELD_TYPES for cls in type(model_field).__mro__):
        return False
    if PERSONAL_NAME_RE.search(model_field.name) and not isinstance(model_field, models.BooleanField | models.DateTimeField):
        return True
    if model_field.choices:
        return False
    if isinstance(model_field, models.DateField) and not isinstance(model_field, models.DateTimeField):
        return True
    return isinstance(model_field, PERSONAL_FIELD_TYPES)


def _anonymized_models():
    for model in apps.get_models(include_auto_created=False):
        if model._meta.proxy or not model._meta.managed:
            continue
        yield model


def unclassified_fields():
    """Returns ``["app_label.Model.field", ...]`` for fields which may hold
    personal data and have no rule."""
    autodiscover()
    missing = []
    for model in _anonymized_models():
        rule = _registry.get(model._meta.label_lower)
        if rule is not None and rule.delete:
            continue
        for model_field in model._meta.local_concrete_fields:
            if needs_rule(model_field) and (rule is None or model_field.name not in rule.fields):
                missing.append(f"{model._meta.label}.{model_field.name}")
    return missing


def invalid_rules():
    """Returns descriptions of rules which name fields that do not exist."""
    errors = []
    for rule in get_rules():
        local = {f.name for f in rule.model._meta.local_concrete_fields}
        for name in rule.fields:
            if name not in local:
                errors.append(f"{rule.label}.{name}: no such field (rules must be registered for the model which defines the field)")
    return errors


def _is_unique(model, model_field):
    if model_field.unique:
        return True
    for together in model._meta.unique_together:
        if model_field.name in together:
            return True
    for constraint in model._meta.constraints:
        if isinstance(constraint, models.UniqueConstraint) and model_field.name in constraint.fields:
            return True
    return False


def apply_rule(rule, ctx, log=None, using=None):
    """Applies one rule. Returns the number of affected rows."""
    model = rule.model
    qs = rule.get_queryset(ctx, using)
    if rule.delete:
        count, _ = qs.delete()
        if log:
            log(f"{rule.label}: deleted {count} rows (with cascades)")
        return count

    total = 0
    for name, strategy in rule.fields.items():
        if isinstance(strategy, Keep):
            continue
        model_field = model._meta.get_field(name)
        field_qs = qs
        if strategy.preserve_empty:
            field_qs = field_qs.exclude(**{f"{name}__isnull": True})
            if isinstance(model_field, models.CharField | models.TextField):
                field_qs = field_qs.exclude(**{name: ""})
        if _is_unique(model, model_field):
            # Unique constraints are checked row by row, so a new value may
            # collide with an old value of a row which is not updated yet.
            # Move all rows out of the way first.
            tmp = Concat(Value(f"~anon{ctx.token}~"), Cast("pk", output_field=CharField()), output_field=CharField())
            field_qs.update(**{name: tmp})
        count = field_qs.update(**{name: strategy.expression(model, model_field, ctx)})
        if log:
            log(f"{rule.label}.{name}: {strategy.describe()}, {count} rows")
        total += count
    return total


def anonymize(ctx, log=None, using=None):
    """Applies all rules. Call it inside a transaction."""
    for rule in get_rules():
        apply_rule(rule, ctx, log, using)


def describe_rules():
    """Yields ``(label, field, decision)`` for all registered rules."""
    for rule in get_rules():
        if rule.delete:
            yield rule.label, "*", "delete rows"
        else:
            for name, strategy in rule.fields.items():
                yield rule.label, name, strategy.describe()


def user_queryset(qs, ctx):
    return qs.exclude(username__in=ctx.keep_usernames)


# Rules for oioioi.base and for Django / third-party apps without their own module.

register(
    "auth.User",
    {
        "username": Pseudonym("user{pk}"),
        "first_name": Const("User"),
        "last_name": Pseudonym("{pk}"),
        "email": Pseudonym("user{pk}@example.invalid"),
        "password": Const("!anonymized"),  # unusable password
    },
    queryset=user_queryset,
)
register("auth.Group", {"name": KEEP})
register("auth.Permission", {"name": KEEP, "codename": KEEP})
register("contenttypes.ContentType", {"app_label": KEEP, "model": KEEP})
register("sites.Site", {"domain": KEEP, "name": KEEP})
register("sessions.Session", delete=True)
register("admin.LogEntry", delete=True)
register("authtoken.Token", delete=True)
register("captcha.CaptchaStore", delete=True)
register("registration.RegistrationProfile", delete=True)
register("registration.SupervisedRegistrationProfile", delete=True)
register("otp_static.StaticDevice", delete=True)
register("otp_static.StaticToken", delete=True)
register("otp_totp.TOTPDevice", delete=True)
register("phonenumber.PhoneDevice", delete=True)
register("oauth2_provider.Grant", delete=True)
register("oauth2_provider.AccessToken", delete=True)
register("oauth2_provider.RefreshToken", delete=True)
register("oauth2_provider.IDToken", delete=True)
register("oauth2_provider.DeviceGrant", delete=True)
register(
    "oauth2_provider.Application",
    {
        "client_id": KEEP,
        "client_secret": KEEP,  # stored hashed
        "name": KEEP,
        "redirect_uris": KEEP,
        "post_logout_redirect_uris": KEEP,
        "allowed_origins": KEEP,
    },
)
register("base.UserPreferences", {"programming_language": KEEP})

__all__ = [
    "BLANK",
    "KEEP",
    "NULL",
    "TEXT",
    "AnonymizationContext",
    "Const",
    "Expression",
    "Keep",
    "Pseudonym",
    "Strategy",
    "anonymize",
    "register",
    "unclassified_fields",
    "unregister",
]
