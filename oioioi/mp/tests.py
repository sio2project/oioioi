import re
from datetime import UTC, datetime

from django.contrib.admin.utils import quote
from django.contrib.auth.models import User
from django.urls import reverse

from oioioi.base.tests import TestCase, fake_time, fake_timezone_now
from oioioi.contests.models import Contest, ProblemInstance, Round, UserResultForProblem
from oioioi.mp.forms import MP2027RegistrationAdminForm, MP2027RegistrationForm
from oioioi.mp.models import MP2025Registration, MP2027Registration, MPUsesAIPhrase
from oioioi.mp.score import FloatScore
from oioioi.participants.models import Participant, TermsAcceptedPhrase
from oioioi.rankings.models import Ranking
from oioioi.scoresreveal.models import ScoreReveal, ScoreRevealConfig
from oioioi.usergroups.models import UserGroup, UserGroupRanking


class TestFloatScore(TestCase):
    def test_float_score(self):
        self.assertEqual(FloatScore(100) * 0.5, FloatScore(50))
        self.assertEqual(FloatScore(50) + FloatScore(50), FloatScore(100))
        self.assertLess(FloatScore(50), FloatScore(50.5))
        self.assertLess(FloatScore(99) * 0.5, FloatScore(50))
        self.assertEqual(FloatScore(45) * 0.6, 0.6 * FloatScore(45))


class TestMPRanking(TestCase):
    fixtures = ["test_mp_users", "test_mp_contest", "test_mp_rankings"]

    def _ranking_url(self, key="c"):
        contest = Contest.objects.get(name="contest1")
        return reverse("ranking", kwargs={"contest_id": contest.id, "key": key})

    def _check_order(self, response, expected):
        prev_pos = 0
        for round_name in expected:
            pattern = round_name
            pattern_match = re.search(pattern, response.content)

            self.assertTrue(pattern_match)

            pos = pattern_match.start()
            self.assertGreater(pos, prev_pos, msg=(f"Round {round_name} has incorrect position"))
            prev_pos = pos

    def test_rounds_order(self):
        self.assertTrue(self.client.login(username="test_user1"))
        with fake_time(datetime(2023, 1, 6, 0, 0, tzinfo=UTC)):
            response = self.client.get(self._ranking_url())
            self._check_order(response, [b"Round 2", b"Round 1"])

    def test_columns_order(self):
        self.assertTrue(self.client.login(username="test_user1"))
        with fake_time(datetime(2023, 1, 6, 0, 0, tzinfo=UTC)):
            response = self.client.get(self._ranking_url())
            self._check_order(
                response,
                [
                    b"<th>User</th>",
                    b"<th[^>]*>Sum</th>",
                    rb"<th[^>]*>\s*(<a[^>]*>)*\s*squ1\s*(</a>)*\s*</th>",
                    rb"<th[^>]*>\s*(<a[^>]*>)*\s*squ\s*(</a>)*\s*</th>",
                ],
            )

    def test_no_zero_scores_in_ranking(self):
        self.assertTrue(self.client.login(username="test_user1"))
        with fake_time(datetime(2023, 1, 6, 0, 0, tzinfo=UTC)):
            response = self.client.get(self._ranking_url())
            # Test User should be present in the ranking.
            self.assertTrue(re.search(b"<td[^>]*>Test User1</td>", response.content))
            # Test User 4 scored 0 points - should not be present in the ranking.
            self.assertFalse(re.search(b"<td[^>]*>Test User4", response.content))


class TestMPForum(TestCase):
    fixtures = ["test_mp_users", "test_mp_contest"]

    def _contest_page(self, controller_name):
        contest = Contest.objects.get()
        contest.controller_name = controller_name
        contest.save()
        self.assertTrue(self.client.login(username="test_user1"))
        response = self.client.get(reverse("default_contest_view", kwargs={"contest_id": contest.id}), follow=True)
        return response, reverse("forum", kwargs={"contest_id": contest.id})

    def test_no_forum_before_2025(self):
        response, forum_url = self._contest_page("oioioi.mp.controllers.MP2024ContestController")
        self.assertNotContains(response, forum_url)

    def test_mp2025_has_forum(self):
        response, forum_url = self._contest_page("oioioi.mp.controllers.MP2025ContestController")
        self.assertContains(response, forum_url)


class TestNoRoundProblem(TestCase):
    fixtures = ["test_mp_users", "test_mp_contest"]

    def test_no_round_problem(self):
        self.assertTrue(self.client.login(username="test_user1"))
        contest = Contest.objects.get()
        url = reverse("submit", kwargs={"contest_id": contest.id})
        with fake_time(datetime(2023, 1, 5, 12, 10, tzinfo=UTC)):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn("form", response.context)
            form = response.context["form"]
            # there are 3 problems, one of them doesn't have round
            # +1 because of blank field
            self.assertEqual(len(form.fields["problem_instance_id"].choices), 3)


