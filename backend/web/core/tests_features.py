"""Tests for the features added on top of the original complaint flow.

Kept in a separate module from `tests.py` so the original 24 tests stay
readable on their own; `manage.py test core` discovers both.
"""

import json
import uuid
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Complaint, EmergencyContact, LiveLocation


def make_complaint(**overrides):
    data = {
        'name': 'Asha Kumar',
        'email': 'asha@example.com',
        'category': 'student_rights',
        'title': 'Ragging in the hostel',
        'description': (
            'Seniors are threatening first year students in hostel B '
            'every night after 10 pm.'
        ),
        'location': 'Hostel B, Pune',
    }
    data.update(overrides)
    return Complaint.objects.create(**data)


def make_user(username='asha', **overrides):
    data = {
        'username': username,
        'password': 'test-pass-123',
        'email': f'{username}@example.com',
    }
    data.update(overrides)
    return User.objects.create_user(**data)


def make_staff(username='officer'):
    return make_user(username, is_staff=True)


class ModelBehaviourTests(TestCase):

    def test_status_step_tracks_the_flow(self):
        self.assertEqual(make_complaint(status='pending').status_step, 0)
        self.assertEqual(make_complaint(status='in_review').status_step, 1)
        self.assertEqual(make_complaint(status='resolved').status_step, 2)

    def test_rejected_has_no_flow_step_but_is_not_open(self):
        complaint = make_complaint(status='rejected')

        self.assertEqual(complaint.status_step, 0)
        self.assertFalse(complaint.is_open)

    def test_open_statuses(self):
        self.assertTrue(make_complaint(status='pending').is_open)
        self.assertTrue(make_complaint(status='in_review').is_open)

    def test_ai_priority_rank_orders_high_first(self):
        self.assertLess(
            make_complaint(ai_priority='high').ai_priority_rank,
            make_complaint(ai_priority='normal').ai_priority_rank,
        )

    def test_complaints_are_newest_first_by_default(self):
        first = make_complaint(title='First complaint')
        second = make_complaint(title='Second complaint')

        self.assertEqual(
            list(Complaint.objects.all()),
            [second, first],
        )

    def test_tracking_id_is_generated_and_unique(self):
        first = make_complaint()
        second = make_complaint()

        self.assertIsNotNone(first.tracking_id)
        self.assertNotEqual(first.tracking_id, second.tracking_id)


class HomePageTests(TestCase):

    def test_stats_count_only_relevant_statuses(self):
        make_complaint(status='pending')
        make_complaint(status='resolved')
        make_complaint(status='resolved')
        make_complaint(status='in_review')

        response = self.client.get(reverse('home'))

        self.assertEqual(response.context['stats']['total'], 4)
        self.assertEqual(response.context['stats']['resolved'], 2)
        self.assertEqual(response.context['stats']['in_review'], 1)

    def test_category_tiles_deep_link_into_the_form(self):
        response = self.client.get(reverse('home'))

        self.assertContains(
            response,
            f"{reverse('submit_complaint')}?category=women_safety",
        )


class ComplaintFormImprovementTests(TestCase):

    def setUp(self):
        self.url = reverse('submit_complaint')
        patcher_a = patch('core.views.analyze_complaint_with_ai')
        patcher_b = patch('core.views.check_duplicate_complaint')
        patcher_a.start()
        patcher_b.start()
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

    def test_category_query_parameter_preselects_the_option(self):
        response = self.client.get(self.url, {'category': 'women_safety'})

        self.assertContains(response, 'value="women_safety" selected')

    def test_unknown_category_query_parameter_is_ignored(self):
        response = self.client.get(self.url, {'category': 'not_a_category'})

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'value="not_a_category" selected')

    def test_short_description_is_rejected(self):
        response = self.client.post(self.url, self.payload(description='Too short'))

        self.assertEqual(Complaint.objects.count(), 0)
        self.assertContains(response, 'at least 20 characters')

    def test_short_name_is_rejected(self):
        response = self.client.post(self.url, self.payload(name='Al'))

        self.assertEqual(Complaint.objects.count(), 0)
        self.assertContains(response, 'at least 3 characters')

    def test_form_exposes_the_category_choices(self):
        response = self.client.get(self.url)

        for value, label in Complaint.CATEGORY_CHOICES:
            with self.subTest(category=value):
                self.assertContains(response, f'value="{value}"')

    def test_form_renders_accessible_labels(self):
        response = self.client.get(self.url)

        for field in ['name', 'email', 'category', 'title', 'description', 'location']:
            with self.subTest(field=field):
                self.assertContains(response, f'for="{field}"')
                self.assertContains(response, f'id="{field}"')


