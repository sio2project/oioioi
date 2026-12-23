from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import RequestFactory
from django.test.utils import override_settings
from django.urls import reverse
from django.urls.exceptions import NoReverseMatch
from django.utils import timezone

from oioioi.base.tests import TestCase
from oioioi.contests.models import Contest, ProblemInstance
from oioioi.contests.tests.utils import make_user_contest_admin
from oioioi.participants.models import Participant
from oioioi.rankings.models import Ranking, choose_for_recalculation, recalculate
from oioioi.teachers.tests import change_contest_type
from oioioi.usergroups import utils
from oioioi.usergroups.models import ActionConfig, UserGroup


class TestAdmin(TestCase):
    fixtures = ["test_users", "teachers", "test_action_configs", "test_usergroups"]

    def test_visibility(self):
        self.assertTrue(self.client.login(username="test_admin"))

        url = reverse("oioioiadmin:auth_user_changelist")
        response = self.client.get(url)
        self.assertContains(response, "User Groups", count=4)  # sidebar

        url = reverse("oioioiadmin:usergroups_usergroup_changelist")
        response = self.client.get(url)

        self.assertContains(response, "group 1")
        self.assertContains(response, "Select user group to change")
        self.assertContains(response, 'id="searchbar"')

        url = reverse("oioioiadmin:usergroups_usergroup_add")
        response = self.client.get(url)

        self.assertContains(response, "Add user group")
        self.assertNotContains(response, "Addtion config")
        self.assertNotContains(response, "Test User 3 (test_user3)")

        url = reverse("oioioiadmin:usergroups_usergroup_change", args=(1001,))
        response = self.client.get(url)

        self.assertContains(response, "Change user group")
        self.assertContains(response, "owners")
        self.assertNotContains(response, "Action config")
        self.assertNotContains(response, "Test User 3 (test_user3)")
        self.assertContains(response, "Test Admin (test_admin)", count=1)

        url = reverse("oioioiadmin:usergroups_usergroup_delete", args=(1002,))
        response = self.client.get(url)

        self.assertContains(response, "Confirm deletion")
        self.assertContains(response, "User group: empty default group")

        self.assertRaises(NoReverseMatch, reverse, "oioioiadmin:usergroups_actionconfig_changelist")
        self.assertRaises(NoReverseMatch, reverse, "oioioiadmin:usergroups_actionconfig_add")

    def test_user_autocomplete(self):
        self.assertTrue(self.client.login(username="test_admin"))

        url = reverse("oioioiadmin:autocomplete")
        response = self.client.get(
            url,
            {"app_label": "usergroups", "model_name": "usergroup", "field_name": "owners", "term": "test_user"},
        )
        results = response.json()["results"]
        self.assertEqual({result["id"] for result in results}, {"1001", "1002"})
        self.assertEqual(
            {result["text"] for result in results},
            {"Test User (test_user)", "Test User 2 (test_user2)"},
        )

        response = self.client.get(
            url,
            {"app_label": "usergroups", "model_name": "usergroup", "field_name": "members", "term": "test_user"},
        )
        results = response.json()["results"]
        self.assertEqual({result["id"] for result in results}, {"1001", "1002", "1003", "1005"})
        self.assertEqual(
            {result["text"] for result in results},
            {
                "Test User (test_user)",
                "Test User 2 (test_user2)",
                "Test User 3 (test_user3)",
                "Inactive User (test_user_inactive)",
            },
        )

        response = self.client.get(
            url,
            {"app_label": "usergroups", "model_name": "usergroup", "field_name": "members", "term": "no_name"},
        )
        results = response.json()["results"]
        self.assertEqual({result["id"] for result in results}, {"2006"})
        self.assertEqual(results[0]["text"], "no_name")

    def test_permissions(self):
        self.assertTrue(self.client.login(username="test_admin"))

        url = reverse("oioioiadmin:usergroups_usergroup_changelist")
        self.assertTrue(self.client.get(url).status_code, 200)

        url = reverse("oioioiadmin:usergroups_usergroup_add")
        self.assertTrue(self.client.get(url).status_code, 200)

        url = reverse("oioioiadmin:usergroups_usergroup_change", args=(1001,))
        self.assertTrue(self.client.get(url).status_code, 200)

        url = reverse("oioioiadmin:usergroups_usergroup_delete", args=(1002,))
        self.assertTrue(self.client.get(url).status_code, 200)

        self.assertTrue(self.client.login(username="test_user"))

        url = reverse("oioioiadmin:usergroups_usergroup_changelist")
        self.assertTrue(self.client.get(url).status_code, 403)

        url = reverse("oioioiadmin:usergroups_usergroup_add")
        self.assertTrue(self.client.get(url).status_code, 403)

        url = reverse("oioioiadmin:usergroups_usergroup_change", args=(1001,))
        self.assertTrue(self.client.get(url).status_code, 403)

        url = reverse("oioioiadmin:usergroups_usergroup_delete", args=(1002,))
        self.assertTrue(self.client.get(url).status_code, 403)
        self.assertTrue(self.client.post(url).status_code, 403)

    def test_usergroup_validation(self):
        self.assertTrue(self.client.login(username="test_admin"))
        url = reverse("oioioiadmin:usergroups_usergroup_change", args=(1001,))
        self.client.get(url)

        data = {
            "name": "group 1",
            "members": (1000,),
        }
        self.assertContains(self.client.post(url, data), "This field is required")

        data = {
            "name": "group 1",
            "owners": (1003,),
            "members": (1000,),
        }
        self.assertContains(self.client.post(url, data), "is not one of the available choices")

        data = {
            "name": "group 1",
            "owners": (1000,),
        }
        self.assertEqual(self.client.post(url, data).status_code, 302)


