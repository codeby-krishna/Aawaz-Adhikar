"""Monitoring analytics for Aawaz Adhikar complaints.

Everything here is deterministic and derived from real stored rows: no
sampling, no estimates, and no placeholder numbers. The officer console and
the analytics page read from this module so the same figure can never mean
two different things in two places.

Written as plain functions over objects that expose the Complaint fields, so
each rule can be unit-tested without a database, and so the SLA table can be
changed in exactly one place.
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

# ---------------------------------------------------------------------------
# Service levels and overdue detection
# ---------------------------------------------------------------------------

# How long a complaint may stay open at each priority before it counts as
# overdue. These are platform policy, deliberately tighter than the general
# 30-day grievance norms for the things citizens flag as urgent.
SLA_DAYS = {
    'high': 3,
    'medium': 7,
    'normal': 14,
}

DEFAULT_SLA_DAYS = SLA_DAYS['normal']

# The statuses that mean "this still needs someone to act".
OPEN_STATUSES = ('pending', 'in_review')

CLOSED_STATUSES = ('resolved', 'rejected')


def sla_days_for(priority):
    """Target days-to-close for an AI priority band."""
    return SLA_DAYS.get(priority, DEFAULT_SLA_DAYS)


def _reference(now=None):
    return now or timezone.now()


def days_open_for(complaint, now=None):
    """Whole days between filing and now (or closing, once closed)."""
    closed = getattr(complaint, 'closed_at', None)
    reference = closed or _reference(now)
    return max(0, (reference - complaint.created_at).days)


def overdue_days_for(complaint, now=None):
    """Days past the SLA, or 0 when on time or already closed."""
    if complaint.status not in OPEN_STATUSES:
        return 0

    return max(0, days_open_for(complaint, now) - sla_days_for(complaint.ai_priority))


def is_overdue(complaint, now=None):
    return overdue_days_for(complaint, now) > 0


def overdue_complaints(complaints, now=None):
    """Only the overdue ones, worst first -- the officer's escalation queue."""
    rows = [
        complaint for complaint in complaints
        if overdue_days_for(complaint, now) > 0
    ]

    rows.sort(
        key=lambda item: (
            -overdue_days_for(item, now),
            item.ai_priority_rank,
            item.created_at,
        )
    )

    return rows


# ---------------------------------------------------------------------------
# Escalation suggestions
# ---------------------------------------------------------------------------

ESCALATION_ACTIONS = {
    1: 'Send a reminder to the assigned officer and ask for a status note.',
    2: 'Escalate to the department head; the deadline has been missed twice over.',
    3: 'Escalate to the district grievance officer and record a written explanation.',
}

ESCALATION_LABELS = {
    1: 'Reminder',
    2: 'Department head',
    3: 'District grievance officer',
}


def escalation_for(complaint, now=None):
    """Suggested next escalation step, or None when the complaint is on time.

    The level is driven by how many times over its own SLA the complaint has
    run, and is then nudged up one step for high-priority complaints, because
    a missed safety deadline should not wait for the second one. An officer
    still decides whether to act on the suggestion.
    """
    overdue = overdue_days_for(complaint, now)

    if overdue <= 0:
        return None

    sla = sla_days_for(complaint.ai_priority)
    ratio = overdue / sla if sla else 1.0

    if ratio >= 3:
        level = 3
    elif ratio >= 2:
        level = 2
    else:
        level = 1

    if complaint.ai_priority == 'high':
        level = min(3, level + 1)

    reason = (
        f'{overdue} day{"" if overdue == 1 else "s"} past the '
        f'{sla}-day {complaint.get_ai_priority_display().lower()} priority '
        f'deadline'
    )

    if not complaint.assigned_department:
        reason += ' and no department has been assigned yet'

    return {
        'level': level,
        'label': ESCALATION_LABELS[level],
        'action': ESCALATION_ACTIONS[level],
        'reason': reason,
        'overdue_days': overdue,
        'sla_days': sla,
        'ratio': round(ratio, 2),
    }


def escalation_queue(complaints, now=None, limit=None):
    """Suggested escalations, most overdue first."""
    queue = []

    for complaint in complaints:
        suggestion = escalation_for(complaint, now)
        if suggestion is None:
            continue
        queue.append({'complaint': complaint, 'escalation': suggestion})

    queue.sort(
        key=lambda item: (
            -item['escalation']['level'],
            -item['escalation']['overdue_days'],
            item['complaint'].ai_priority_rank,
        )
    )

    return queue[:limit] if limit else queue