class TestSubmissionScoreMultiplier(TestCase):
    def _create_result(user, pi):
        res = UserResultForProblem()
        res.user = user
        res.problem_instance = pi
        return res

    def test_results_scores(self):
        for urfp in UserResultForProblem.objects.all():
            res = self._create_result(urfp.user, urfp.problem_instance)
            self.assertEqual(res.score, urfp.score)


MP2027_CONTROLLER = "oioioi.mp.controllers.MP2027ContestController"


def _set_controller(controller_name):
    contest = Contest.objects.get()
    contest.controller_name = controller_name
    contest.save()
    return contest


class TestMP2027Registration(TestCase):
    fixtures = ["test_mp_users", "test_mp_contest"]

    def setUp(self):
        self.contest = _set_controller(MP2027_CONTROLLER)
        self.url = reverse("participants_register", kwargs={"contest_id": self.contest.id})
        self.assertTrue(self.client.login(username="test_user2"))

    def _post(self, **data):
        form_data = {"birth_year": 2008, "city": "Krakow", "teacher": "", "school": "", "terms_accepted": "on"}
        form_data.update(data)
        return self.client.post(self.url, form_data)

    def _registration(self):
        return MP2027Registration.objects.get(participant__user__username="test_user2")

    def test_uses_ai_is_required_and_not_preselected(self):
        response = self.client.get(self.url)
        self.assertIsNone(response.context["form"]["uses_ai"].value())

        response = self._post()
        self.assertEqual(response.status_code, 200)
        self.assertIn("uses_ai", response.context["form"].errors)
        self.assertFalse(MP2027Registration.objects.exists())

    def test_uses_ai_cannot_be_changed_by_participant(self):
        self.assertEqual(self._post(uses_ai="True").status_code, 302)
        self.assertTrue(self._registration().uses_ai)

        self.assertEqual(self._post(uses_ai="False", city="Gdansk").status_code, 302)
        registration = self._registration()
        self.assertTrue(registration.uses_ai)
        self.assertEqual(registration.city, "Gdansk")

    def test_default_and_custom_texts(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Please answer honestly")
        self.assertContains(response, "I may use AI while solving the tasks.")

        MPUsesAIPhrase.objects.create(contest=self.contest, prompt_text="Custom question?", ai_text="Custom AI option")
        response = self.client.get(self.url)
        self.assertContains(response, "Custom question?")
        self.assertContains(response, "Custom AI option")
        self.assertContains(response, "I declare that I will not use AI")
        self.assertNotContains(response, "I may use AI while solving the tasks.")

    def test_cannot_unregister(self):
        self._post(uses_ai="False")
        self.assertNotContains(self.client.get(self.url), "Deregister")

        response = self.client.post(reverse("participants_unregister", kwargs={"contest_id": self.contest.id}))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Participant.objects.filter(user__username="test_user2", contest=self.contest).exists())