class TestTeachersViews(TestCase):
    fixtures = ["test_users", "teachers", "test_action_configs", "test_usergroups", "test_big_usergroup"]

    def test_visibility(self):
        self.assertTrue(self.client.login(username="test_admin"))
        url = reverse("teacher_usergroups_list")
        response = self.client.get(url)
        self.assertContains(response, "group 1")
        self.assertNotContains(response, "&hellip;")

        self.assertTrue(self.client.login(username="test_user"))  # teacher

        url = reverse("teacher_usergroups_list")
        response = self.client.get(url)
        self.assertContains(response, "User Groups", count=3)  # sidebar
        self.assertContains(response, "Your Groups")
        self.assertContains(response, "teacher group")
        self.assertContains(response, "Test User")
        self.assertContains(response, "no_name")  # user without first and last name
        self.assertContains(response, "big group")
        self.assertContains(response, "First23 Last23")
        self.assertNotContains(response, "First24 Last24")
        self.assertContains(response, "&hellip;")  # big group has 25 members
        self.assertContains(response, "Modify group")
        self.assertNotContains(response, "group 1")

        url = reverse("teacher_usergroups_add_group")
        response = self.client.get(url)
        self.assertContains(response, "New group")

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1004})
        response = self.client.get(url)
        self.assertContains(response, "Group teacher and admin group")
        self.assertContains(response, "usergroups/join")
        self.assertContains(response, "Test User 3")
        self.assertContains(response, "Group modifications")

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1005})
        response = self.client.get(url)
        self.assertContains(response, "Group addition false group")
        self.assertNotContains(response, "usergroups/join")
        self.assertContains(response, "Addition to this group is currently disabled")

        url = reverse("delete_usergroup_confirmation", kwargs={"usergroup_id": 1005})
        response = self.client.get(url)
        self.assertContains(response, "Confirm deletion")
        self.assertContains(response, "User group: addition false group")

        self.assertTrue(self.client.login(username="test_user3"))  # normal user
        url = reverse(
            "usergroups_user_join",
            kwargs={"key": ActionConfig.objects.filter(id=1000).first().key},
        )
        response = self.client.get(url)
        self.assertContains(response, "Confirm joining group group 1")

    def test_permissions(self):
        self.assertTrue(self.client.login(username="test_user3"))  # regular user

        url = reverse("teacher_usergroups_list")
        self.assertEqual(self.client.get(url).status_code, 403)

        url = reverse("teacher_usergroups_add_group")
        self.assertEqual(self.client.get(url).status_code, 403)

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1004})
        self.assertEqual(self.client.get(url).status_code, 403)

        url = reverse("delete_usergroup_confirmation", kwargs={"usergroup_id": 1005})
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)

        self.assertTrue(self.client.login(username="test_user2"))  # inactive teacher

        url = reverse("teacher_usergroups_list")
        self.assertEqual(self.client.get(url).status_code, 403)

        url = reverse("teacher_usergroups_add_group")
        self.assertEqual(self.client.get(url).status_code, 403)

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1004})
        self.assertEqual(self.client.get(url).status_code, 403)

        url = reverse("delete_usergroup_confirmation", kwargs={"usergroup_id": 1005})
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)

        self.assertTrue(self.client.login(username="teacher2005"))  # active teacher

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1004})
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_addition(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        url = reverse("teacher_usergroups_add_group")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = {"name": "new group"}

        self.assertEqual(UserGroup.objects.count(), 6)
        self.assertEqual(ActionConfig.objects.count(), 11)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserGroup.objects.count(), 7)
        self.assertEqual(ActionConfig.objects.count(), 13)
        self.assertTrue(UserGroup.objects.filter(name="new group").exists())

        group = UserGroup.objects.filter(name="new group").first()
        self.assertEqual(group.owners.values().count(), 1)
        self.assertEqual(group.owners.values().first()["username"], "test_user")
        self.assertEqual(group.members.values().count(), 0)
        self.assertFalse(group.addition_config.enabled)

    def test_deletion(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        url = reverse("delete_usergroup_confirmation", kwargs={"usergroup_id": 1005})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(UserGroup.objects.count(), 6)
        self.assertEqual(ActionConfig.objects.count(), 11)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserGroup.objects.count(), 5)
        self.assertEqual(ActionConfig.objects.count(), 9)

        url = reverse("delete_usergroup_confirmation", kwargs={"usergroup_id": 1004})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(UserGroup.objects.count(), 5)
        self.assertEqual(ActionConfig.objects.count(), 9)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserGroup.objects.count(), 4)
        self.assertEqual(ActionConfig.objects.count(), 8)

    def test_delete_members(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1004})
        self.assertEqual(self.client.get(url).status_code, 200)
        data = {"member": [1002, 1003]}

        url = reverse("usergroups_delete_members", kwargs={"usergroup_id": 1004})
        self.assertEqual(UserGroup.objects.filter(id=1004).first().members.count(), 2)
        self.assertTrue(self.client.post(url, data), 302)
        self.assertEqual(UserGroup.objects.filter(id=1004).first().members.count(), 0)

    def test_joining_group(self):
        self.assertTrue(self.client.login(username="test_user3"))  # regular user

        key = UserGroup.objects.filter(id=1002).first().addition_config.key
        url = reverse("usergroups_user_join", kwargs={"key": key})

        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1002).first().members.count(), 0)

        key = UserGroup.objects.filter(id=1001).first().addition_config.key
        url = reverse("usergroups_user_join", kwargs={"key": key})

        user = User.objects.filter(username="test_user3").first()
        data = {"confirmation": True, "confirmation_sent": True}

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(UserGroup.objects.filter(id=1001).first().members.count(), 2)
        self.assertFalse(UserGroup.objects.filter(id=1001).filter(members__in=[user]).exists())

        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1001).first().members.count(), 3)
        self.assertTrue(UserGroup.objects.filter(id=1001).filter(members__in=[user]).exists())

        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1001).first().members.count(), 3)