def escalation_counts(complaints, now=None):
    """How many complaints sit at each escalation level."""
    counts = {1: 0, 2: 0, 3: 0}

    for complaint in complaints:
        suggestion = escalation_for(complaint, now)
        if suggestion is not None:
            counts[suggestion['level']] += 1

    return counts


# ---------------------------------------------------------------------------
# Department performance
# ---------------------------------------------------------------------------

UNASSIGNED_LABEL = 'Unassigned'


def _empty_bucket(name):
    return {
        'name': name,
        'total': 0,
        'open': 0,
        'resolved': 0,
        'rejected': 0,
        'overdue': 0,
        'high_priority': 0,
        'resolution_days': [],
    }


def _finish_bucket(bucket):
    """Turn the running totals into the figures the tables display."""
    total = bucket['total']
    resolved = bucket['resolved']
    durations = bucket.pop('resolution_days')

    bucket['resolution_rate'] = round(resolved / total * 100) if total else 0
    bucket['backlog_share'] = (
        round(bucket['open'] / total * 100) if total else 0
    )
    bucket['avg_resolution_days'] = (
        round(sum(durations) / len(durations), 1) if durations else None
    )
    bucket['is_unassigned'] = bucket['name'] == UNASSIGNED_LABEL

    return bucket


def department_performance(complaints, now=None):
    """Per-department volume, backlog, resolution rate and turnaround.

    `complaints` is any iterable of Complaint rows; callers pass whatever
    queryset the current period and filters produced.
    """
    buckets = {}

    for complaint in complaints:
        name = (complaint.assigned_department or '').strip() or UNASSIGNED_LABEL

        bucket = buckets.setdefault(name, _empty_bucket(name))

        bucket['total'] += 1

        if complaint.status in OPEN_STATUSES:
            bucket['open'] += 1
            if overdue_days_for(complaint, now) > 0:
                bucket['overdue'] += 1
        elif complaint.status == 'resolved':
            bucket['resolved'] += 1
        elif complaint.status == 'rejected':
            bucket['rejected'] += 1

        if complaint.ai_priority == 'high':
            bucket['high_priority'] += 1

        duration = complaint.resolution_days
        if complaint.status == 'resolved' and duration is not None:
            bucket['resolution_days'].append(duration)

    rows = [_finish_bucket(bucket) for bucket in buckets.values()]

    # Busiest departments first; the unassigned pile always sits last so it
    # reads as a backlog to clear rather than an office.
    rows.sort(
        key=lambda row: (
            row['is_unassigned'],
            -row['total'],
            row['name'],
        )
    )

    return rows


# ---------------------------------------------------------------------------
# Officer performance
# ---------------------------------------------------------------------------

def _officer_label(user):
    if user is None:
        return UNASSIGNED_LABEL
    full_name = (user.get_full_name() or '').strip()
    return full_name or user.username


def officer_performance(complaints, now=None):
    """Per-officer workload: assigned, resolved, overdue and turnaround."""
    buckets = {}

    for complaint in complaints:
        officer = complaint.assigned_to
        key = officer.id if officer is not None else None
        name = _officer_label(officer)

        bucket = buckets.get(key)

        if bucket is None:
            bucket = _empty_bucket(name)
            bucket['username'] = officer.username if officer is not None else ''
            bucket['user_id'] = key
            buckets[key] = bucket

        bucket['total'] += 1

        if complaint.status in OPEN_STATUSES:
            bucket['open'] += 1
            if overdue_days_for(complaint, now) > 0:
                bucket['overdue'] += 1
        elif complaint.status == 'resolved':
            bucket['resolved'] += 1
        elif complaint.status == 'rejected':
            bucket['rejected'] += 1

        if complaint.ai_priority == 'high':
            bucket['high_priority'] += 1

        duration = complaint.resolution_days
        if complaint.status == 'resolved' and duration is not None:
            bucket['resolution_days'].append(duration)

    rows = [_finish_bucket(bucket) for bucket in buckets.values()]

    rows.sort(
        key=lambda row: (
            row['is_unassigned'],
            -row['resolved'],
            -row['total'],
        )
    )

    return rows


# ---------------------------------------------------------------------------
# Geographic hotspots
# ---------------------------------------------------------------------------

# Heat bands are relative to the busiest area, so the map stays meaningful
# whether the city has filed 5 complaints or 500.
HEAT_BANDS = [
    (75, 'critical', 'Very high'),
    (50, 'high', 'High'),
    (25, 'moderate', 'Moderate'),
    (0, 'low', 'Low'),
]


