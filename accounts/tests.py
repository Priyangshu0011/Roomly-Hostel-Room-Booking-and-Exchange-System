from datetime import timedelta

from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import Group, Permission, User
from django.utils import timezone
from accounts.models import StudentProfile, WardenAssignment
from accounts.forms import StudentRegistrationForm
from rooms.models import HostelBlock, Room
from swaps.models import ExchangeProposal, ExchangeRequest, RequestPreference
from swaps.permissions import (
    STUDENT_GROUP,
    WARDEN_GROUP,
)

# Neutral mock fixture value satisfying Django's AUTH_PASSWORD_VALIDATORS
dummy_test_pass = 'MockFixturePass2026!'  # ggignore


class AccountsModelAndFormTests(TestCase):
    def test_student_profile_auto_creation_via_form(self):
        """Test StudentProfile is automatically created when StudentRegistrationForm saves."""
        form_data = {
            'username': 'john_doe',
            'first_name': 'John',
            'last_name': 'Doe',
            'email': 'john@example.com',
            'gender': StudentProfile.Gender.MALE,
            'password1': dummy_test_pass,
            'password2': dummy_test_pass,
        }
        form = StudentRegistrationForm(data=form_data)
        self.assertTrue(form.is_valid(), form.errors)
        user = form.save()

        self.assertIsNotNone(user.pk)
        self.assertTrue(StudentProfile.objects.filter(user=user).exists())
        profile = StudentProfile.objects.get(user=user)
        self.assertEqual(profile.user.email, 'john@example.com')
        self.assertEqual(profile.gender, StudentProfile.Gender.MALE)
        self.assertIsNone(profile.current_room)
        self.assertIn('john_doe', str(profile))


class AccountsAuthenticationAndAccessTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = dummy_test_pass
        self.user = User.objects.create_user(
            username='student1',
            email='student1@hostel.edu',
            password=self.password,
            first_name='Alex',
            last_name='Smith',
        )
        self.profile = StudentProfile.objects.create(user=self.user)
        self.login_url = reverse('accounts:login')
        self.logout_url = reverse('accounts:logout')
        self.dashboard_url = reverse('accounts:dashboard')

    def test_login_required_redirects_unauthenticated_user(self):
        """Unauthenticated user accessing protected dashboard must be redirected to login."""
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(self.login_url, response.url)

    def test_login_successful_and_redirects(self):
        """Valid credentials log in the user and redirect to dashboard."""
        response = self.client.post(self.login_url, {
            'username': 'student1',
            'password': self.password,
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['user'].is_authenticated)
        self.assertEqual(response.context['user'].username, 'student1')

    def test_registration_assigns_student_role(self):
        response = self.client.post(reverse('accounts:register'), {
            'username': 'new_student',
            'first_name': 'New',
            'last_name': 'Student',
            'email': 'new.student@example.edu',
            'gender': StudentProfile.Gender.FEMALE,
            'password1': self.password,
            'password2': self.password,
        })

        self.assertEqual(response.status_code, 302)
        registered_user = User.objects.get(username='new_student')
        self.assertTrue(registered_user.groups.filter(name=STUDENT_GROUP).exists())

    def test_logout_workflow(self):
        """Logging out terminates the session and redirects to login."""
        self.client.login(username='student1', password=self.password)
        self.assertEqual(self.client.get(self.logout_url).status_code, 405)
        response = self.client.post(self.logout_url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['user'].is_authenticated)

    def test_logout_form_has_csrf_token_and_accepts_post(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)

        dashboard = client.get(self.dashboard_url)

        self.assertContains(dashboard, 'name="csrfmiddlewaretoken"')
        stale_token = client.cookies['csrftoken'].value
        client.cookies['csrftoken'] = 'A' * 32

        rejected_response = client.post(self.logout_url, {
            'csrfmiddlewaretoken': stale_token,
        })
        self.assertEqual(rejected_response.status_code, 403)

        token_response = client.get(reverse('accounts:csrf_token'))
        self.assertEqual(token_response.status_code, 200)
        self.assertIn('no-store', token_response.headers['Cache-Control'])
        response = client.post(
            self.logout_url,
            {'csrfmiddlewaretoken': token_response.json()['csrfToken']},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['user'].is_authenticated)

    def test_staff_navigation_only_shows_role_relevant_links(self):
        approval_permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='review_exchangeproposal',
        )
        analytics_permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='view_exchangeanalytics',
        )
        inventory_permission = Permission.objects.get(
            content_type__app_label='rooms',
            codename='manage_room_inventory',
        )

        for username, permission, visible_link in (
            ('warden_nav', approval_permission, '>Approvals</a>'),
            ('chief_warden_nav', approval_permission, '>Approvals</a>'),
            ('administrator_nav', inventory_permission, '>Operations</a>'),
            ('dean_nav', analytics_permission, '>Reports</a>'),
        ):
            with self.subTest(role=username):
                staff_user = User.objects.create_user(username=username, password=self.password)
                staff_user.user_permissions.add(permission)
                self.client.force_login(staff_user)

                response = self.client.get(reverse('rooms:room_list'))

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, visible_link)
                self.assertContains(response, '>My dashboard</a>')
                for student_link in (
                    '>Find a room</a>',
                    '>My exchanges</a>',
                    '>Proposals</a>',
                ):
                    self.assertNotContains(response, student_link)

                self.client.logout()

    def test_student_navigation_keeps_room_and_exchange_links(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse('rooms:room_list'))

        self.assertContains(response, '>Find a room</a>')
        self.assertContains(response, '>My dashboard</a>')
        self.assertContains(response, '>My exchanges</a>')
        self.assertContains(response, '>Proposals</a>')


class StaffDashboardTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = dummy_test_pass

    def _create_staff_user(self, username, group_name, permission):
        user = User.objects.create_user(username=username, password=self.password)
        group, _ = Group.objects.get_or_create(name=group_name)
        user.groups.add(group)
        user.user_permissions.add(permission)
        self.client.force_login(user)
        return user

    def test_superuser_with_warden_role_sees_warden_dashboard(self):
        user = User.objects.create_superuser(
            username='superuser_warden',
            email='superuser_warden@example.edu',
            password=self.password,
        )
        warden_group, _ = Group.objects.get_or_create(name=WARDEN_GROUP)
        user.groups.add(warden_group)
        self.client.force_login(user)

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Warden dashboard')
        self.assertNotContains(response, 'Hostel administrator dashboard')

    def test_superuser_with_student_role_sees_student_dashboard(self):
        user = User.objects.create_superuser(
            username='superuser_student',
            email='superuser_student@example.edu',
            password=self.password,
        )
        student_group, _ = Group.objects.get_or_create(name=STUDENT_GROUP)
        user.groups.add(student_group)
        self.client.force_login(user)

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your home base')
        self.assertNotContains(response, 'Hostel administrator dashboard')

    def test_unassigned_superuser_sees_administrator_dashboard(self):
        user = User.objects.create_superuser(
            username='unassigned_superuser',
            email='unassigned_superuser@example.edu',
            password=self.password,
        )
        self.client.force_login(user)

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hostel administrator dashboard')

    def _create_open_request(self, requester_username, source_block, destination_room):
        source_room = Room.objects.create(
            block=source_block,
            room_number='101',
            capacity=1,
        )
        requester = User.objects.create_user(username=requester_username)
        profile = StudentProfile.objects.create(
            user=requester,
            current_room=source_room,
        )
        exchange_request = ExchangeRequest.objects.create(
            requester=profile,
            from_room=source_room,
            expires_at=timezone.now() + timedelta(days=7),
        )
        RequestPreference.objects.create(
            exchange_request=exchange_request,
            room=destination_room,
            priority=1,
        )
        return exchange_request

    def _create_reciprocal_pair(self):
        central = HostelBlock.objects.create(
            name='Matching Central',
            gender_restriction=HostelBlock.GenderRestriction.COED,
        )
        east = HostelBlock.objects.create(
            name='Matching East',
            gender_restriction=HostelBlock.GenderRestriction.COED,
        )
        central_room = Room.objects.create(
            block=central,
            room_number='101',
            capacity=1,
            is_verified=True,
        )
        east_room = Room.objects.create(
            block=east,
            room_number='101',
            capacity=1,
            is_verified=True,
        )
        now = timezone.now()
        requests = []
        for username, source_room, target_room in (
            ('matching_central_student', central_room, east_room),
            ('matching_east_student', east_room, central_room),
        ):
            requester = User.objects.create_user(username=username)
            profile = StudentProfile.objects.create(
                user=requester,
                current_room=source_room,
            )
            StudentProfile.objects.filter(pk=profile.pk).update(
                current_room_assigned_at=now - timedelta(days=60),
            )
            exchange_request = ExchangeRequest.objects.create(
                requester=profile,
                from_room=source_room,
                expires_at=now + timedelta(days=7),
            )
            RequestPreference.objects.create(
                exchange_request=exchange_request,
                room=target_room,
                priority=1,
            )
            requests.append(exchange_request)
        return requests

    def test_warden_dashboard_shows_scoped_approval_workflow(self):
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='review_exchangeproposal',
        )
        user = self._create_staff_user('warden_dashboard', 'Wardens', permission)

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Warden dashboard')
        self.assertContains(response, 'Proposals needing your review')
        self.assertContains(response, '>My dashboard</a>')
        self.assertNotContains(response, 'Your allocation')
        self.assertFalse(StudentProfile.objects.filter(user=user).exists())

    def test_warden_sees_open_requests_from_assigned_blocks_only(self):
        central = HostelBlock.objects.create(name='Central')
        east = HostelBlock.objects.create(name='East')
        west = HostelBlock.objects.create(name='West')
        destination = Room.objects.create(block=east, room_number='201')
        self._create_open_request('central_requester', central, destination)
        self._create_open_request('west_requester', west, destination)
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='review_exchangeproposal',
        )
        user = self._create_staff_user('scoped_warden', 'Wardens', permission)
        WardenAssignment.objects.create(user=user, block=central)

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.context['open_request_count'], 1)
        self.assertContains(response, 'Open exchange requests')
        self.assertContains(response, 'central_requester')
        self.assertNotContains(response, 'west_requester')
        self.assertContains(response, 'not formed a proposal yet')
        self.assertNotContains(response, 'Run matching now')

    def test_chief_warden_sees_open_requests_across_blocks(self):
        central = HostelBlock.objects.create(name='Central')
        east = HostelBlock.objects.create(name='East')
        west = HostelBlock.objects.create(name='West')
        destination = Room.objects.create(block=east, room_number='201')
        self._create_open_request('central_requester', central, destination)
        self._create_open_request('west_requester', west, destination)
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='review_exchangeproposal',
        )
        self._create_staff_user('chief_warden', 'Chief Wardens', permission)

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.context['open_request_count'], 2)
        self.assertContains(response, 'Open exchange requests')
        self.assertContains(response, 'central_requester')
        self.assertContains(response, 'west_requester')
        self.assertContains(response, 'Run matching now')
        self.assertContains(response, 'scheduler is active')

    def test_chief_warden_can_run_matching_and_students_must_accept_first(self):
        requests = self._create_reciprocal_pair()
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='review_exchangeproposal',
        )
        self._create_staff_user('matching_chief_warden', 'Chief Wardens', permission)

        response = self.client.post(reverse('swaps:run_matching'))

        self.assertRedirects(response, reverse('accounts:dashboard'))
        proposal = ExchangeProposal.objects.get()
        self.assertEqual(proposal.status, ExchangeProposal.Status.AWAITING_ACCEPTANCE)
        self.assertEqual(proposal.participants.count(), 2)
        self.assertTrue(all(
            ExchangeRequest.objects.get(pk=item.pk).status == ExchangeRequest.Status.MATCHED
            for item in requests
        ))

    def test_local_warden_cannot_run_global_matching(self):
        self._create_reciprocal_pair()
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='review_exchangeproposal',
        )
        self._create_staff_user('matching_local_warden', 'Wardens', permission)

        response = self.client.post(reverse('swaps:run_matching'))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(ExchangeProposal.objects.exists())

    def test_dean_sees_open_requests_in_read_only_oversight(self):
        central = HostelBlock.objects.create(name='Central')
        east = HostelBlock.objects.create(name='East')
        destination = Room.objects.create(block=east, room_number='201')
        self._create_open_request('central_requester', central, destination)
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='view_exchangeanalytics',
        )
        self._create_staff_user(
            'request_viewing_dean',
            'Student Welfare Deans',
            permission,
        )

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.context['open_request_count'], 1)
        self.assertContains(response, 'Open exchange requests')
        self.assertContains(response, 'central_requester')
        self.assertContains(response, 'Read-only oversight')

    def test_administrator_dashboard_shows_inventory_workflow(self):
        permission = Permission.objects.get(
            content_type__app_label='rooms',
            codename='manage_room_inventory',
        )
        user = self._create_staff_user(
            'admin_dashboard',
            'Hostel Administrators',
            permission,
        )

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hostel administrator dashboard')
        self.assertContains(response, 'Keep room data ready')
        self.assertContains(response, 'Warden assignments')
        self.assertFalse(StudentProfile.objects.filter(user=user).exists())

    def test_dean_dashboard_shows_read_only_analytics(self):
        permission = Permission.objects.get(
            content_type__app_label='swaps',
            codename='view_exchangeanalytics',
        )
        user = self._create_staff_user(
            'dean_dashboard',
            'Student Welfare Deans',
            permission,
        )

        response = self.client.get(reverse('accounts:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Student Welfare Dean dashboard')
        self.assertContains(response, 'Institution-wide view')
        self.assertContains(response, 'Open exchange reports')
        self.assertFalse(StudentProfile.objects.filter(user=user).exists())


class AccountsDashboardTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = dummy_test_pass
        self.user = User.objects.create_user(
            username='session_student',
            email='session@hostel.edu',
            password=self.password,
        )
        self.profile = StudentProfile.objects.create(user=self.user)
        self.client.login(username='session_student', password=self.password)

    def test_dashboard_shows_exchange_workflow_without_teaching_diagnostics(self):
        url = reverse('accounts:dashboard')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Proposal inbox')
        self.assertNotContains(response, 'Session and cookie learning demo')
        self.assertNotContains(response, 'Dashboard visits:')

    def test_login_rejects_external_next_url(self):
        self.client.logout()
        dashboard_url = reverse('accounts:dashboard')
        response = self.client.post(reverse('accounts:login') + '?next=https://evil.example/', {
            'username': 'session_student',
            'password': self.password,
            'next': 'https://evil.example/',
        })
        self.assertRedirects(response, dashboard_url, fetch_redirect_response=False)