class TestMP2027Ranking(TestCase):
    """test_user1 declared no AI, test_user2 declared AI, test_user3 has results but no registration."""

    fixtures = ["test_mp_users", "test_mp_contest"]

    def setUp(self):
        self.contest = _set_controller(MP2027_CONTROLLER)
        for username, uses_ai in [("test_user1", False), ("test_user2", True)]:
            participant, _ = Participant.objects.get_or_create(contest=self.contest, user=User.objects.get(username=username))
            MP2027Registration.objects.create(participant=participant, terms_accepted=True, birth_year=2008, city="Krakow", uses_ai=uses_ai)
        self.round_key = str(ProblemInstance.objects.get(short_name="squ").round_id)

    def _usernames(self, key):
        rcontroller = self.contest.controller.ranking_controller()
        with fake_time(datetime(2023, 1, 6, 0, 0, tzinfo=UTC)):
            return {row["user"].username for row in rcontroller.serialize_ranking(key)["rows"]}

    def test_ai_declarers_only_in_ai_rankings(self):
        self.assertEqual(self._usernames("regular#c"), {"test_user1", "test_user3"})
        self.assertEqual(self._usernames("regular#c-ai"), {"test_user2"})
        self.assertNotIn("test_user2", self._usernames(f"regular#{self.round_key}"))
        self.assertEqual(self._usernames(f"regular#{self.round_key}-ai"), {"test_user2"})

    def test_tabs(self):
        self.assertTrue(self.client.login(username="test_user1"))
        with fake_time(datetime(2023, 1, 6, 0, 0, tzinfo=UTC)):
            response = self.client.get(reverse("default_ranking", kwargs={"contest_id": self.contest.id}))
            keys = [key for key, _ in response.context["choices"]]
            no_ai_keys = [key for key in keys if not key.endswith("-ai")]
            self.assertEqual(keys, no_ai_keys + [key + "-ai" for key in no_ai_keys])
            self.assertEqual(response.context["key"], "c")
            self.assertEqual(str(response.context["choices"][0][1]), "Contest")
            self.assertEqual(str(response.context["choices"][len(no_ai_keys)][1]), "Contest (AI)")

            response = self.client.get(reverse("ranking", kwargs={"contest_id": self.contest.id, "key": "c-ai"}))
            self.assertContains(response, "Test User2")
            self.assertNotContains(response, "Test User1")

    def test_invalidation_keys(self):
        Ranking.objects.create(contest=self.contest, key="regular#g7")
        Ranking.objects.create(contest=self.contest, key="regular#g7-ai")
        rcontroller = self.contest.controller.ranking_controller()
        keys = rcontroller.partial_keys_for_probleminstance(ProblemInstance.objects.get(short_name="squ"))
        self.assertIn("c-ai", keys)
        self.assertIn(f"{self.round_key}-ai", keys)
        self.assertIn("g7-ai", keys)
        self.assertNotIn("g7-ai-ai", keys)

    def test_user_group_ranking(self):
        group = UserGroup.objects.create(name="Group")
        group.members.add(*User.objects.filter(username__in=["test_user1", "test_user2", "test_user3"]))
        UserGroupRanking.objects.create(contest=self.contest, user_group=group)
        self.assertEqual(self._usernames(f"regular#g{group.id}"), {"test_user1", "test_user3"})
        self.assertEqual(self._usernames(f"regular#g{group.id}-ai"), {"test_user2"})


class TestMPRegistrationAdmin(TestCase):
    fixtures = ["test_mp_users", "test_mp_contest"]

    def setUp(self):
        User.objects.create_superuser("mp_admin", "mp_admin@example.com", "password")
        self.assertTrue(self.client.login(username="mp_admin"))
        self.participant = Participant.objects.get(user__username="test_user1")

    def _register(self, model, **fields):
        return model.objects.create(participant=self.participant, terms_accepted=True, birth_year=2008, city="Krakow", **fields)

    def _admin_page(self, url_name, object_id):
        contest = Contest.objects.get()
        self.client.get(f"/c/{contest.id}/")  # makes it the current contest
        return self.client.get(reverse(f"oioioiadmin:{url_name}", args=(quote(object_id),)))

    def test_participant_page_shows_edition_registration(self):
        for controller_name, model, fields in [
            ("oioioi.mp.controllers.MP2025ContestController", MP2025Registration, {}),
            (MP2027_CONTROLLER, MP2027Registration, {"uses_ai": True}),
        ]:
            _set_controller(controller_name)
            self._register(model, **fields)
            response = self._admin_page("participants_participant_change", self.participant.id)
            inline_models = [formset.opts.model for formset in response.context["inline_admin_formsets"]]
            self.assertIn(model, inline_models)
            self.assertContains(response, "Krakow")
            model.objects.all().delete()
            self.participant = Participant.objects.create(contest=Contest.objects.get(), user=User.objects.get(username="test_user1"))

    def test_only_admins_can_change_uses_ai(self):
        registration = self._register(MP2027Registration, uses_ai=True)
        data = {"birth_year": 2008, "city": "Krakow", "teacher": "", "school": "", "terms_accepted": "on", "uses_ai": "False"}

        form = MP2027RegistrationForm(data, instance=registration)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.save().uses_ai)

        form = MP2027RegistrationAdminForm(data, instance=registration)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.save().uses_ai)

    def _assert_texts_lock(self, model, fields, ai_texts):
        contest = Contest.objects.get()
        TermsAcceptedPhrase.objects.create(contest=contest, text="Terms")
        MPUsesAIPhrase.objects.create(contest=contest)

        response = self._admin_page("contests_contest_change", contest.id)
        self.assertContains(response, "id_terms_accepted_phrase-0-text")
        if ai_texts:
            self.assertContains(response, "id_mp_uses_ai_phrase-0-ai_text")
        else:
            self.assertNotContains(response, "mp_uses_ai_phrase")

        self._register(model, **fields)
        response = self._admin_page("contests_contest_change", contest.id)
        self.assertNotContains(response, "id_terms_accepted_phrase-0-text")
        self.assertNotContains(response, "id_mp_uses_ai_phrase-0-ai_text")

    def test_texts_lock_mp2025(self):
        _set_controller("oioioi.mp.controllers.MP2025ContestController")
        self._assert_texts_lock(MP2025Registration, {}, ai_texts=False)

    def test_texts_lock_mp2027(self):
        _set_controller(MP2027_CONTROLLER)
        self._assert_texts_lock(MP2027Registration, {"uses_ai": False}, ai_texts=True)


