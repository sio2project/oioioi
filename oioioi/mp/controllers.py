from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from oioioi.base.utils.deps import is_django_app_installed
from oioioi.base.utils.query_helpers import Q_always_true
from oioioi.base.utils.redirect import safe_redirect
from oioioi.contests.models import RegistrationStatus, Submission, SubmissionReport, UserResultForProblem
from oioioi.mp.models import MP2027Registration, MPUsesAIPhrase, SubmissionScoreMultiplier
from oioioi.mp.score import FloatScore
from oioioi.participants.controllers import ParticipantsController
from oioioi.participants.models import Participant
from oioioi.participants.utils import is_participant
from oioioi.programs.controllers import ProgrammingContestController
from oioioi.rankings.controllers import DefaultRankingController

CONTEST_RANKING_KEY = "c"


class MPRegistrationController(ParticipantsController):
    registration_template = "mp/registration.html"

    @property
    def form_class(self):
        from oioioi.mp.forms import MPRegistrationForm

        return MPRegistrationForm

    @property
    def participant_admin(self):
        from oioioi.mp.admin import MPRegistrationParticipantAdmin

        return MPRegistrationParticipantAdmin

    @classmethod
    def anonymous_can_enter_contest(self):
        return True

    def allow_login_as_public_name(self):
        return True

    # Redundant because of filter_visible_contests, but saves a db query
    def can_enter_contest(self, request):
        return True

    def visible_contests_query(self, request):
        return Q_always_true()

    def can_register(self, request):
        return super().is_registration_open(request)

    def get_registration_status(self, request):
        return super().registration_status(request)

    def registration_view(self, request):
        registration_status = self.get_registration_status(request)
        if registration_status == RegistrationStatus.NOT_OPEN_YET:
            return TemplateResponse(request, "contests/registration_not_open_yet.html")

        participant = self._get_participant_for_form(request)

        if "mp_mpregistrationformdata" in request.session:
            # pylint: disable=not-callable
            form = self.form_class(request.session["mp_mpregistrationformdata"])
            del request.session["mp_mpregistrationformdata"]
        else:
            form = self.get_form(request, participant)
        form.set_terms_accepted_text(self.get_terms_accepted_phrase())

        if request.method == "POST":
            # pylint: disable=maybe-no-member
            if form.is_valid():
                participant, created = Participant.objects.get_or_create(contest=self.contest, user=request.user)
                self.handle_validated_form(request, form, participant)
                if "next" in request.GET:
                    return safe_redirect(request, request.GET["next"])
                else:
                    return redirect("default_contest_view", contest_id=self.contest.id)
        can_unregister = False
        if participant:
            can_unregister = self.can_unregister(request, participant)
        context = {
            "form": form,
            "participant": participant,
            "can_unregister": can_unregister,
            "contest_name": self.contest.name,
        }
        return TemplateResponse(request, self.registration_template, context)

    def mixins_for_admin(self):
        from oioioi.participants.admin import TermsAcceptedPhraseAdminMixin

        return super().mixins_for_admin() + (TermsAcceptedPhraseAdminMixin,)

    def can_change_terms_accepted_phrase(self, request):
        return not self.get_model_class().objects.filter(participant__contest=request.contest).exists()


class MP2025RegistrationController(MPRegistrationController):
    @property
    def form_class(self):
        from oioioi.mp.forms import MP2025RegistrationForm

        return MP2025RegistrationForm

    @property
    def participant_admin(self):
        from oioioi.mp.admin import MP2025RegistrationParticipantAdmin

        return MP2025RegistrationParticipantAdmin


