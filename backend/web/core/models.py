from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

import uuid


class Complaint(models.Model):
    """A grievance filed by a citizen."""

    CATEGORY_CHOICES = [
        ('women_safety', 'Women Safety'),
        ('student_rights', 'Student Rights'),
        ('citizen_rights', 'Citizen Rights'),
        ('social_justice', 'Social Justice'),
        ('other', 'Other'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('in_review', 'In Review'),
        ('resolved', 'Resolved'),
        ('rejected', 'Rejected'),
    ]

    # Order the tracking timeline is drawn in.
    STATUS_FLOW = ['pending', 'in_review', 'resolved']

    PRIORITY_CHOICES = [
        ('high', 'High'),
        ('medium', 'Medium'),
        ('normal', 'Normal'),
    ]

    SENTIMENT_CHOICES = [
        ('negative', 'Negative'),
        ('neutral', 'Neutral'),
        ('positive', 'Positive'),
    ]

    EMOTION_CHOICES = [
        ('fear', 'Fear'),
        ('anger', 'Anger'),
        ('distress', 'Distress'),
        ('sadness', 'Sadness'),
        ('neutral', 'Neutral'),
    ]

    tracking_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='complaints'
    )

    name = models.CharField(max_length=100)
    email = models.EmailField()

    category = models.CharField(
        max_length=30,
        choices=CATEGORY_CHOICES
    )

    title = models.CharField(max_length=200)
    description = models.TextField()
    location = models.CharField(max_length=200)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    # Free-text note an officer leaves when moving a complaint along.
    # Shown to the citizen on the tracking page.
    admin_note = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # When the complaint was actually closed. `updated_at` moves every time
    # anyone touches the row, so it was never a safe stand-in for this.
    resolved_at = models.DateTimeField(null=True, blank=True)

    # The officer handling the complaint. Department routing answers
    # "which office"; this answers "which person is accountable".
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_complaints',
    )

    # AI Complaint Analysis Fields

    ai_category = models.CharField(
        max_length=30,
        choices=CATEGORY_CHOICES,
        blank=True
    )

    # What the analyser thinks the category should be, kept separate from
    # `category` so the citizen's own choice is never overwritten.
    ai_suggested_category = models.CharField(
        max_length=30,
        choices=CATEGORY_CHOICES,
        blank=True
    )

    # 0-100 urgency reading used to sort the officer console.
    ai_urgency_score = models.PositiveSmallIntegerField(default=0)

    # When the last analysis pass ran, so stale complaints are findable.
    ai_analyzed_at = models.DateTimeField(null=True, blank=True)

    ai_priority = models.CharField(
        max_length=10,
        choices=PRIORITY_CHOICES,
        default='normal'
    )

    ai_summary = models.TextField(blank=True)

    # AI Complaint Sentiment & Emotion Detection

    ai_sentiment = models.CharField(
        max_length=20,
        choices=SENTIMENT_CHOICES,
        default='neutral'
    )

    ai_emotion = models.CharField(
        max_length=20,
        choices=EMOTION_CHOICES,
        default='neutral'
    )

    suggested_department = models.CharField(
        max_length=150,
        blank=True
    )

    # Smart Complaint Routing Field

    assigned_department = models.CharField(
        max_length=150,
        blank=True,
        default=''
    )

    # AI Duplicate Complaint Detection

    is_possible_duplicate = models.BooleanField(
        default=False
    )

    duplicate_of = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='duplicate_complaints'
    )

    duplicate_reason = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', '-created_at']),
            models.Index(fields=['category', '-created_at']),
            models.Index(fields=['-created_at']),
            models.Index(fields=['user', '-created_at']),
        ]

    def __str__(self):
        return f"{self.title} - {self.tracking_id}"

    @property
    def status_step(self):
        """How far along the pending -> in_review -> resolved flow this is.

        Rejected complaints keep a step of 0 but are flagged separately in
        the template.
        """
        if self.status in self.STATUS_FLOW:
            return self.STATUS_FLOW.index(self.status)
        return 0

    @property
    def is_open(self):
        return self.status in {'pending', 'in_review'}

    @property
    def ai_priority_rank(self):
        """Numeric rank used for sorting: high first."""
        return {'high': 0, 'medium': 1, 'normal': 2}.get(self.ai_priority, 3)

    @property
    def age_days(self):
        """Whole days since the complaint was filed."""
        return max(0, (timezone.now() - self.created_at).days)

    @property
    def closed_at(self):
        """When this complaint stopped being open, or None if it still is.

        Older rows were closed before `resolved_at` existed, so they fall
        back to `updated_at` -- the last moment anything wrote to them.
        """
        if self.status not in {'resolved', 'rejected'}:
            return None
        return self.resolved_at or self.updated_at

    @property
    def resolution_days(self):
        """Days between filing and closing, for closed complaints."""
        closed = self.closed_at
        if closed is None:
            return None
        return max(0, (closed - self.created_at).days)

    @property
    def days_open(self):
        """Whole days this complaint has been open (0 once closed)."""
        closed = self.closed_at
        reference = closed or timezone.now()
        return max(0, (reference - self.created_at).days)

    @property
    def sla_days(self):
        """Service-level target for this priority, in days.

        Imported lazily so the model layer does not depend on the analytics
        module at import time.
        """
        from .analytics import sla_days_for

        return sla_days_for(self.ai_priority)

    @property
    def overdue_days(self):
        """How far past its SLA an open complaint is (0 when on time)."""
        from .analytics import overdue_days_for

        return overdue_days_for(self)

    @property
    def is_overdue(self):
        """True when this complaint is still open and past its SLA."""
        return self.overdue_days > 0

    @property
    def escalation(self):
        """Suggested escalation for this complaint, or None when on time.

        Advisory only: nothing is escalated automatically, an officer still
        decides. See analytics.escalation_for for the thresholds.
        """
        from .analytics import escalation_for

        return escalation_for(self)

    @property
    def category_was_corrected(self):
        """True when the analyser disagrees with the citizen's category."""
        return bool(
            self.ai_suggested_category
            and self.ai_suggested_category != self.category
        )

    @property
    def has_ai_summary(self):
        return bool((self.ai_summary or '').strip())

    @property
    def needs_analysis(self):
        """Complaints filed before the analyser existed, or saved without it."""
        return self.ai_analyzed_at is None

    def log_event(self, kind, message='', actor=None, status='', read=False):
        """Append to this complaint's visible history.

        Events double as the citizen's notification feed: anything written
        with `read=False` shows up as unread until they open the dashboard.
        """
        return self.events.create(
            kind=kind,
            message=message,
            actor=actor,
            status=status or self.status,
            is_read=read,
        )