class TestSharing(TestCase):
    fixtures = ["test_users", "teachers", "test_action_configs", "test_usergroups"]

    def test_visibility(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        url = reverse("teacher_usergroup_detail", kwargs={"usergroup_id": 1003})
        response = self.client.get(url)
        self.assertContains(response, "Owners")
        self.assertContains(response, "usergroups/share")

    def test_deleting_owners(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        self.assertEqual(UserGroup.objects.filter(id=1005).first().owners.values().count(), 2)
        url = reverse("usergroups_delete_owners", kwargs={"usergroup_id": 1005})
        data = {"owner": (1001, 1002)}

        response = self.client.post(url, data, follow=True)
        self.assertContains(response, "You cannot renounce ownership")
        self.assertEqual(UserGroup.objects.filter(id=1005).first().owners.values().count(), 2)

        data["owner"] = (1002,)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1005).first().owners.values().count(), 1)

    def test_becoming_owner(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        key = UserGroup.objects.filter(id=1003).first().sharing_config.key
        url = reverse("usergroups_become_owner", kwargs={"key": key})
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1003).first().owners.values().count(), 1)

        self.assertTrue(self.client.login(username="teacher2005"))  # teacher

        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1003).first().owners.values().count(), 2)

        key = UserGroup.objects.filter(id=1005).first().sharing_config.key
        url = reverse("usergroups_become_owner", kwargs={"key": key})
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(UserGroup.objects.filter(id=1005).first().owners.values().count(), 2)

        self.assertTrue(self.client.login(username="test_user3"))  # regular user

        key = UserGroup.objects.filter(id=1003).first().sharing_config.key
        url = reverse("usergroups_become_owner", kwargs={"key": key})
        self.assertEqual(self.client.get(url).status_code, 403)


