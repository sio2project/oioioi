import os

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from oioioi.contests.models import Contest
from oioioi.contests.utils import can_admin_contest
from oioioi.filetracker.utils import stream_file
from oioioi.problems.forms import PackageUploadForm
from oioioi.problems.models import Problem, ProblemPackage
from oioioi.problems.problem_sources import UploadedPackageSource
from oioioi.problems.serializers import (
    PackageReuploadSerializer,
    PackageUploadSerializer,
)
from oioioi.problems.utils import can_admin_problem
from oioioi.programs.models import Test


def _check_permissions(request, contest=None, existing_problem=None):
    if not request.user.has_perm("problems.problems_db_admin"):
        if contest and (not can_admin_contest(request.user, contest)):
            return False
    if existing_problem:
        if not can_admin_problem(request, existing_problem):
            return False
    return True


class PackageUploadQueryView(APIView):
    """Endpoint that given package_id returns package_status.
    Possible values for the package_status are:
    - "OK": if the package was successfully uploaded (if so, the problem_id is returned,
    if one is available),
    - "ERR": if the package upload failed (if so, info describing an error is returned,
    if one is available),
    - "?": if the package upload is pending.
    """

    permission_classes = (IsAuthenticated,)

    @staticmethod
    def check_permissions(request, contest=None, existing_problem=None):
        return _check_permissions(request, contest=contest, existing_problem=existing_problem)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="package_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                description="Id of the package whose status you can get.",
            ),
        ],
        responses={
            200: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
        },
    )
    def get(self, request, package_id):
        package = get_object_or_404(ProblemPackage, id=package_id)
        if not self.check_permissions(request, package.contest, package.problem):
            return Response({"message": _("Permission denied.")}, status=status.HTTP_403_FORBIDDEN)

        response = {"package_status": package.status}
        if response["package_status"] == "OK":
            if package.problem is not None:
                response["problem_id"] = package.problem.id
        elif response["package_status"] == "ERR":
            if package.info is not None:
                response["info"] = package.info

        return Response(response, status=status.HTTP_200_OK)


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class BasePackageUploadView(APIView):
    parser_class = (MultiPartParser,)
    permission_classes = (IsAuthenticated,)
    serializer_class = None
    form_class = PackageUploadForm

    @staticmethod
    def check_permissions(request, contest=None, existing_problem=None):
        return _check_permissions(request, contest=contest, existing_problem=existing_problem)

    @staticmethod
    def prepare_data(dictionary):
        raise NotImplementedError

    @staticmethod
    def submit_upload_form(form, request, contest, existing_problem):
        return UploadedPackageSource().handle_form(form, request, contest, existing_problem)

    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(data=request.data)
        if serializer.is_valid():
            data = self.prepare_data(serializer.validated_data)

            contest = data.get("contest")
            existing_problem = data.get("existing_problem")
            form_data = data.get("form_data")

            if not self.check_permissions(request, contest, existing_problem):
                return Response(
                    {"message": _("Permission denied.")},
                    status=status.HTTP_403_FORBIDDEN,
                )

            form = self.form_class(contest, existing_problem, form_data, request.FILES)
            if form_data.get("round_id"):
                form.data["round_id"] = form_data["round_id"]

            result = self.submit_upload_form(form, request, contest, existing_problem)

            if result is not None and result.package_ids:
                return Response({"package_id": result.package_ids[0]}, status=status.HTTP_201_CREATED)
            else:
                return Response(form.errors, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PackageUploadView(BasePackageUploadView):
    """Endpoint allowing for uploading problem packages.
    Each uploaded problem has to be bound to some round and contest.
    """

    serializer_class = PackageUploadSerializer

    @staticmethod
    def prepare_data(dictionary):
        contest_id = dictionary["contest_id"]
        round_name = dictionary["round_name"]

        contest = Contest.objects.filter(id=contest_id).first()
        existing_problem = None

        form_data = {
            "contest_id": contest.id,
            "round_id": contest.round_set.filter(name=round_name).first().id,
        }

        data = {
            "contest": contest,
            "existing_problem": existing_problem,
            "form_data": form_data,
        }

        return data


class PackageReuploadView(BasePackageUploadView):
    """Endpoint allowing for reuploading problem packages.
    Substitutes package file corresponding to specified problem with uploaded package.
    """

    serializer_class = PackageReuploadSerializer

    @staticmethod
    def prepare_data(dictionary):
        contest = None
        existing_problem = get_object_or_404(Problem, id=dictionary["problem_id"])

        form_data = {}

        data = {
            "contest": contest,
            "existing_problem": existing_problem,
            "form_data": form_data,
        }

        return data


def _statement_example_tests(problem):
    # Sinolpack also marks "ocen" tests as EXAMPLE, but only the statement
    # examples are published here.
    return Test.objects.filter(
        problem_instance=problem.main_problem_instance,
        kind="EXAMPLE",
    ).exclude(name__contains="ocen")


problem_site_key_parameter = OpenApiParameter(
    name="problem_site_key",
    type=OpenApiTypes.STR,
    location=OpenApiParameter.PATH,
    description="Unique key of the problem in the problemset. You can find it after /problemset/problem/ in the URL of any page of the problem.",
)


@extend_schema(
    parameters=[problem_site_key_parameter],
    responses={
        200: OpenApiTypes.OBJECT,
        404: OpenApiTypes.OBJECT,
    },
    description="List the example tests of a problem with URLs of their input and output files.",
)
@api_view(["GET"])
def problemset_example_tests(request, problem_site_key):
    problem = get_object_or_404(Problem, problemsite__url_key=problem_site_key)
    tests = _statement_example_tests(problem).order_by("order", "name")

    result = []
    for test in tests:
        basename = f"{problem.short_name}{test.name}"
        result.append(
            {
                "name": test.name,
                "in_url": reverse(
                    "api_problemset_example_test_file",
                    kwargs={"problem_site_key": problem_site_key, "filename": f"{basename}.in"},
                )
                if test.input_file
                else None,
                "out_url": reverse(
                    "api_problemset_example_test_file",
                    kwargs={"problem_site_key": problem_site_key, "filename": f"{basename}.out"},
                )
                if test.output_file
                else None,
            }
        )

    return Response(result)


@extend_schema(
    parameters=[
        problem_site_key_parameter,
        OpenApiParameter(
            name="filename",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.PATH,
            description="File name from the in_url or out_url of an example test: <problem short name><test name>.in or .out.",
        ),
    ],
    responses={
        (200, "application/octet-stream"): OpenApiTypes.BINARY,
        404: OpenApiTypes.OBJECT,
    },
    description="Download the input or output file of an example test.",
)
@api_view(["GET"])
def problemset_example_test_file(request, problem_site_key, filename):
    problem = get_object_or_404(Problem, problemsite__url_key=problem_site_key)
    base, ext = os.path.splitext(filename)
    if ext not in (".in", ".out"):
        raise Http404

    short_name = problem.short_name
    if not base.startswith(short_name):
        raise Http404
    test_name = base[len(short_name) :]

    test = get_object_or_404(_statement_example_tests(problem), name=test_name)

    if ext == ".in":
        if not test.input_file:
            raise Http404
        return stream_file(test.input_file, filename)
    else:
        if not test.output_file:
            raise Http404
        return stream_file(test.output_file, filename)
