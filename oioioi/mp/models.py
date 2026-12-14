from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _

from oioioi.base.utils.deps import check_django_app_dependencies, is_django_app_installed
from oioioi.contests.models import Contest
from oioioi.oi.models import School
from oioioi.participants.models import RegistrationModel

check_django_app_dependencies(__name__, ["oioioi.contests"])


class MPRegistration(RegistrationModel):
    terms_accepted = models.BooleanField(_("terms accepted"), default=False)

    def erase_data(self):
        self.terms_accepted = False
        self.save()


class MPRegistrationBase(RegistrationModel):
    """Registration data shared by MP editions since 2025."""

    terms_accepted = models.BooleanField(_("terms accepted"), default=False)
    birth_year = models.IntegerField(_("year of birth"))
    city = models.CharField(max_length=100, verbose_name=_("city"))
    school = models.ForeignKey(
        School,
        null=True,
        verbose_name=_("school"),
        on_delete=models.CASCADE,
        blank=True,
    )
    teacher = models.CharField(max_length=100, verbose_name=_("teacher's name"), blank=True)

    class Meta:
        abstract = True

    def erase_data(self):
        self.terms_accepted = False
        self.birth_year = 1900
        self.city = "Account deleted"
        self.school = None
        self.teacher = "Account deleted"
        self.save()


class MP2025Registration(MPRegistrationBase):
    pass


USES_AI_PROMPT = _(
    "Please answer honestly: will you use AI while solving the tasks? Both answers are allowed. "
    "Participants who use AI and those who don't are ranked in two separate rankings."
)
USES_AI_CHOICES = [
    (False, _("I declare that I will not use AI in any way while solving the tasks, including for solution hints, writing code or debugging.")),
    (True, _("I may use AI while solving the tasks.")),
]


class MP2027Registration(MPRegistrationBase):
    uses_ai = models.BooleanField(choices=USES_AI_CHOICES, verbose_name=_("use of AI"))


class MPUsesAIPhrase(models.Model):
    """Contest-specific texts of the AI declaration.
    An empty text means the default (``USES_AI_PROMPT`` or ``USES_AI_CHOICES``).
    """

    contest = models.OneToOneField(Contest, related_name="mp_uses_ai_phrase", on_delete=models.CASCADE)
    prompt_text = models.TextField(_("question shown above the options"), blank=True)
    no_ai_text = models.TextField(_("text of the option without AI"), blank=True)
    ai_text = models.TextField(_("text of the option with AI"), blank=True)

    class Meta:
        verbose_name = _("AI declaration texts' configuration")
        verbose_name_plural = _("AI declaration texts' configuration")

    def __str__(self):
        return ""


class SubmissionScoreMultiplier(models.Model):
    """If SubmissionScoreMultiplier exists, users can submit problems
    even after round ends, until end_date

    Result score for submission after round's end is multiplied by
    given multiplier value
    """

    contest = models.OneToOneField(Contest, verbose_name=_("contest"), on_delete=models.CASCADE)
    multiplier = models.FloatField(_("multiplier"))
    end_date = models.DateTimeField(_("end date"))


if is_django_app_installed("oioioi.scoresreveal"):
    from oioioi.scoresreveal.models import ScoreReveal

    @receiver(post_save, sender=ScoreReveal)
    def invalidate_rankings_on_score_reveal(sender, instance, **kwargs):
        """Revealing a score changes the ranking of an MP 2027 contest (see
        :class:`~oioioi.mp.controllers.MP2027RankingController`), but it isn't
        a judging event, so nothing else invalidates the ranking.
        """
        from oioioi.mp.controllers import MP2027RankingController

        pi = instance.submission.problem_instance
        if pi.contest is None:
            return
        rcontroller = pi.contest.controller.ranking_controller()
        if isinstance(rcontroller, MP2027RankingController):
            rcontroller.invalidate_pi(pi)