class MP2027RegistrationController(MP2025RegistrationController):
    @property
    def form_class(self):
        from oioioi.mp.forms import MP2027RegistrationForm

        return MP2027RegistrationForm

    @property
    def participant_admin(self):
        from oioioi.mp.admin import MP2027RegistrationParticipantAdmin

        return MP2027RegistrationParticipantAdmin

    # The AI declaration must not change, so participants can't deregister and register again.
    def can_unregister(self, request, participant):
        return False

    def get_uses_ai_phrase(self):
        try:
            return self.contest.mp_uses_ai_phrase
        except MPUsesAIPhrase.DoesNotExist:
            return None

    def get_form(self, request, participant=None):
        form = super().get_form(request, participant)
        form.set_uses_ai_texts(self.get_uses_ai_phrase())
        return form

    def mixins_for_admin(self):
        from oioioi.mp.admin import MPUsesAIPhraseAdminMixin

        return super().mixins_for_admin() + (MPUsesAIPhraseAdminMixin,)


class MPContestController(ProgrammingContestController):
    description = _("Master of Programming")
    create_forum = False
    scoring_description = _(
        "The submissions are scored from 0 to 100 points.\n"
        "The participant can submit to finished rounds, but a multiplier is applied to the score of such submissions."
    )

    show_email_in_participants_data = True

    def registration_controller(self):
        return MPRegistrationController(self.contest)

    def ranking_controller(self):
        return MPRankingController(self.contest)

    def _get_score_for_submission(self, submission, ssm):
        score = FloatScore(submission.score.value)
        rtimes = self.get_round_times(None, submission.problem_instance.round)
        # Round was active when the submission was sent
        if rtimes.is_active(submission.date):
            return score
        # Round was over when the submission was sent but multiplier was ahead
        if ssm and ssm.end_date >= submission.date:
            return score * ssm.multiplier
        return None

    def update_user_result_for_problem(self, result):
        """Submissions sent during the round are scored as normal.
        Submissions sent while the round was over but SubmissionScoreMultiplier was active
        are scored with given multiplier.
        """
        submissions = Submission.objects.filter(
            problem_instance=result.problem_instance,
            user=result.user,
            kind="NORMAL",
            score__isnull=False,
        )

        best_submission = None
        best_submission_score = None
        try:
            ssm = SubmissionScoreMultiplier.objects.get(contest=result.problem_instance.contest)
        except SubmissionScoreMultiplier.DoesNotExist:
            ssm = None

        for submission in submissions:
            score = self._get_score_for_submission(submission, ssm)
            if not best_submission or (score and best_submission_score < score):
                best_submission = submission
                best_submission_score = score

        try:
            report = SubmissionReport.objects.get(submission=best_submission, status="ACTIVE", kind="NORMAL")
        except SubmissionReport.DoesNotExist:
            report = None

        result.score = best_submission_score
        result.status = best_submission.status if best_submission else None
        result.submission_report = report

    def can_submit(self, request, problem_instance, check_round_times=True):
        """Contest admin can always submit.
        Participant can submit if:
        a. round is active
        OR
        b. SubmissionScoreMultiplier exists and it's end_time is ahead
        """
        if request.user.is_anonymous:
            return False
        if request.user.has_perm("contests.contest_admin", self.contest):
            return True
        if not is_participant(request):
            return False
        if problem_instance.round is None:
            return False

        rtimes = self.get_round_times(None, problem_instance.round)
        round_over_contest_running = rtimes.is_past(request.timestamp) and SubmissionScoreMultiplier.objects.filter(
            contest=problem_instance.contest,
            end_date__gte=request.timestamp,
        )
        return super().can_submit(request, problem_instance, check_round_times) or round_over_contest_running


class MPRankingController(DefaultRankingController):
    """Changes to Default Ranking:
    1. Rounds with earlier start_date are more to the left.
    2. Users with 0 points aren't listed.
    """

    description = _("MP style ranking")

    def _iter_rounds(self, can_see_all, timestamp, partial_key, request=None):
        ccontroller = self.contest.controller
        queryset = self.contest.round_set.all().order_by("-start_date")
        if partial_key != CONTEST_RANKING_KEY:
            queryset = queryset.filter(id=partial_key).order_by("-start_date")
        for round in queryset:
            times = ccontroller.get_round_times(request, round)
            if can_see_all or times.public_results_visible(timestamp) or self._is_shown_before_results(round, times, timestamp):
                yield round

    def _is_shown_before_results(self, round, times, timestamp):
        """Whether participants see the round in the ranking before its results are public."""
        return False

    def _filter_pis_for_ranking(self, partial_key, queryset):
        # Newest rounds first; within a round, the same order as on the problems list.
        return queryset.order_by("-round__start_date", "round__name", "short_name")

    def _allow_zero_score(self):
        return False


