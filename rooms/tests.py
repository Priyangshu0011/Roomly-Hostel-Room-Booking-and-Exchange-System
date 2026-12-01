from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import StudentProfile, WardenAssignment
from rooms.models import HostelBlock, Room
from swaps.models import (
    Approval,
    AuditEntry,
    ExchangeProposal,
    ExchangeRequest,
    ProposalParticipant,
    TransferRecord,
)
from swaps.services import approve_proposal


class RoomDirectoryTests(TestCase):
    def setUp(self):
        self.block = HostelBlock.objects.create(
            name='North House',
            gender_restriction=HostelBlock.GenderRestriction.COED,
        )
        self.available_room = Room.objects.create(
            block=self.block,
            room_number='101',
            capacity=2,
            is_verified=True,
        )
        self.full_room = Room.objects.create(
            block=self.block,
            room_number='102',
            capacity=1,
            is_verified=True,
        )
        resident = User.objects.create_user(
            username='resident',
            email='resident@example.com',
            first_name='Private',
            last_name='Resident',
        )
        StudentProfile.objects.create(user=resident, current_room=self.full_room)

    def test_available_filter_uses_room_occupancy(self):
        response = self.client.get(reverse('rooms:room_list'), {'available': '1'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['rooms']), [self.available_room])
        self.assertEqual(response.context['available_rooms_count'], 1)

    def test_capacity_filter_only_returns_matching_rooms(self):
        response = self.client.get(reverse('rooms:room_list'), {'capacity': '2'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['rooms']), [self.available_room])
        self.assertEqual(response.context['selected_capacity_int'], 2)

    def test_public_room_detail_does_not_expose_resident_personal_details(self):
        response = self.client.get(
            reverse('rooms:room_detail', kwargs={'room_id': self.full_room.id})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1 / 1 residents')
        self.assertNotContains(response, 'resident@example.com')
        self.assertNotContains(response, 'Private Resident')

    def test_student_directory_and_room_details_hide_other_gender_blocks(self):
        male_block = HostelBlock.objects.create(
            name='Male-only North',
            gender_restriction=HostelBlock.GenderRestriction.MALE,
        )
        female_block = HostelBlock.objects.create(
            name='Female-only South',
            gender_restriction=HostelBlock.GenderRestriction.FEMALE,
        )
        male_room = Room.objects.create(
            block=male_block,
            room_number='201',
            capacity=2,
            is_verified=True,
        )
        female_room = Room.objects.create(
            block=female_block,
            room_number='301',
            capacity=2,
            is_verified=True,
        )
        male_student = User.objects.create_user(username='male_room_browser')
        StudentProfile.objects.create(
            user=male_student,
            current_room=self.available_room,
            gender=StudentProfile.Gender.MALE,
        )
        female_student = User.objects.create_user(username='female_room_browser')
        StudentProfile.objects.create(
            user=female_student,
            current_room=self.available_room,
            gender=StudentProfile.Gender.FEMALE,
        )

        self.client.force_login(male_student)
        male_directory = self.client.get(reverse('rooms:room_list'))
        self.assertEqual(
            set(male_directory.context['rooms'].values_list('pk', flat=True)),
            {self.available_room.pk, self.full_room.pk, male_room.pk},
        )
        self.assertNotContains(male_directory, 'Female-only South')
        self.assertEqual(
            self.client.get(
                reverse('rooms:room_detail', kwargs={'room_id': female_room.pk}),
            ).status_code,
            404,
        )

        self.client.force_login(female_student)
        female_directory = self.client.get(reverse('rooms:room_list'))
        self.assertEqual(
            set(female_directory.context['rooms'].values_list('pk', flat=True)),
            {self.available_room.pk, self.full_room.pk, female_room.pk},
        )
        self.assertNotContains(female_directory, 'Male-only North')
        self.assertEqual(
            self.client.get(
                reverse('rooms:room_detail', kwargs={'room_id': male_room.pk}),
            ).status_code,
            404,
        )

    def test_unclassified_student_only_sees_coed_blocks(self):
        male_block = HostelBlock.objects.create(
            name='Restricted North',
            gender_restriction=HostelBlock.GenderRestriction.MALE,
        )
        Room.objects.create(
            block=male_block,
            room_number='201',
            capacity=2,
            is_verified=True,
        )
        student = User.objects.create_user(username='unclassified_room_browser')
        StudentProfile.objects.create(
            user=student,
            current_room=self.available_room,
            gender=StudentProfile.Gender.UNDISCLOSED,
        )
        self.client.force_login(student)

        response = self.client.get(reverse('rooms:room_list'))

        self.assertEqual(
            list(response.context['rooms'].values_list('pk', flat=True)),
            [self.available_room.pk, self.full_room.pk],
        )
        self.assertNotContains(response, 'Restricted North')

    def test_room_directory_and_health_check_render(self):
        self.assertEqual(self.client.get('/').status_code, 302)
        self.assertEqual(self.client.get('/healthz/').json(), {'status': 'ok'})
        response = self.client.get(reverse('rooms:room_list'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Project guide')

    def test_unverified_room_is_hidden_from_students(self):
        self.available_room.is_verified = False
        self.available_room.save()

        response = self.client.get(reverse('rooms:room_list'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Room 101')
        self.assertEqual(list(response.context['rooms']), [self.full_room])

    def test_inventory_operations_are_staff_only(self):
        response = self.client.get(reverse('rooms:operations'))
        self.assertEqual(response.status_code, 302)

        student = User.objects.create_user(username='ordinary_student')
        self.client.force_login(student)
        self.assertEqual(self.client.get(reverse('rooms:operations')).status_code, 403)

        administrator = User.objects.create_superuser(
            username='hostel_admin',
            email='admin@example.edu',
            password='SafeTestPassword123!',
        )
        self.client.force_login(administrator)
        response = self.client.get(reverse('rooms:operations'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Verify rooms')


class P04SampleDataCommandTests(TestCase):
    def test_seeded_room_capacities_are_consistent_across_all_blocks(self):
        extra_block = HostelBlock.objects.create(name='Additional House')
        Room.objects.create(block=extra_block, room_number='104', capacity=1)
        Room.objects.create(block=extra_block, room_number='105', capacity=1)

        call_command('seed_p04_data', stdout=StringIO())

        for block in HostelBlock.objects.all():
            self.assertEqual(
                Room.objects.get(block=block, room_number='104').capacity,
                3,
            )
            self.assertEqual(
                Room.objects.get(block=block, room_number='105').capacity,
                4,
            )

    def test_seeded_proposals_use_matched_requests_and_are_idempotent(self):
        call_command('seed_p04_data', stdout=StringIO())

        proposals = list(ExchangeProposal.objects.order_by('cycle_length'))
        self.assertEqual([proposal.cycle_length for proposal in proposals], [2, 3])
        self.assertEqual(
            {proposal.status for proposal in proposals},
            {
                ExchangeProposal.Status.AWAITING_ACCEPTANCE,
                ExchangeProposal.Status.AWAITING_APPROVAL,
            },
        )
        self.assertEqual(ExchangeRequest.objects.count(), 5)
        self.assertEqual(
            ExchangeRequest.objects.filter(status=ExchangeRequest.Status.MATCHED).count(),
            5,
        )
        self.assertEqual(WardenAssignment.objects.count(), 5)

        for proposal in proposals:
            participants = list(
                ProposalParticipant.objects.filter(proposal=proposal).select_related(
                    'exchange_request',
                )
            )
            self.assertEqual(len(participants), proposal.cycle_length)
            for participant in participants:
                self.assertEqual(
                    participant.exchange_request.status,
                    ExchangeRequest.Status.MATCHED,
                )
                self.assertTrue(
                    participant.exchange_request.preferences.filter(
                        room_id=participant.to_room_id,
                    ).exists(),
                )
            if proposal.status == ExchangeProposal.Status.AWAITING_APPROVAL:
                self.assertTrue(all(
                    participant.response == ProposalParticipant.Response.ACCEPTED
                    for participant in participants
                ))

        call_command('seed_p04_data', stdout=StringIO())
        self.assertEqual(ExchangeProposal.objects.count(), 2)
        self.assertEqual(ExchangeRequest.objects.count(), 5)

    def test_reset_sample_workflow_reseeds_students_without_warden_approval(self):
        call_command('seed_p04_data', stdout=StringIO())
        approved_proposal = ExchangeProposal.objects.get(
            status=ExchangeProposal.Status.AWAITING_APPROVAL,
        )
        approver = User.objects.create_superuser(
            username='sample_warden',
            email='sample.warden@example.edu',
            password='SafeTestPassword123!',
        )
        approve_proposal(
            approved_proposal.pk,
            approver,
            Approval.Decision.APPROVED,
            'Sample approval before reset.',
        )
        old_request_ids = set(ExchangeRequest.objects.values_list('pk', flat=True))

        call_command(
            'seed_p04_data',
            reset_sample_workflow=True,
            stdout=StringIO(),
        )

        self.assertEqual(ExchangeRequest.objects.count(), 5)
        self.assertTrue(old_request_ids.isdisjoint(
            ExchangeRequest.objects.values_list('pk', flat=True),
        ))
        self.assertEqual(Approval.objects.count(), 0)
        self.assertEqual(TransferRecord.objects.count(), 0)
        self.assertEqual(
            ExchangeRequest.objects.filter(status=ExchangeRequest.Status.MATCHED).count(),
            5,
        )
        self.assertEqual(
            set(ExchangeProposal.objects.values_list('status', flat=True)),
            {
                ExchangeProposal.Status.AWAITING_ACCEPTANCE,
                ExchangeProposal.Status.AWAITING_APPROVAL,
            },
        )
        self.assertEqual(AuditEntry.objects.filter(action='demo.sample_workflow_reset').count(), 1)

        expected_rooms = {
            'aarav': ('North House', '101'),
            'isha': ('South House', '101'),
            'kabir': ('East House', '101'),
            'meera': ('West House', '101'),
            'rohan': ('Central House', '101'),
        }
        for username, (block_name, room_number) in expected_rooms.items():
            profile = StudentProfile.objects.select_related(
                'user',
                'current_room__block',
            ).get(user__username=username)
            self.assertEqual(profile.current_room.block.name, block_name)
            self.assertEqual(profile.current_room.room_number, room_number)
