from django.db.models import Q

from accounts.models import StudentProfile
from .models import HostelBlock


def rooms_visible_to_student(queryset, profile):
    if profile.gender in (
        StudentProfile.Gender.MALE,
        StudentProfile.Gender.FEMALE,
    ):
        return queryset.filter(
            Q(block__gender_restriction=HostelBlock.GenderRestriction.COED)
            | Q(block__gender_restriction=profile.gender)
        )
    return queryset.filter(
        block__gender_restriction=HostelBlock.GenderRestriction.COED,
    )