AI_RANKING_SUFFIX = "-ai"


class MP2027RankingController(MPRankingController):
    """Every ranking leaves out participants who declared using AI, except
    the rankings whose key ends with ``AI_RANKING_SUFFIX``, which show only them.
    Every ranking has such an AI version.
    """

    description = _("MP style ranking with an AI ranking")

    def _is_ai_key(self, key):
        return self.get_partial_key(key).endswith(AI_RANKING_SUFFIX)

    def _without_ai_suffix(self, key):
        """Removes ``AI_RANKING_SUFFIX`` (if present) from the full key to let parent classes handle it."""
        if not self._is_ai_key(key):
            return key
        return self.replace_partial_key(key, self.get_partial_key(key).removesuffix(AI_RANKING_SUFFIX))

    def _rounds_for_key(self, key):
        return super()._rounds_for_key(self._without_ai_suffix(key))

    def _with_ai_keys(self, partial_keys):
        """Adds ``AI_RANKING_SUFFIX`` to every partial key which doesn't end with it already."""
        return partial_keys + [key + AI_RANKING_SUFFIX for key in partial_keys if not key.endswith(AI_RANKING_SUFFIX)]

    def partial_keys_for_probleminstance(self, pi):
        return self._with_ai_keys(super().partial_keys_for_probleminstance(pi))

    def available_rankings(self, request):
        rankings = super().available_rankings(request)
        no_ai = list(rankings)
        ai = [(key + AI_RANKING_SUFFIX, _("%(name)s (AI)") % {"name": name}) for key, name in rankings]
        return no_ai + ai

    def filter_users_for_ranking(self, key, queryset):
        queryset = super().filter_users_for_ranking(self._without_ai_suffix(key), queryset)
        ai_users = MP2027Registration.objects.filter(participant__contest=self.contest, uses_ai=True).values("participant__user_id")
        if self._is_ai_key(key):
            return queryset.filter(id__in=ai_users)
        return queryset.exclude(id__in=ai_users)

    # Ranking of revealed scores.
    #
    # Before a round's results are public, participants see in the ranking
    # the problems of the round that have scores reveal, scored only by
    # the submissions whose score their authors have revealed (or which were
    # revealed automatically), so the ranking never shows more than the
    # authors themselves could see. The other problems of the round are
    # shown without results. Admins' and observers' rankings are unchanged.

    def _is_shown_before_results(self, round, times, timestamp):
        return (
            is_django_app_installed("oioioi.scoresreveal")
            and not times.is_future(timestamp)
            and round.probleminstance_set.filter(scores_reveal_config__isnull=False).exists()
        )

    def _is_before_results(self, key, pi):
        """Whether ``pi`` is in a round whose results ``key``'s ranking doesn't show yet.

        Such rounds are shown only by :meth:`_is_shown_before_results`, so whenever this is true,
        scoresreveal is installed and can be imported.
        """
        if self._key_permission(key) != "regular":
            return False
        return not self.contest.controller.get_round_times(None, pi.round).public_results_visible(timezone.now())

    def _results_for_ranking(self, key, pis, users):
        before_results = [pi for pi in pis if self._is_before_results(key, pi)]
        if not before_results:
            return super()._results_for_ranking(key, pis, users)
        from oioioi.scoresreveal.utils import has_scores_reveal

        published = [pi for pi in pis if pi not in before_results]
        revealed = [pi for pi in before_results if has_scores_reveal(pi)]
        return list(super()._results_for_ranking(key, published, users)) + self._revealed_results(revealed, users)

    def serialize_ranking(self, key):
        data = super().serialize_ranking(key)
        before_results = [pi for pi, _ in data["problem_instances"] if self._is_before_results(key, pi)]
        if before_results:
            from oioioi.scoresreveal.utils import has_scores_reveal

            data["hidden_pi_ids"] = {pi.id for pi in before_results if not has_scores_reveal(pi)}
        return data

    def _revealed_results(self, pis, users):
        """For every user and problem in ``pis``, an unsaved :class:`UserResultForProblem`
        with the best score among the user's submissions whose score is revealed.
        """
        from oioioi.scoresreveal.utils import is_revealed

        ccontroller = self.contest.controller
        submissions = (
            Submission.objects.filter(problem_instance__in=pis, user__in=users, kind="NORMAL", score__isnull=False)
            .select_related("problem_instance__round", "problem_instance__scores_reveal_config", "revealed")
            .order_by("date")
        )
        best = {}
        for submission in submissions:
            if not (is_revealed(submission) or ccontroller.is_score_auto_revealed(None, submission)):
                continue
            current = best.get((submission.user_id, submission.problem_instance_id))
            if current is None or submission.score > current.score:
                best[(submission.user_id, submission.problem_instance_id)] = submission

        reports = {
            report.submission_id: report for report in SubmissionReport.objects.filter(submission__in=list(best.values()), status="ACTIVE", kind="NORMAL")
        }
        return [
            UserResultForProblem(
                user_id=submission.user_id,
                problem_instance=submission.problem_instance,
                score=FloatScore(submission.score.value),
                status=submission.status,
                submission_report=reports.get(submission.id),
            )
            for submission in best.values()
        ]