class TestContestRegistrationWithUsergroups(TestCase):
    fixtures = [
        "test_users",
        "teachers",
        "test_action_configs",
        "test_usergroups",
        "test_contest",
    ]

    def _assertGroupAttached(self, contest, group):
        self.assertTrue(utils.is_usergroup_attached(contest, group))
        self.assertIn(group, utils.get_attached_usergroups(contest))

    def _assertGroupNotAttached(self, contest, group):
        self.assertFalse(utils.is_usergroup_attached(contest, group))
        self.assertNotIn(group, utils.get_attached_usergroups(contest))

    def test_attaching_usergroup(self):
        contest = Contest.objects.get(id="c")
        group = UserGroup.objects.get(pk=1001)

        url = reverse("usergroup_attach_to_contest", kwargs={"contest_id": "c"})

        self._assertGroupNotAttached(contest, group)

        self.client.logout()
        response = self.client.post(url, {"usergroup_id": 1001})
        self._assertGroupNotAttached(contest, group)

        self.client.login(username="teacher2005")
        response = self.client.post(url, {"usergroup_id": 1001})
        self.assertEqual(response.status_code, 403)
        self._assertGroupNotAttached(contest, group)

        self.client.login(username="test_admin")
        response = self.client.get(url, {})
        self.assertEqual(response.status_code, 405)
        self._assertGroupNotAttached(contest, group)

        response = self.client.post(url, {"usergroup_id": 1001})
        self.assertEqual(response.status_code, 302)
        self._assertGroupAttached(contest, group)

    def test_registration_controller_mixin(self):
        contest = Contest.objects.get(id="c")
        contest.controller_name = "oioioi.teachers.controllers.TeacherContestController"
        contest.save()
        rc = contest.controller.registration_controller()
        group = UserGroup.objects.get(pk=1001)
        user = User.objects.get(pk=1001)
        self.client.login(username=user.username)
        url = reverse("default_contest_view", kwargs={"contest_id": contest.id})

        request = RequestFactory().request()
        request.user = user

        self.assertNotIn(user, rc.filter_participants(User.objects.all()))
        self.assertNotIn(contest, rc.filter_user_contests(request, Contest.objects.all()))
        self.assertEqual(self.client.get(url).status_code, 403)

        group.contests.add(contest)
        rc = contest.controller.registration_controller()

        del request._cache
        self.assertIn(user, rc.filter_participants(User.objects.all()))
        self.assertIn(contest, rc.filter_user_contests(request, Contest.objects.all()))
        self.assertEqual(self.client.get(url, follow=True).status_code, 200)

    def test_creating_group_from_contest(self):
        contest = Contest.objects.get(pk="c")
        user = User.objects.get(username="test_user")
        group_name = "new group"
        Participant.objects.create(contest=contest, user=user).save()

        self.assertRaises(UserGroup.DoesNotExist, UserGroup.objects.get, name=group_name)
        self.client.login(username="test_admin")

        url = reverse("teacher_usergroups_add_group", kwargs={"contest_id": contest.id}) + "?create_from_contest=True"

        response = self.client.post(url, {"name": group_name})
        self.assertEqual(response.status_code, 302)

        group = UserGroup.objects.get(name=group_name)
        self.assertIn(user, group.members.all())
        self.assertRaises(
            Participant.DoesNotExist,
            Participant.objects.get,
            contest=contest,
            user=user,
        )

        self._assertGroupAttached(contest, group)

    def test_detaching_usergroup(self):
        contest = Contest.objects.get(id="c")
        group = UserGroup.objects.get(pk=1001)
        group.contests.add(contest)
        url = reverse(
            "usergroup_detach_from_contest",
            kwargs={"contest_id": "c", "usergroup_id": 1001},
        )
        data = {"confirmation": True, "confirmation_sent": True}

        self._assertGroupAttached(contest, group)

        self.client.logout()
        self.client.post(url, data)
        self._assertGroupAttached(contest, group)

        self.client.login(username="teacher2005")
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self._assertGroupAttached(contest, group)

        self.client.login(username="test_admin")
        response = self.client.get(url)
        self.assertContains(response, "Are you sure you want to remove group")
        self._assertGroupAttached(contest, group)

        self.assertEqual(self.client.post(url, data).status_code, 302)
        self._assertGroupNotAttached(contest, group)

    def test_pupils_site(self):
        self.assertTrue(self.client.login(username="test_user"))  # teacher

        user = User.objects.get(username="test_user")
        contest = Contest.objects.get(id="c")
        make_user_contest_admin(user, contest)
        change_contest_type(contest)

        self.client.get("/c/c/")
        url = reverse("show_members", kwargs={"member_type": "pupil"})
        response = self.client.get(url)

        self.assertContains(response, "Add new group to this contest")
        self.assertContains(response, "Groups")
        self.assertContains(response, "Members")
        self.assertNotContains(response, "Create new group from members below")
        self.assertContains(response, "You have not added any group to this contest yet.")

        participant = Participant(contest=contest, user=user)
        participant.save()

        url = reverse("show_members", kwargs={"member_type": "pupil"})
        response = self.client.get(url)

        self.assertContains(response, "Add new group to this contest")
        self.assertContains(response, "Create new group from members below")
        self.assertContains(response, "You have not added any group to this contest yet.")

        group = UserGroup.objects.get(id=1003)
        group.contests.add(contest)
        group.save()

        url = reverse("show_members", kwargs={"member_type": "pupil"})
        response = self.client.get(url)

        self.assertContains(response, "Add new group to this contest")
        self.assertContains(response, "Create new group from members below")
        self.assertContains(response, "teacher group")
        self.assertContains(response, "Modify group")
        self.assertContains(response, "Test User 3")
        self.assertContains(response, "Remove group from this contest")
        self.assertNotContains(response, "You have not added any group to this contest yet.")

        with self.modify_settings(INSTALLED_APPS={"remove": "oioioi.usergroups"}):
            url = reverse("show_members", kwargs={"member_type": "pupil"})
            response = self.client.get(url)

            self.assertNotContains(response, "Add new group to this contest")
            self.assertNotContains(response, "Create new group from members below")
            self.assertNotContains(response, "Modify groups")
            self.assertNotContains(response, "You have not added any group to this contest yet.")

        groups = UserGroup.objects.all()
        for usergroup in groups:
            usergroup.delete()

        url = reverse("show_members", kwargs={"member_type": "pupil"})
        response = self.client.get(url)

        self.assertNotContains(response, "Add new group to this contest")
        self.assertContains(response, "Create new group from members below")
        self.assertNotContains(response, "Remove group from this contest")
        self.assertNotContains(response, "You have not added any group to this contest yet.")

        participant.delete()

        url = reverse("show_members", kwargs={"member_type": "pupil"})
        response = self.client.get(url)

        self.assertNotContains(response, "Create new group from members below")