class MyComplaintsTests(TestCase):

    def setUp(self):
        self.user = make_user()
        self.other = make_user('ravi')
        self.url = reverse('my_complaints')

        self.mine = make_complaint(user=self.user, title='My own complaint')
        self.theirs = make_complaint(user=self.other, title='Someone else complaint')

    def test_requires_login(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn('/citizen/login/', response['Location'])

    def test_lists_only_the_signed_in_citizens_complaints(self):
        self.client.force_login(self.user)

        response = self.client.get(self.url)

        self.assertContains(response, 'My own complaint')
        self.assertNotContains(response, 'Someone else complaint')

    def test_counts_are_per_citizen(self):
        make_complaint(user=self.user, status='resolved', title='Resolved one')
        self.client.force_login(self.user)

        response = self.client.get(self.url)

        self.assertEqual(response.context['counts']['total'], 2)
        self.assertEqual(response.context['counts']['resolved'], 1)

    def test_status_filter_narrows_the_list(self):
        make_complaint(user=self.user, status='resolved', title='Closed complaint')
        self.client.force_login(self.user)

        response = self.client.get(self.url, {'status': 'resolved'})

        self.assertContains(response, 'Closed complaint')
        self.assertNotContains(response, 'My own complaint')

    def test_invalid_status_filter_is_ignored(self):
        self.client.force_login(self.user)

        response = self.client.get(self.url, {'status': 'nonsense'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_status'], '')
        self.assertContains(response, 'My own complaint')

    def test_pagination_splits_a_long_history(self):
        for index in range(25):
            make_complaint(user=self.user, title=f'Bulk complaint {index}')

        self.client.force_login(self.user)
        response = self.client.get(self.url)

        self.assertEqual(len(response.context['page_obj'].object_list), 20)
        self.assertEqual(response.context['page_obj'].paginator.num_pages, 2)

        second = self.client.get(self.url, {'page': 2})
        self.assertEqual(second.context['page_obj'].number, 2)

    def test_empty_state_is_shown(self):
        self.client.force_login(self.other)
        Complaint.objects.filter(user=self.other).delete()

        response = self.client.get(self.url)

        self.assertContains(response, 'No complaints here yet')


class AdminDashboardImprovementTests(TestCase):

    def setUp(self):
        self.staff = make_staff()
        self.complaint = make_complaint(title='Water supply failure')
        self.url = reverse('admin_dashboard')

    def test_headline_numbers_include_high_priority_keywords(self):
        make_complaint(
            title='Request for a duplicate ration card',
            description='I applied for a duplicate ration card three weeks ago.',
        )
        self.client.force_login(self.staff)

        response = self.client.get(self.url)

        self.assertEqual(response.context['total_complaints'], 2)
        # Only the default complaint's description contains urgent language.
        self.assertEqual(response.context['high_priority_complaints'], 1)

    def test_status_filter(self):
        make_complaint(status='resolved', title='Already closed')
        self.client.force_login(self.staff)

        response = self.client.get(self.url, {'status': 'resolved'})

        self.assertEqual(response.context['filtered_count'], 1)
        self.assertContains(response, 'Already closed')
        self.assertNotContains(response, 'Water supply failure')

    def test_category_filter(self):
        make_complaint(category='women_safety', title='Safety incident')
        self.client.force_login(self.staff)

        response = self.client.get(self.url, {'category': 'women_safety'})

        self.assertEqual(response.context['filtered_count'], 1)
        self.assertContains(response, 'Safety incident')

    def test_search_by_tracking_id(self):
        self.client.force_login(self.staff)

        response = self.client.get(
            self.url,
            {'q': str(self.complaint.tracking_id)},
        )

        self.assertEqual(response.context['filtered_count'], 1)
        self.assertContains(response, 'Water supply failure')

    def test_search_by_title_fragment(self):
        self.client.force_login(self.staff)

        response = self.client.get(self.url, {'q': 'supply'})

        self.assertEqual(response.context['filtered_count'], 1)

    def test_nonsense_search_returns_nothing_rather_than_crashing(self):
        self.client.force_login(self.staff)

        response = self.client.get(self.url, {'q': 'no-such-complaint-anywhere'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['filtered_count'], 0)

    def test_partial_uuid_search_does_not_crash(self):
        self.client.force_login(self.staff)

        response = self.client.get(self.url, {'q': '5f489849'})

        self.assertEqual(response.status_code, 200)

    def test_priority_filter_uses_keyword_priority(self):
        # The shared fixture text already contains urgent language, so a
        # plainly worded complaint is added to have something to exclude.
        make_complaint(
            title='Request for a duplicate ration card',
            description='I applied for a duplicate ration card three weeks ago.',
        )
        self.client.force_login(self.staff)

        high = self.client.get(self.url, {'priority': 'High'})
        self.assertEqual(high.context['filtered_count'], 1)

        normal = self.client.get(self.url, {'priority': 'Normal'})
        self.assertEqual(normal.context['filtered_count'], 1)

        self.assertContains(normal, 'duplicate ration card')
        self.assertNotContains(normal, 'Water supply failure')

    def test_pagination(self):
        for index in range(24):
            make_complaint(title=f'Bulk complaint {index}')

        self.client.force_login(self.staff)
        response = self.client.get(self.url)

        self.assertEqual(len(response.context['all_complaints']), 20)
        self.assertTrue(response.context['is_paginated'])

        second = self.client.get(self.url, {'page': 2})
        self.assertEqual(second.context['page_obj'].number, 2)

    def test_pagination_links_do_not_repeat_the_page_parameter(self):
        for index in range(24):
            make_complaint(title=f'Bulk complaint {index}')

        self.client.force_login(self.staff)
        response = self.client.get(self.url, {'status': 'pending'})

        self.assertContains(response, '?page=2&amp;status=pending')
        self.assertNotContains(response, '?page=2&amp;page=')

    def test_category_breakdown_totals(self):
        self.client.force_login(self.staff)

        response = self.client.get(self.url)

        stats = {item['value']: item['total'] for item in response.context['category_stats']}
        self.assertEqual(stats['student_rights'], 1)
        self.assertEqual(stats['women_safety'], 0)


class ComplaintManagementTests(TestCase):

    def setUp(self):
        self.staff = make_staff()
        self.complaint = make_complaint()

    def test_status_update_accepts_an_officer_note(self):
        self.client.force_login(self.staff)

        self.client.post(
            reverse('update_complaint_status', args=[self.complaint.id]),
            {'status': 'in_review', 'admin_note': 'Forwarded to the ward office.'},
        )

        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.status, 'in_review')
        self.assertEqual(self.complaint.admin_note, 'Forwarded to the ward office.')

    def test_empty_note_keeps_the_previous_note(self):
        self.complaint.admin_note = 'Original note'
        self.complaint.save()

        self.client.force_login(self.staff)
        self.client.post(
            reverse('update_complaint_status', args=[self.complaint.id]),
            {'status': 'resolved', 'admin_note': '   '},
        )

        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.status, 'resolved')
        self.assertEqual(self.complaint.admin_note, 'Original note')

    def test_invalid_status_is_refused(self):
        self.client.force_login(self.staff)

        self.client.post(
            reverse('update_complaint_status', args=[self.complaint.id]),
            {'status': 'deleted'},
        )

        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.status, 'pending')

    def test_status_update_rejects_get(self):
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse('update_complaint_status', args=[self.complaint.id]),
        )

        self.assertEqual(response.status_code, 405)

    def test_unknown_complaint_id_reports_an_error(self):
        self.client.force_login(self.staff)

        response = self.client.post(
            reverse('update_complaint_status', args=[999999]),
            {'status': 'resolved'},
            follow=True,
        )

        self.assertContains(response, 'Complaint not found.')

    def test_blank_department_is_refused(self):
        self.client.force_login(self.staff)

        response = self.client.post(
            reverse('assign_department', args=[self.complaint.id]),
            {'assigned_department': '   '},
            follow=True,
        )

        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.assigned_department, '')
        self.assertContains(response, 'Please enter a department name.')