class ComplaintEvent(models.Model):
    """One step in a complaint's history.

    The tracking page used to draw the timeline from the current status
    alone, which could not show *when* each step happened or what was said.
    These rows are the real record, and they double as the citizen's
    notification feed.
    """

    KIND_CHOICES = [
        ('created', 'Complaint received'),
        ('analysis', 'AI assessment'),
        ('status', 'Status changed'),
        ('department', 'Department assigned'),
        ('officer', 'Officer assigned'),
        ('feedback', 'Citizen feedback'),
        ('note', 'Officer note'),
        ('duplicate', 'Possible duplicate'),
    ]

    complaint = models.ForeignKey(
        Complaint,
        on_delete=models.CASCADE,
        related_name='events'
    )

    kind = models.CharField(
        max_length=20,
        choices=KIND_CHOICES,
        default='status'
    )

    # Status at the moment of the event, so history stays readable even
    # after the complaint moves on.
    status = models.CharField(max_length=20, blank=True)

    message = models.TextField(blank=True)

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='complaint_events'
    )

    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['complaint', 'created_at']),
            models.Index(fields=['is_read']),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} — {self.complaint_id}'


class ComplaintFeedback(models.Model):
    """One citizen rating per closed complaint.

    Kept in its own table rather than on Complaint so the reviews survive
    as a time series: the analytics page reads these to find what citizens
    most often complain about after their case closes.
    """

    RATING_CHOICES = [
        (1, 'Very dissatisfied'),
        (2, 'Dissatisfied'),
        (3, 'Neutral'),
        (4, 'Satisfied'),
        (5, 'Very satisfied'),
    ]

    # Cheap to derive a "problem theme" from the free-text comment, and
    # lets the analytics page group reviews without re-reading every row.
    THEME_MAX_LENGTH = 80

    complaint = models.OneToOneField(
        Complaint,
        on_delete=models.CASCADE,
        related_name='feedback'
    )

    rating = models.PositiveSmallIntegerField(
        choices=RATING_CHOICES,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )

    comment = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['rating', '-created_at']),
        ]

    def __str__(self):
        return f'{self.rating}/5 — {self.complaint_id}'

    @property
    def is_positive(self):
        return self.rating >= 4

    @property
    def is_negative(self):
        return self.rating <= 2


class EmergencyContact(models.Model):
    """A trusted person a citizen can reach in an emergency."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='emergency_contacts'
    )

    contact_name = models.CharField(max_length=100)

    phone_number = models.CharField(max_length=15)

    relationship = models.CharField(
        max_length=50,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.contact_name} - {self.phone_number}"


class LiveLocation(models.Model):
    """A short-lived live location sharing session."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='live_locations'
    )

    share_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False
    )

    latitude = models.DecimalField(
        max_digits=10,
        decimal_places=7
    )

    longitude = models.DecimalField(
        max_digits=10,
        decimal_places=7
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'is_active']),
        ]

    def __str__(self):
        return f"Live Location - {self.user}"