class TestUserGroupRankings(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_extra_rounds",
        "test_ranking_data",
        "test_permissions",
        "test_usergroups_rankings",
    ]

    def test_ranking_view(self):
        contest = Contest.objects.get(id="c")

        # There are two users in the contest.
        self.assertTrue(self.client.login(username="test_admin"))
        url = reverse("default_ranking", kwargs={"contest_id": contest.id})

        response = self.client.get(url)
        self.assertContains(response, "Test User")
        self.assertContains(response, "Test User 2")

        # User group ranking. There are two users in the contest, but only one in this group.
        url = reverse("ranking", kwargs={"contest_id": contest.id, "key": "g2001"})

        # Log in as user in the user group.
        self.assertTrue(self.client.login(username="test_user"))
        response = self.client.get(url)
        self.assertContains(response, "Test User")
        self.assertNotContains(response, "Test User 2")
        for problem_name in ["zad1", "zad2", "zad3", "zad4"]:
            self.assertContains(response, problem_name)

        # Admin can see everything.
        self.assertTrue(self.client.login(username="test_admin"))
        response = self.client.get(url)
        self.assertContains(response, "Test User")
        self.assertNotContains(response, "Test User 2")

        # Log in as user not in the user group.
        self.assertTrue(self.client.login(username="test_user2"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_probleminstance_invalidation(self):
        contest = Contest.objects.get(id="c")

        rc = contest.controller.ranking_controller()
        pi = ProblemInstance.objects.filter(contest=contest).first()

        def make_ranking_for_key(perm, partial_key):
            key = perm + "#" + partial_key
            return Ranking.objects.get_or_create(contest=contest, key=key, needs_recalculation=False)[0]

        usergroup_ranking = make_ranking_for_key("admin", "g2001")
        contest_ranking = make_ranking_for_key("admin", "c")
        self.assertTrue(contest_ranking.is_up_to_date())
        self.assertTrue(usergroup_ranking.is_up_to_date())

        round = pi.round
        self.assertIsNotNone(round)
        pi.round = None
        pi.save()
        with self.captureOnCommitCallbacks(execute=True):
            rc.invalidate_pi(pi)
        self.assertTrue(contest_ranking.is_up_to_date())
        self.assertTrue(usergroup_ranking.is_up_to_date())

        pi.round = round
        pi.save()
        with self.captureOnCommitCallbacks(execute=True):
            rc.invalidate_pi(pi)
        contest_ranking.refresh_from_db()
        usergroup_ranking.refresh_from_db()
        self.assertFalse(contest_ranking.is_up_to_date())
        self.assertFalse(usergroup_ranking.is_up_to_date())

    def test_recalculating_ranking_of_deleted_user_group(self):
        contest = Contest.objects.get(id="c")
        Ranking.objects.create(contest=contest, key="admin#g2001")

        # The stored ranking of a deleted user group stays in the database
        # and is invalidated together with the rest of the contest.
        UserGroup.objects.get(id=2001).delete()
        Ranking.invalidate_contest(contest)
        Ranking.objects.update(cooldown_date=timezone.now() - timedelta(seconds=1))

        recalculate(choose_for_recalculation())

        ranking = Ranking.objects.get(contest=contest, key="admin#g2001")
        self.assertTrue(ranking.is_up_to_date())
        self.assertEqual(ranking.serialized["rows"], [])


class RemoveUserGroupRankingsTest(TestCase):
    fixtures = [
        "test_users",
        "test_contest",
        "test_full_package",
        "test_problem_instance",
        "test_submission",
        "test_extra_rounds",
        "test_ranking_data",
        "test_permissions",
        "test_usergroups_rankings",
    ]

    @override_settings(MOCK_RANKINGSD=False)
    def test_command(self):
        contest = Contest.objects.get(id="c")

        self.assertTrue(self.client.login(username="test_admin"))
        url1 = reverse("default_ranking", kwargs={"contest_id": contest.id})
        url2 = reverse("ranking", kwargs={"contest_id": contest.id, "key": "g2001"})

        # Create rankings, one normal and one user group.
        self.client.get(url1)
        self.client.get(url2)

        rankings = Ranking.objects.all()
        self.assertEqual(len(rankings), 2)

        call_command("remove_user_group_rankings")

        rankings = Ranking.objects.all()
        self.assertEqual(len(rankings), 1)