class CsvExportTests(TestCase):

    def setUp(self):
        self.staff = make_staff()
        self.url = reverse('export_complaints_csv')

    def test_anonymous_user_is_redirected(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)

    def test_non_staff_user_is_redirected(self):
        self.client.force_login(make_user())

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)

    def test_staff_downloads_a_csv_of_complaints(self):
        complaint = make_complaint(title='Water supply failure')
        self.client.force_login(self.staff)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv')
        self.assertIn('attachment;', response['Content-Disposition'])

        body = response.content.decode()
        self.assertIn('Tracking ID', body)
        self.assertIn(str(complaint.tracking_id), body)
        self.assertIn('Water supply failure', body)

    def test_export_respects_the_status_filter(self):
        make_complaint(title='Resolved one', status='resolved')
        make_complaint(title='Pending one')
        self.client.force_login(self.staff)

        response = self.client.get(self.url, {'status': 'resolved'})

        body = response.content.decode()
        self.assertIn('Resolved one', body)
        self.assertNotIn('Pending one', body)


class TrackingPageImprovementTests(TestCase):

    def setUp(self):
        self.complaint = make_complaint()
        self.url = reverse('track_complaint')

    def test_officer_note_is_shown_to_the_citizen(self):
        self.complaint.admin_note = 'The ward office has been asked to repair it.'
        self.complaint.save()

        response = self.client.post(
            self.url,
            {'tracking_id': str(self.complaint.tracking_id)},
        )

        self.assertContains(response, 'The ward office has been asked to repair it.')

    def test_status_timeline_is_rendered(self):
        response = self.client.post(
            self.url,
            {'tracking_id': str(self.complaint.tracking_id)},
        )

        self.assertContains(response, 'Complaint received')
        self.assertContains(response, 'Under review')

    def test_rejected_complaint_explains_itself(self):
        self.complaint.status = 'rejected'
        self.complaint.save()

        response = self.client.post(
            self.url,
            {'tracking_id': str(self.complaint.tracking_id)},
        )

        self.assertContains(response, 'Not accepted')

    def test_assigned_department_is_shown(self):
        self.complaint.assigned_department = 'Municipal Water Board'
        self.complaint.save()

        response = self.client.post(
            self.url,
            {'tracking_id': str(self.complaint.tracking_id)},
        )

        self.assertContains(response, 'Municipal Water Board')