class MP2024ContestController(MPContestController):
    description = _("Master of Programming 2024")

    def update_user_result_for_problem(self, result):
        submissions = Submission.objects.filter(
            problem_instance=result.problem_instance,
            user=result.user,
            kind="NORMAL",
            score__isnull=False,
        ).order_by("score", "date")

        if not submissions.exists():
            result.score = None
            result.status = None
            result.submission_report = None
            return

        submissions_during_round = submissions.filter(
            date__lte=result.problem_instance.round.end_date,
        ).order_by("score", "date")

        best_score_during_round = 0
        if submissions_during_round.exists():
            best_score_during_round = submissions_during_round.last().score.value

        best_submission_overall = submissions.last()

        try:
            multiplier = SubmissionScoreMultiplier.objects.get(
                contest=result.problem_instance.contest,
            ).multiplier
        except SubmissionScoreMultiplier.DoesNotExist:
            multiplier = 0

        best_score = best_score_during_round + (best_submission_overall.score.value - best_score_during_round) * multiplier

        try:
            report = SubmissionReport.objects.get(
                submission=best_submission_overall,
                status="ACTIVE",
                kind="NORMAL",
            )
        except SubmissionReport.DoesNotExist:
            report = None

        result.score = FloatScore(best_score)
        result.status = best_submission_overall.status
        result.submission_report = report


class MP2025ContestController(MP2024ContestController):
    description = _("Master of Programming 2025")
    create_forum = True

    def uses_threshold_linear_scoring(self):
        return True

    def fill_evaluation_environ(self, environ, submission):
        super(MPContestController, self).fill_evaluation_environ(environ, submission)

        environ["group_scorer"] = "oioioi.programs.utils.min_group_scorer"
        environ["test_scorer"] = "oioioi.programs.utils.threshold_linear_test_scorer"

    def registration_controller(self):
        return MP2025RegistrationController(self.contest)


class MP2027ContestController(MP2025ContestController):
    description = _("Master of Programming 2027")

    def registration_controller(self):
        return MP2027RegistrationController(self.contest)

    def ranking_controller(self):
        return MP2027RankingController(self.contest)