class TestMP2027RevealedScoresRanking(TestCase):
    """Round 1 (``squ``) has scores reveal and its results aren't public yet; Round 2's are.

    On ``squ``: test_user1 sent 100 and 0 points during the round, test_user4 sent 0 points,
    test_user2 and test_user3 sent 100 points only after the round (50 points with the multiplier).
    """

    fixtures = ["test_mp_users", "test_mp_contest"]
    during_results_embargo = datetime(2023, 1, 5, 12, 30, tzinfo=UTC)

    def setUp(self):
        self.contest = _set_controller(MP2027_CONTROLLER)
        Round.objects.filter(name="Round 1").update(results_date=datetime(2023, 1, 10, tzinfo=UTC))
        self.squ = ProblemInstance.objects.get(short_name="squ")
        self.config = ScoreRevealConfig.objects.create(problem_instance=self.squ, reveal_limit=2)

    def _scores(self, key, when=during_results_embargo):
        """Maps username to its ``squ`` score (``None`` when there is no result) in the ranking."""
        with fake_timezone_now(when):
            ranking = self.contest.controller.ranking_controller().serialize_ranking(key)
        pis = [pi for pi, _ in ranking["problem_instances"]]
        if self.squ not in pis:
            return None
        index = pis.index(self.squ)
        return {row["user"].username: row["results"][index] and row["results"][index].score for row in ranking["rows"]}

    def test_only_revealed_scores(self):
        self.assertEqual(self._scores("regular#c")["test_user1"], None)
        ScoreReveal.objects.create(submission_id=3)  # 0 points
        self.assertEqual(self._scores("regular#c")["test_user1"], FloatScore(0))
        ScoreReveal.objects.create(submission_id=2)  # 100 points
        self.assertEqual(self._scores("regular#c")["test_user1"], FloatScore(100))

    def test_auto_reveal_skips_submissions_after_the_round(self):
        self.config.reveal_limit = None
        self.config.save()
        scores = self._scores("regular#c")
        self.assertEqual(scores["test_user1"], FloatScore(100))
        self.assertIsNone(scores["test_user3"])  # only a submission after the round, worth 50 points in the end

    def test_admins_and_public_results_see_everything(self):
        self.assertEqual(self._scores("admin#c")["test_user3"], FloatScore(50))
        self.assertEqual(self._scores("regular#c", when=datetime(2023, 1, 11, tzinfo=UTC))["test_user3"], FloatScore(50))

    def test_round_without_scores_reveal_stays_hidden(self):
        self.config.delete()
        self.assertIsNone(self._scores("regular#c"))

    def test_problems_without_scores_reveal_are_hidden(self):
        hidden = ProblemInstance.objects.create(contest=self.contest, round=self.squ.round, problem=self.squ.problem, short_name="squh")
        rcontroller = self.contest.controller.ranking_controller()
        with fake_timezone_now(self.during_results_embargo):
            self.assertEqual(rcontroller.serialize_ranking("regular#c")["hidden_pi_ids"], {hidden.id})
            self.assertNotIn("hidden_pi_ids", rcontroller.serialize_ranking("admin#c"))
            html = rcontroller._render_ranking_page("regular#c", rcontroller.serialize_ranking("regular#c"), 1)
        self.assertIn("""title="Results will be shown after the round's results date.">?</td>""", html)

    def test_round_tabs(self):
        self.assertTrue(self.client.login(username="test_user1"))
        with fake_timezone_now(self.during_results_embargo):
            response = self.client.get(reverse("default_ranking", kwargs={"contest_id": self.contest.id}))
        keys = [key for key, _ in response.context["choices"]]
        self.assertIn(str(self.squ.round_id), keys)
        self.assertIn(f"{self.squ.round_id}-ai", keys)

    def test_reveal_invalidates_rankings(self):
        for key in ["regular#c", "regular#c-ai", f"regular#{self.squ.round_id}"]:
            Ranking.objects.create(contest=self.contest, key=key, needs_recalculation=False)
        ScoreReveal.objects.create(submission_id=2)
        self.assertFalse(Ranking.objects.filter(contest=self.contest, needs_recalculation=False).exists())
