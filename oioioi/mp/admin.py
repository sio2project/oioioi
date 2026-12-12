from django.utils.translation import gettext_lazy as _

from oioioi.base import admin
from oioioi.contests.admin import ContestAdmin
from oioioi.mp.controllers import MPContestController
from oioioi.mp.forms import MP2025RegistrationForm, MP2027RegistrationAdminForm, MPRegistrationForm
from oioioi.mp.models import MP2025Registration, MP2027Registration, MPRegistration, MPUsesAIPhrase, SubmissionScoreMultiplier
from oioioi.participants.admin import ParticipantAdmin


class MPRegistrationInline(admin.StackedInline):
    model = MPRegistration
    fk_name = "participant"
    form = MPRegistrationForm
    can_delete = False
    inline_classes = ("collapse open",)
    # We don't allow admins to change users' acceptance of contest's terms.
    exclude = ("terms_accepted",)


class MPRegistrationParticipantAdmin(ParticipantAdmin):
    list_display = ParticipantAdmin.list_display
    inlines = tuple(ParticipantAdmin.inlines) + (MPRegistrationInline,)
    readonly_fields = ["user"]

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def get_actions(self, request):
        actions = super().get_actions(request)
        if "delete_selected" in actions:
            del actions["delete_selected"]
        return actions


class MP2025RegistrationInline(MPRegistrationInline):
    model = MP2025Registration
    form = MP2025RegistrationForm


class MP2025RegistrationParticipantAdmin(MPRegistrationParticipantAdmin):
    inlines = tuple(ParticipantAdmin.inlines) + (MP2025RegistrationInline,)


class MP2027RegistrationInline(MPRegistrationInline):
    model = MP2027Registration
    form = MP2027RegistrationAdminForm


class MP2027RegistrationParticipantAdmin(MPRegistrationParticipantAdmin):
    inlines = tuple(ParticipantAdmin.inlines) + (MP2027RegistrationInline,)


class MPUsesAIPhraseInline(admin.StackedInline):
    model = MPUsesAIPhrase
    max_num = 1
    can_delete = False
    category = _("Advanced")

    # Participants answered the declaration as it was worded, so the texts
    # can't change once anyone has registered (the same rule as for the terms).
    def get_readonly_fields(self, request, obj=None):
        result = super().get_readonly_fields(request, obj)
        if not request.contest.controller.registration_controller().can_change_terms_accepted_phrase(request):
            result = tuple(result) + ("prompt_text", "no_ai_text", "ai_text")
        return result


class MPUsesAIPhraseAdminMixin:
    """Adds :class:`~oioioi.mp.models.MPUsesAIPhrase` to an admin panel."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.inlines = tuple(self.inlines) + (MPUsesAIPhraseInline,)


class SubmissionScoreMultiplierInline(admin.TabularInline):
    model = SubmissionScoreMultiplier
    extra = 0
    category = _("Advanced")


class SubmissionScoreMultiplierAdminMixin:
    """Adds :class:`~oioioi.mp.models.SubmissionScoreMultiplier` to an admin panel
    when contest controller is MPContestController.
    """

    def get_inlines(self, request, obj):
        inlines = super().get_inlines(request, obj)
        if hasattr(obj, "controller") and isinstance(obj.controller, MPContestController):
            return inlines + [SubmissionScoreMultiplierInline]
        return inlines


ContestAdmin.mix_in(SubmissionScoreMultiplierAdminMixin)
