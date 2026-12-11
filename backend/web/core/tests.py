import uuid
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Complaint
from .views import get_complaint_priority


class ComplaintSubmissionTests(TestCase):

    def setUp(self):
        self.url = reverse('submit_complaint')
        # The AI calls hit the network, so they are stubbed out here.
        patcher_a = patch('core.views.analyze_complaint_with_ai')
        patcher_b = patch('core.views.check_duplicate_complaint')
        self.analyze = patcher_a.start()
        self.duplicate = patcher_b.start()
        self.addCleanup(patcher_a.stop)
        self.addCleanup(patcher_b.stop)

    def payload(self, **overrides):
        data = {
            'name': 'Asha Kumar',
            'email': 'asha@example.com',
            'category': 'women_safety',
            'title': 'Street lights not working',
            'description': 'The street lights near the bus stop are dark.',
            'location': 'Sector 12, Pune',
        }
        data.update(overrides)
        return data

    def test_form_page_renders(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    def test_valid_submission_creates_complaint(self):
        response = self.client.post(self.url, self.payload())

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'core/complaint_success.html')
        self.assertEqual(Complaint.objects.count(), 1)

        complaint = Complaint.objects.get()
        self.assertIsNotNone(complaint.tracking_id)
        self.assertEqual(complaint.status, 'pending')

    def test_missing_field_keeps_typed_values(self):
        response = self.client.post(
            self.url,
            self.payload(title='', location='Ward 4'),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Complaint.objects.count(), 0)
        # The typed data must survive the failed submit.
        self.assertContains(response, 'Ward 4')
        self.assertContains(response, 'Asha Kumar')
        self.assertContains(response, 'Please fill all the fields.')

    def test_over_long_title_is_rejected_not_a_crash(self):
        response = self.client.post(
            self.url,
            self.payload(title='x' * 250),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Complaint.objects.count(), 0)
        self.assertContains(response, '200 characters or fewer')

    def test_invalid_category_is_rejected(self):
        response = self.client.post(
            self.url,
            self.payload(category='not_a_category'),
        )

        self.assertEqual(Complaint.objects.count(), 0)
        self.assertContains(response, 'valid complaint category')

    def test_invalid_email_is_rejected(self):
        response = self.client.post(
            self.url,
            self.payload(email='not-an-email'),
        )

        self.assertEqual(Complaint.objects.count(), 0)
        self.assertContains(response, 'valid email address')

    def test_logged_in_submission_links_the_citizen(self):
        user = User.objects.create_user(
            username='asha',
            password='test-pass-123',
            email='asha@example.com',
        )
        self.client.force_login(user)

        self.client.post(self.url, self.payload())

        self.assertEqual(Complaint.objects.get().user, user)

    def test_logged_in_form_is_prefilled(self):
        user = User.objects.create_user(
            username='ravi',
            password='test-pass-123',
            email='ravi@example.com',
        )
        self.client.force_login(user)

        response = self.client.get(self.url)

        self.assertContains(response, 'ravi@example.com')


class TrackingTests(TestCase):

    def setUp(self):
        self.complaint = Complaint.objects.create(
            name='Asha',
            email='asha@example.com',
            category='student_rights',
            title='Ragging in hostel',
            description='Seniors are threatening first year students.',
            location='Hostel B',
        )
        self.url = reverse('track_complaint')

    def test_tracking_id_finds_complaint(self):
        response = self.client.post(
            self.url,
            {'tracking_id': str(self.complaint.tracking_id)},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ragging in hostel')
        self.assertContains(response, 'Hostel B')

    def test_deep_link_query_param_works(self):
        response = self.client.get(
            self.url,
            {'tracking_id': str(self.complaint.tracking_id)},
        )

        self.assertContains(response, 'Ragging in hostel')

    def test_garbage_tracking_id_does_not_crash(self):
        response = self.client.post(
            self.url,
            {'tracking_id': 'definitely-not-a-uuid'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid Tracking ID')

    def test_empty_tracking_id_asks_for_one(self):
        response = self.client.post(self.url, {'tracking_id': ''})

        self.assertContains(response, 'Please enter your Tracking ID')


class AdminPermissionTests(TestCase):

    def setUp(self):
        self.complaint = Complaint.objects.create(
            name='Asha',
            email='asha@example.com',
            category='other',
            title='Sample',
            description='Sample description',
            location='Somewhere',
        )
        self.staff = User.objects.create_user(
            username='officer',
            password='test-pass-123',
            is_staff=True,
        )

    def test_anonymous_cannot_assign_department(self):
        response = self.client.post(
            reverse('assign_department', args=[self.complaint.id]),
            {'assigned_department': 'Hacked Department'},
        )

        self.assertEqual(response.status_code, 302)
        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.assigned_department, '')

    def test_staff_can_assign_department(self):
        self.client.force_login(self.staff)

        self.client.post(
            reverse('assign_department', args=[self.complaint.id]),
            {'assigned_department': 'Municipal Water Board'},
        )

        self.complaint.refresh_from_db()
        self.assertEqual(
            self.complaint.assigned_department,
            'Municipal Water Board',
        )

    def test_staff_can_update_status(self):
        self.client.force_login(self.staff)

        self.client.post(
            reverse('update_complaint_status', args=[self.complaint.id]),
            {'status': 'resolved'},
        )

        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.status, 'resolved')

    def test_non_staff_cannot_reach_dashboard(self):
        user = User.objects.create_user(
            username='citizen',
            password='test-pass-123',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(response.status_code, 302)

    def test_dashboard_renders_for_staff(self):
        self.client.force_login(self.staff)

        response = self.client.get(reverse('admin_dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Dashboard Overview')


class PriorityTests(TestCase):

    def complaint(self, title, description=''):
        return Complaint(
            name='A',
            email='a@example.com',
            category='other',
            title=title,
            description=description,
            location='L',
        )

    def test_urgent_keyword_is_high(self):
        self.assertEqual(
            get_complaint_priority(self.complaint('Threat to my safety')),
            'High',
        )

    def test_delay_keyword_is_medium(self):
        self.assertEqual(
            get_complaint_priority(self.complaint('No response from office')),
            'Medium',
        )

    def test_plain_complaint_is_normal(self):
        self.assertEqual(
            get_complaint_priority(self.complaint('Request for documents')),
            'Normal',
        )

    def test_hindi_urgent_keyword_is_high(self):
        self.assertEqual(
            get_complaint_priority(self.complaint('मुझे खतरा है')),
            'High',
        )


class PageRenderTests(TestCase):

    def test_public_pages_render(self):
        for name in [
            'home',
            'submit_complaint',
            'track_complaint',
            'legal_assistant',
            'citizen_login',
            'citizen_register',
        ]:
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)

    def test_emergency_contacts_requires_login(self):
        response = self.client.get(reverse('emergency_contacts'))
        self.assertEqual(response.status_code, 302)

    def test_logout_message_is_displayed(self):
        """Flash messages used to be dropped by every page."""
        user = User.objects.create_user(
            username='asha',
            password='test-pass-123',
        )
        self.client.force_login(user)

        response = self.client.post(reverse('citizen_logout'), follow=True)

        self.assertContains(response, 'You have been logged out.')