def normalize_location(raw):
    """Collapse a free-text location so near-duplicates group together.

    Citizens type "Karol Bagh", "karol bagh " and "Karol Bagh, Delhi". Case,
    spacing and trailing punctuation are tidied; the text is not otherwise
    rewritten, because inventing a canonical place name from a landmark
    would be a guess.
    """
    text = ' '.join((raw or '').split()).strip(' .,;-')
    return text.title() if text.islower() or text.isupper() else text


def _heat_band(heat):
    for threshold, value, label in HEAT_BANDS:
        if heat >= threshold:
            return value, label
    return 'low', 'Low'


def geo_hotspots(complaints, limit=12, category_labels=None):
    """Complaint density by area, with the issues driving each hotspot.

    Returns the busiest `limit` areas with a 0-100 heat value relative to the
    busiest one, plus the most common category in each.
    """
    buckets = {}

    for complaint in complaints:
        area = normalize_location(complaint.location) or 'Unspecified'

        bucket = buckets.get(area)

        if bucket is None:
            bucket = {
                'area': area,
                'total': 0,
                'open': 0,
                'overdue': 0,
                'high_priority': 0,
                'categories': {},
            }
            buckets[area] = bucket

        bucket['total'] += 1

        if complaint.status in OPEN_STATUSES:
            bucket['open'] += 1

        if overdue_days_for(complaint) > 0:
            bucket['overdue'] += 1

        if complaint.ai_priority == 'high':
            bucket['high_priority'] += 1

        bucket['categories'][complaint.category] = (
            bucket['categories'].get(complaint.category, 0) + 1
        )

    rows = sorted(
        buckets.values(),
        key=lambda item: (-item['total'], item['area']),
    )[:limit]

    peak = max((row['total'] for row in rows), default=0) or 1

    hotspots = []

    for row in rows:
        heat = round(row['total'] / peak * 100)
        band, band_label = _heat_band(heat)

        top_category = max(
            row['categories'],
            key=lambda key: row['categories'][key],
        )

        hotspots.append({
            'area': row['area'],
            'total': row['total'],
            'open': row['open'],
            'overdue': row['overdue'],
            'high_priority': row['high_priority'],
            'heat': heat,
            'band': band,
            'band_label': band_label,
            'top_category': top_category,
            'top_category_label': (
                (category_labels or {}).get(top_category, top_category)
            ),
        })

    return hotspots


# ---------------------------------------------------------------------------
# Citizen feedback analysis
# ---------------------------------------------------------------------------

# Themes are counted by keyword evidence in the citizen's own words, so the
# page reports what people actually wrote rather than a guessed sentiment.
PROBLEM_THEMES = [
    (
        'Delay in response',
        ('delay', 'delayed', 'late', 'slow', 'no response', 'not responding',
         'still waiting', 'months', 'deeri', 'देरी', 'जवाब नहीं', 'इंतजार'),
    ),
    (
        'Poor staff behaviour',
        ('rude', 'behaviour', 'behavior', 'misbehav', 'misconduct',
         'arrogant', 'disrespect', 'व्यवहार', 'बदतमीज़ी', 'दुर्व्यवहार'),
    ),
    (
        'Bribe demanded',
        ('bribe', 'bribery', 'corruption', 'demanded money', 'रिश्वत',
         'भ्रष्टाचार', 'पैसे मांगे'),
    ),
    (
        'Work left incomplete',
        ('incomplete', 'half done', 'not fixed', 'temporary fix', 'broken',
         'poor quality', 'अधूरा', 'खराब', 'मरम्मत नहीं'),
    ),
    (
        'No follow-up or update',
        ('no update', 'no follow', 'not informed', 'never called',
         'no information', 'जानकारी नहीं', 'सूचना नहीं'),
    ),
    (
        'Problem resolved well',
        ('resolved', 'thank', 'thanks', 'helpful', 'satisfied', 'quick',
         'धन्यवाद', 'संतुष्ट', 'मदद मिली'),
    ),
]


def _match_theme(text, terms):
    text = (text or '').lower()
    return any(term in text for term in terms)