class CitizenAuthTests(TestCase):

    def register_payload(self, **overrides):
        data = {
            'username': 'newcitizen',
            'email': 'newcitizen@example.com',
            'password1': 'Str0ng-Pass-99',
            'password2': 'Str0ng-Pass-99',
        }
        data.update(overrides)
        return data

    def test_valid_registration_creates_and_logs_in_the_user(self):
        response = self.client.post(
            reverse('citizen_register'),
            self.register_payload(),
        )

        self.assertEqual(response.status_code, 302)

        user = User.objects.get(username='newcitizen')
        self.assertEqual(user.email, 'newcitizen@example.com')
        self.assertEqual(
            int(self.client.session['_auth_user_id']),
            user.pk,
        )

    def test_missing_email_is_refused(self):
        response = self.client.post(
            reverse('citizen_register'),
            self.register_payload(email=''),
        )

        self.assertEqual(User.objects.count(), 0)
        self.assertContains(response, 'Please enter your email address.')

    def test_invalid_email_is_refused(self):
        response = self.client.post(
            reverse('citizen_register'),
            self.register_payload(email='not-an-email'),
        )

        self.assertEqual(User.objects.count(), 0)
        self.assertContains(response, 'valid email address')

    def test_duplicate_email_is_refused(self):
        make_user('existing', email='taken@example.com')

        response = self.client.post(
            reverse('citizen_register'),
            self.register_payload(email='TAKEN@example.com'),
        )

        self.assertEqual(User.objects.filter(username='newcitizen').count(), 0)
        self.assertContains(response, 'already exists')

    def test_email_survives_a_failed_registration(self):
        response = self.client.post(
            reverse('citizen_register'),
            self.register_payload(email='keepme@example.com', password2='mismatch'),
        )

        self.assertContains(response, 'keepme@example.com')

    def test_login_with_a_safe_next_redirects_there(self):
        make_user('asha')

        response = self.client.post(
            reverse('citizen_login'),
            {'username': 'asha', 'password': 'test-pass-123', 'next': '/my-complaints/'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/my-complaints/')

    def test_login_ignores_an_offsite_next_redirect(self):
        make_user('asha')

        response = self.client.post(
            reverse('citizen_login'),
            {
                'username': 'asha',
                'password': 'test-pass-123',
                'next': 'https://evil.example.com/steal',
            },
        )

        self.assertEqual(response['Location'], '/')

    def test_bad_password_is_reported(self):
        make_user('asha')

        response = self.client.post(
            reverse('citizen_login'),
            {'username': 'asha', 'password': 'wrong-password'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid username or password.')

    def test_logout_requires_post(self):
        self.client.force_login(make_user('asha'))

        response = self.client.get(reverse('citizen_logout'))

        self.assertEqual(response.status_code, 405)


class LegalAssistantTests(TestCase):

    def setUp(self):
        self.url = reverse('legal_assistant')

    def test_empty_question_asks_for_one(self):
        response = self.client.post(self.url, {'question': '   '})

        self.assertContains(response, 'Please enter your legal question.')

    def test_over_long_question_is_refused_before_calling_the_model(self):
        response = self.client.post(self.url, {'question': 'x' * 2000})

        self.assertContains(response, 'too long')

    @override_settings(GEMINI_API_KEY=None)
    def test_missing_api_key_is_reported_plainly(self):
        response = self.client.post(self.url, {'question': 'What are my rights?'})

        self.assertContains(response, 'Gemini API key missing')

    def test_answer_is_returned_when_the_model_responds(self):
        class FakeResponse:
            text = 'You can file a written complaint with the labour commissioner.'

        class FakeModels:
            def generate_content(self, model, contents):
                return FakeResponse()

        class FakeClient:
            models = FakeModels()

        with patch('core.views._gemini_client', return_value=FakeClient()):
            response = self.client.post(
                self.url,
                {'question': 'My salary has not been paid for two months.'},
            )

        self.assertContains(response, 'labour commissioner')

    def test_upstream_failure_shows_a_friendly_message(self):
        class BrokenClient:
            class models:
                @staticmethod
                def generate_content(model, contents):
                    raise RuntimeError('upstream exploded')

        with patch('core.views._gemini_client', return_value=BrokenClient()):
            response = self.client.post(
                self.url,
                {'question': 'My salary has not been paid.'},
            )

        self.assertContains(response, 'temporarily unavailable')


class EmergencyContactTests(TestCase):

    def setUp(self):
        self.user = make_user()
        self.url = reverse('emergency_contacts')

    def test_requires_login(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)

    def test_contact_is_saved_for_the_signed_in_user(self):
        self.client.force_login(self.user)

        self.client.post(self.url, {
            'contact_name': 'Meera',
            'phone_number': '+91 98765 43210',
            'relationship': 'Sister',
        })

        contact = EmergencyContact.objects.get()
        self.assertEqual(contact.user, self.user)
        self.assertEqual(contact.contact_name, 'Meera')

    def test_invalid_phone_number_is_refused(self):
        self.client.force_login(self.user)

        response = self.client.post(self.url, {
            'contact_name': 'Meera',
            'phone_number': 'abc',
        })

        self.assertEqual(EmergencyContact.objects.count(), 0)
        self.assertContains(response, 'valid phone number')

    def test_duplicate_number_is_refused(self):
        EmergencyContact.objects.create(
            user=self.user,
            contact_name='Meera',
            phone_number='9876543210',
        )
        self.client.force_login(self.user)

        response = self.client.post(self.url, {
            'contact_name': 'Meera again',
            'phone_number': '9876543210',
        })

        self.assertEqual(EmergencyContact.objects.count(), 1)
        self.assertContains(response, 'already saved')

    def test_a_citizen_cannot_delete_someone_elses_contact(self):
        other = make_user('ravi')
        contact = EmergencyContact.objects.create(
            user=other,
            contact_name='Ravi contact',
            phone_number='9876543210',
        )
        self.client.force_login(self.user)

        self.client.post(
            reverse('delete_emergency_contact', args=[contact.id]),
        )

        self.assertTrue(EmergencyContact.objects.filter(id=contact.id).exists())

    def test_a_citizen_can_delete_their_own_contact(self):
        contact = EmergencyContact.objects.create(
            user=self.user,
            contact_name='Meera',
            phone_number='9876543210',
        )
        self.client.force_login(self.user)

        self.client.post(
            reverse('delete_emergency_contact', args=[contact.id]),
        )

        self.assertFalse(EmergencyContact.objects.filter(id=contact.id).exists())


class LiveLocationTests(TestCase):

    def setUp(self):
        self.user = make_user()
        self.url = reverse('start_live_location')

    def post_json(self, url, payload):
        return self.client.post(
            url,
            data=json.dumps(payload),
            content_type='application/json',
        )

    def test_anonymous_cannot_start_a_session(self):
        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(LiveLocation.objects.count(), 0)

    def test_starting_a_session_returns_share_and_stop_urls(self):
        self.client.force_login(self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertTrue(data['success'])
        self.assertIn('/live-location/view/', data['share_url'])
        self.assertIn('/live-location/update/', data['update_url'])
        self.assertIn('/live-location/stop/', data['stop_url'])

        session = LiveLocation.objects.get()
        self.assertTrue(session.is_active)

    def test_starting_a_second_session_deactivates_the_first(self):
        self.client.force_login(self.user)

        self.client.post(self.url)
        self.client.post(self.url)

        self.assertEqual(
            LiveLocation.objects.filter(is_active=True).count(),
            1,
        )

    def test_location_can_be_updated(self):
        self.client.force_login(self.user)
        data = self.client.post(self.url).json()

        response = self.post_json(
            data['update_url'],
            {'latitude': 18.5204, 'longitude': 73.8567},
        )

        self.assertEqual(response.status_code, 200)

        session = LiveLocation.objects.get()
        self.assertAlmostEqual(float(session.latitude), 18.5204, places=4)
        self.assertAlmostEqual(float(session.longitude), 73.8567, places=4)

    def test_out_of_range_coordinates_are_rejected(self):
        self.client.force_login(self.user)
        data = self.client.post(self.url).json()

        response = self.post_json(
            data['update_url'],
            {'latitude': 999, 'longitude': 0},
        )

        self.assertEqual(response.status_code, 400)

    def test_malformed_body_is_rejected(self):
        self.client.force_login(self.user)
        data = self.client.post(self.url).json()

        response = self.client.post(
            data['update_url'],
            data='not json',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)

    def test_another_citizen_cannot_update_the_session(self):
        self.client.force_login(self.user)
        data = self.client.post(self.url).json()

        self.client.force_login(make_user('ravi'))

        response = self.post_json(
            data['update_url'],
            {'latitude': 12.0, 'longitude': 77.0},
        )

        self.assertEqual(response.status_code, 404)

    def test_stopping_a_session_deactivates_it(self):
        self.client.force_login(self.user)
        data = self.client.post(self.url).json()

        response = self.client.post(data['stop_url'])

        self.assertEqual(response.status_code, 200)
        self.assertFalse(LiveLocation.objects.get().is_active)

    def test_shared_page_shows_an_active_session(self):
        self.client.force_login(self.user)
        data = self.client.post(self.url).json()

        response = self.client.get(data['share_url'])

        self.assertContains(response, 'Sharing is active')

    def test_shared_page_reports_a_finished_session(self):
        token = uuid.uuid4()

        response = self.client.get(
            reverse('view_live_location', args=[token]),
        )

        self.assertContains(response, 'This session has ended')


class ErrorPageTests(TestCase):

    @override_settings(DEBUG=False, ALLOWED_HOSTS=['testserver'])
    def test_custom_404_template_is_used(self):
        response = self.client.get('/no-such-page-exists/')

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'That page is not here', status_code=404)


class AIPipelineTests(TestCase):
    """The AI helpers must never be able to break complaint submission."""

    def test_analysis_survives_a_broken_model_response(self):
        from .views import analyze_complaint_with_ai

        complaint = make_complaint(
            title='Request for a duplicate ration card',
            description='I applied for a duplicate ration card three weeks ago.',
        )

        class BrokenClient:
            class models:
                @staticmethod
                def generate_content(model, contents):
                    raise RuntimeError('model unavailable')

        with patch('core.views._gemini_client', return_value=BrokenClient()):
            analyze_complaint_with_ai(complaint)

        complaint.refresh_from_db()
        # Falls back to the keyword assessment rather than crashing.
        self.assertEqual(complaint.ai_priority, 'normal')
        self.assertEqual(complaint.ai_category, complaint.category)

    def test_analysis_skips_the_model_without_an_api_key(self):
        from .views import analyze_complaint_with_ai

        complaint = make_complaint(title='Urgent threat to my family')

        with override_settings(GEMINI_API_KEY=None):
            analyze_complaint_with_ai(complaint)

        complaint.refresh_from_db()
        self.assertEqual(complaint.ai_priority, 'high')

    def test_duplicate_detection_ignores_invalid_ids(self):
        from .views import check_duplicate_complaint

        complaint = make_complaint(title='Second complaint')
        make_complaint(title='First complaint')

        class FakeResponse:
            text = json.dumps({
                'is_duplicate': True,
                'duplicate_id': 999999,
                'reason': 'Same incident',
            })

        class FakeModels:
            def generate_content(self, model, contents):
                return FakeResponse()

        class FakeClient:
            models = FakeModels()

        with patch('core.views._gemini_client', return_value=FakeClient()):
            check_duplicate_complaint(complaint)

        complaint.refresh_from_db()
        self.assertFalse(complaint.is_possible_duplicate)
        self.assertIsNone(complaint.duplicate_of)

    def test_duplicate_detection_links_a_real_candidate(self):
        from .views import check_duplicate_complaint

        original = make_complaint(title='Street light broken')
        complaint = make_complaint(title='Street light still broken')

        class FakeResponse:
            text = json.dumps({
                'is_duplicate': True,
                'duplicate_id': original.id,
                'reason': 'Same street light',
            })

        class FakeModels:
            def generate_content(self, model, contents):
                return FakeResponse()

        class FakeClient:
            models = FakeModels()

        with patch('core.views._gemini_client', return_value=FakeClient()):
            check_duplicate_complaint(complaint)

        complaint.refresh_from_db()
        self.assertTrue(complaint.is_possible_duplicate)
        self.assertEqual(complaint.duplicate_of_id, original.id)
        self.assertEqual(complaint.duplicate_reason, 'Same street light')

    def test_json_is_extracted_from_a_fenced_response(self):
        from .views import _parse_ai_json

        parsed = _parse_ai_json('```json\n{"priority": "high"}\n```')

        self.assertEqual(parsed['priority'], 'high')

    def test_response_without_json_raises(self):
        from .views import _parse_ai_json

        with self.assertRaises(ValueError):
            _parse_ai_json('I cannot help with that.')


class TimezoneTests(TestCase):
    """Timestamps are shown in IST for an India-facing platform."""

    def test_local_time_is_indian_standard_time(self):
        complaint = make_complaint()

        local = timezone.localtime(complaint.created_at)

        self.assertEqual(str(local.tzinfo), 'Asia/Kolkata')