def feedback_summary(feedbacks, category_labels=None):
    """Aggregate citizen reviews into satisfaction figures and themes.

    `feedbacks` is an iterable of ComplaintFeedback rows. Complaint titles are
    folded into the theme count as well, because a citizen who rates a case
    badly often writes nothing -- but the complaint itself still says what
    went wrong.
    """
    feedbacks = list(feedbacks)

    total = len(feedbacks)
    distribution_map = {value: 0 for value in (1, 2, 3, 4, 5)}

    rating_sum = 0
    theme_counts = {label: 0 for label, terms in PROBLEM_THEMES}

    for feedback in feedbacks:
        rating = feedback.rating or 0
        rating_sum += rating
        distribution_map[rating] = distribution_map.get(rating, 0) + 1

        haystack = f'{feedback.comment} {feedback.complaint.title}'

        for label, terms in PROBLEM_THEMES:
            if _match_theme(haystack, terms):
                theme_counts[label] += 1

    distribution = [
        {
            'rating': value,
            'label': label,
            'count': distribution_map.get(value, 0),
            'percent': (
                round(distribution_map.get(value, 0) / total * 100)
                if total else 0
            ),
        }
        for value, label in (
            (5, 'Very satisfied'),
            (4, 'Satisfied'),
            (3, 'Neutral'),
            (2, 'Dissatisfied'),
            (1, 'Very dissatisfied'),
        )
    ]

    themes = [
        {
            'label': label,
            'count': count,
            'percent': round(count / total * 100) if total else 0,
        }
        for label, count in theme_counts.items()
        if count
    ]
    themes.sort(key=lambda item: (-item['count'], item['label']))

    positive = sum(1 for item in feedbacks if item.is_positive)
    negative = sum(1 for item in feedbacks if item.is_negative)

    return {
        'total': total,
        'average': round(rating_sum / total, 1) if total else None,
        'positive': positive,
        'negative': negative,
        'positive_share': round(positive / total * 100) if total else 0,
        'negative_share': round(negative / total * 100) if total else 0,
        'distribution': distribution,
        'themes': themes,
        'recent': sorted(
            feedbacks,
            key=lambda item: item.created_at,
            reverse=True,
        )[:6],
    }


# ---------------------------------------------------------------------------
# Reporting periods
# ---------------------------------------------------------------------------

PERIOD_CHOICES = [
    ('weekly', 'Last 7 days'),
    ('monthly', 'This month'),
    ('all', 'All time'),
]

MONTH_NAMES = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
]


def period_window(period, today=None):
    """Date bounds and a human label for a reporting period.

    Returns a dict with `start`, `end` (both dates, either may be None for
    all-time) and `label` for headings and report filenames.
    """
    today = today or timezone.localdate()

    if period == 'weekly':
        start = today - timedelta(days=6)
        return {
            'key': 'weekly',
            'start': start,
            'end': today,
            'label': (
                f'Week of {start.day} {MONTH_NAMES[start.month - 1][:3]} '
                f'to {today.day} {MONTH_NAMES[today.month - 1][:3]} {today.year}'
            ),
        }

    if period == 'monthly':
        start = today.replace(day=1)
        return {
            'key': 'monthly',
            'start': start,
            'end': today,
            'label': f'{MONTH_NAMES[today.month - 1]} {today.year}',
        }

    return {
        'key': 'all',
        'start': None,
        'end': None,
        'label': 'All time',
    }


def filter_by_period(queryset, window):
    """Apply a `period_window` to a Complaint queryset."""
    if window.get('start'):
        queryset = queryset.filter(created_at__date__gte=window['start'])
    if window.get('end'):
        queryset = queryset.filter(created_at__date__lte=window['end'])
    return queryset


# ---------------------------------------------------------------------------
# One-shot summary
# ---------------------------------------------------------------------------

def monitoring_summary(complaints, now=None):
    """Headline monitoring figures shared by the console and the live feed."""
    complaints = list(complaints)
    now = _reference(now)

    open_rows = [c for c in complaints if c.status in OPEN_STATUSES]
    resolved_rows = [c for c in complaints if c.status == 'resolved']
    overdue_rows = overdue_complaints(complaints, now)

    durations = [
        c.resolution_days for c in resolved_rows if c.resolution_days is not None
    ]

    total = len(complaints)

    return {
        'total': total,
        'open': len(open_rows),
        'resolved': len(resolved_rows),
        'overdue': len(overdue_rows),
        'high_priority': sum(1 for c in complaints if c.ai_priority == 'high'),
        'unassigned_open': sum(
            1 for c in open_rows if not (c.assigned_department or '').strip()
        ),
        'unassigned_officer': sum(1 for c in open_rows if c.assigned_to_id is None),
        'resolution_rate': (
            round(len(resolved_rows) / total * 100) if total else 0
        ),
        'average_resolution_days': (
            round(sum(durations) / len(durations), 1) if durations else None
        ),
        'escalations': escalation_counts(complaints, now),
    }
