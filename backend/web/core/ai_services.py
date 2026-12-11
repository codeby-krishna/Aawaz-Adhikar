"""Deterministic, offline analysis for Aawaz Adhikar complaints.

Gemini gives the richest reading of a complaint, but it is a network call:
it can be slow, rate limited, or simply not configured. Everything in this
module runs locally, so a complaint is always categorised, scored,
summarised and routed to a department -- even when the model is unreachable.

Pure functions only: no Django imports, no network, no model instances. That
keeps the engine cheap to unit-test and safe to call from any layer.
"""

from __future__ import annotations

import math
import re
from difflib import SequenceMatcher

# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

DEVANAGARI = re.compile(r'[\u0900-\u097F]')
# Devanagari danda and double danda end sentences just like a full stop.
SENTENCE_SPLIT = re.compile(r'(?<=[.!?\u0964\u0965])\s+|\n+')


def normalize(text: str) -> str:
    """Lowercase and collapse whitespace, keeping Indic scripts intact."""
    return re.sub(r'\s+', ' ', (text or '').lower()).strip()


def detect_language(text: str) -> str:
    """'hi' when the text is meaningfully Devanagari, else 'en'."""
    text = text or ''
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return 'en'

    devanagari = len(DEVANAGARI.findall(text))
    return 'hi' if devanagari / len(letters) >= 0.25 else 'en'


def _is_devanagari(term: str) -> bool:
    return bool(DEVANAGARI.search(term))


def _count_hits(term: str, text: str) -> int:
    """Occurrences of `term` in already-normalised `text`.

    Latin terms are matched on word boundaries so "fee" never matches
    "feel"; Devanagari terms are matched as plain substrings because
    word-boundary assertions are unreliable for Indic scripts.
    """
    if not term:
        return 0

    if _is_devanagari(term):
        return text.count(term)

    pattern = r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])'
    return len(re.findall(pattern, text))


# ---------------------------------------------------------------------------
# Category detection
# ---------------------------------------------------------------------------

CATEGORY_KEYWORDS = {
    'women_safety': {
        'harassment': 3, 'harassed': 3, 'harassing': 3, 'stalking': 4,
        'stalker': 4, 'molestation': 5, 'molested': 5, 'eve teasing': 4,
        'dowry': 4, 'domestic violence': 5, 'acid attack': 6, 'rape': 6,
        'sexual': 4, 'obscene': 4, 'women': 2, 'woman': 2, 'girl': 2,
        'female': 2, 'workplace harassment': 4, 'safety': 1, 'unsafe': 2,
        'threat': 2, 'threatened': 2,
        'महिला': 2, 'लड़की': 2, 'छेड़छाड़': 5, 'दहेज': 5, 'यौन': 4,
        'उत्पीड़न': 3, 'सुरक्षा': 1, 'धमकी': 2, 'असुरक्षित': 2,
    },
    'student_rights': {
        'school': 3, 'college': 3, 'university': 3, 'student': 3,
        'students': 3, 'ragging': 6, 'exam': 3, 'examination': 3,
        'result': 2, 'fee': 3, 'fees': 3, 'scholarship': 4, 'admission': 3,
        'teacher': 2, 'principal': 3, 'semester': 3, 'attendance': 2,
        'marksheet': 3, 'degree': 2, 'hostel': 2, 'tuition': 3,
        'स्कूल': 3, 'कॉलेज': 3, 'छात्र': 3, 'परीक्षा': 3, 'रैगिंग': 6,
        'छात्रवृत्ति': 4, 'फीस': 3, 'प्रवेश': 3, 'शिक्षक': 2,
    },
    'citizen_rights': {
        'ration': 4, 'ration card': 5, 'aadhaar': 4, 'certificate': 3,
        'pension': 4, 'electricity': 3, 'water supply': 4, 'water': 2,
        'street light': 4, 'streetlight': 4, 'garbage': 3, 'drain': 3,
        'drainage': 3, 'sewer': 3, 'road': 3, 'pothole': 3, 'municipal': 4,
        'municipality': 4, 'panchayat': 3, 'hospital': 3, 'dispensary': 3,
        'bribe': 4, 'bribery': 4, 'corruption': 4, 'police': 3, 'fir': 4,
        'passport': 3, 'licence': 3, 'license': 3, 'subsidy': 3,
        'public distribution': 4, 'civic': 3, 'toilet': 2, 'encroachment': 3,
        'राशन': 4, 'आधार': 4, 'प्रमाण पत्र': 3, 'पेंशन': 4, 'बिजली': 3,
        'पानी': 3, 'सड़क': 3, 'नगरपालिका': 4, 'अस्पताल': 3, 'रिश्वत': 4,
        'भ्रष्टाचार': 4, 'पुलिस': 3, 'एफआईआर': 4, 'कूड़ा': 3, 'नाली': 3,
    },
    'social_justice': {
        'caste': 5, 'castiest': 5, 'dalit': 5, 'discrimination': 4,
        'discriminated': 4, 'unequal': 3, 'sc/st': 5, 'obc': 4,
        'minority': 4, 'religion': 3, 'untouchability': 6,
        'reservation': 3, 'child labour': 5, 'labour': 3, 'labor': 3,
        'wage': 3, 'wages': 3, 'salary': 3, 'employer': 3, 'bonded': 5,
        'trafficking': 6, 'trafficked': 6, 'manual scavenging': 6,
        'जाति': 5, 'भेदभाव': 4, 'दलित': 5, 'अल्पसंख्यक': 4, 'वेतन': 3,
        'मजदूर': 3, 'बाल मजदूरी': 5, 'छुआछूत': 6,
    },
}


def score_categories(text: str) -> dict:
    """Keyword score for every category. `text` should already be normalised."""
    scores = {category: 0 for category in CATEGORY_KEYWORDS}

    for category, keywords in CATEGORY_KEYWORDS.items():
        for term, weight in keywords.items():
            hits = _count_hits(term, text)
            if hits:
                # Repeats add a little weight, but a single long complaint
                # must not drown out a precise signal.
                scores[category] += weight * min(hits, 3)

    return scores


def detect_category(title: str, description: str, fallback: str = 'other') -> tuple:
    """Return ``(category, confidence)`` from local keyword evidence.

    Confidence is the winner's share of the total score, so a text that
    scores 9 / 9 / 3 reports 0.43 rather than a misleading 1.0. Returns
    `fallback` with confidence 0 when there is no evidence at all.
    """
    text = normalize(f'{title} {description}')
    scores = score_categories(text)

    best_category = max(scores, key=lambda key: scores[key])
    best_score = scores[best_category]
    total = sum(scores.values())

    if best_score < 2 or not total:
        return fallback, 0.0

    return best_category, round(best_score / total, 2)


# ---------------------------------------------------------------------------
# Urgency scoring
# ---------------------------------------------------------------------------

# Tier 1: immediate danger to life or physical safety.
URGENT_TERMS = {
    'rape': 40, 'raped': 40, 'assault': 34, 'assaulted': 34, 'molest': 34,
    'molestation': 34, 'molested': 34, 'acid attack': 40, 'kidnap': 36,
    'kidnapped': 36, 'abducted': 36, 'suicide': 38, 'attempt to suicide': 38,
    'emergency': 30, 'life threatening': 36, 'bleeding': 28, 'unconscious': 28,
    'trafficking': 34, 'trafficked': 34, 'threat to kill': 38,
    'death threat': 38, 'domestic violence': 34, 'beaten': 30, 'beating': 30,
    'urgent': 26, 'immediately': 14, 'danger': 24, 'dangerous': 24,
    'unsafe': 20, 'violence': 28, 'violent': 28, 'threat': 20,
    'threatened': 22, 'threatening': 22, 'harassment': 20, 'harassing': 20,
    'stalking': 24, 'ragging': 24,
    'खतरा': 24, 'धमकी': 22, 'तत्काल': 26, 'आपातकाल': 30, 'हिंसा': 28,
    'बलात्कार': 40, 'अपहरण': 36, 'आत्महत्या': 38, 'छेड़छाड़': 24,
    'मारपीट': 30, 'गंभीर': 18, 'जान का खतरा': 38,
}

# Tier 2: serious maladministration or ongoing harm.
SERIOUS_TERMS = {
    'bribe': 22, 'bribery': 22, 'corruption': 20, 'extortion': 24,
    'collusion': 18, 'misappropriation': 18, 'no response': 14,
    'not responding': 14, 'ignored': 14, 'ignoring': 14, 'negligence': 16,
    'refused': 12, 'refusing': 12, 'denied': 10, 'repeated complaint': 16,
    'third time': 12, 'months': 8, 'hospital': 8, 'injured': 22,
    'accident': 24, 'unsafe drinking water': 22, 'no water': 14,
    'discrimination': 16, 'child labour': 24, 'unpaid': 14,
    'रिश्वत': 22, 'भ्रष्टाचार': 20, 'उपेक्षा': 14, 'लापरवाही': 16,
    'देरी': 10, 'मना कर': 12, 'घायल': 22, 'दुर्घटना': 24,
}

# Tier 3: friction worth triaging but not an emergency.
MODERATE_TERMS = {
    'delay': 8, 'delayed': 8, 'pending': 6, 'not resolved': 10,
    'problem': 4, 'complaint': 4, 'request': 2, 'issue': 4, 'broken': 6,
    'damaged': 6, 'irregular': 8, 'misbehaviour': 12, 'misbehavior': 12,
    'misconduct': 12, 'overcharging': 10, 'harass': 12,
    'शिकायत': 4, 'समस्या': 4, 'टूटा': 6, 'खराब': 6, 'लंबित': 6,
}


def urgency_score(title: str, description: str) -> int:
    """0-100 urgency reading, weighted by how severe the language is.

    Repetition counts, but with a square root so a single word repeated
    ten times cannot manufacture an emergency on its own.
    """
    text = normalize(f'{title} {description}')
    if not text:
        return 0

    score = 0.0

    for lexicon, ceiling in (
        (URGENT_TERMS, 3),
        (SERIOUS_TERMS, 2),
        (MODERATE_TERMS, 2),
    ):
        for term, weight in lexicon.items():
            hits = _count_hits(term, text)
            if hits:
                score += weight * math.sqrt(min(hits, ceiling))

    # A very long complaint accumulates more chances to match, so scale the
    # raw total back for length and cap at 100.
    length_factor = 1.0 if len(text) <= 700 else max(0.6, 700 / len(text))
    return int(min(100, round(score * length_factor)))


def priority_from_urgency(score: int) -> str:
    """Map the numeric score onto the model's priority vocabulary."""
    if score >= 55:
        return 'high'
    if score >= 25:
        return 'medium'
    return 'normal'


# ---------------------------------------------------------------------------
# Sentiment and emotion
# ---------------------------------------------------------------------------

NEGATIVE_TERMS = {
    'angry': 2, 'frustrated': 2, 'upset': 2, 'disappointed': 2, 'sad': 2,
    'helpless': 3, 'afraid': 3, 'scared': 3, 'worried': 2, 'tired': 1,
    'suffering': 3, 'suffer': 2, 'denied': 1, 'refused': 1, 'ignored': 1,
    'परेशान': 3, 'गुस्सा': 3, 'दुखी': 2, 'डर': 3, 'नाराज़': 2,
    'पीड़ित': 3, 'थक': 1,
}

POSITIVE_TERMS = {
    'thank': 2, 'thanks': 2, 'grateful': 3, 'happy': 2, 'resolved': 1,
    'helpful': 2, 'appreciate': 2, 'धन्यवाद': 3, 'आभार': 3, 'खुश': 2,
}

EMOTION_TERMS = {
    'fear': {
        'afraid': 3, 'scared': 3, 'fear': 3, 'terrified': 4, 'unsafe': 3,
        'threat': 2, 'threatened': 2, 'danger': 2, 'खतरा': 3, 'डर': 3,
        'धमकी': 2, 'असुरक्षित': 3,
    },
    'anger': {
        'angry': 3, 'furious': 4, 'outrage': 3, 'harassment': 3, 'bribe': 3,
        'corruption': 2, 'गुस्सा': 3, 'नाराज़': 3, 'रिश्वत': 3,
        'भ्रष्टाचार': 2,
    },
    'distress': {
        'help': 2, 'please': 1, 'immediately': 2, 'emergency': 3,
        'suffering': 3, 'crying': 3, 'helpless': 3, 'मदद': 2, 'कृपया': 1,
        'तत्काल': 2, 'परेशान': 3, 'रोना': 3,
    },
    'sadness': {
        'sad': 3, 'depressed': 3, 'hopeless': 3, 'disappointed': 2,
        'दुखी': 3, 'निराश': 3, 'उदास': 3,
    },
}


def detect_sentiment(title: str, description: str) -> str:
    text = normalize(f'{title} {description}')

    negative = sum(
        weight * min(_count_hits(term, text), 2)
        for term, weight in NEGATIVE_TERMS.items()
    )
    positive = sum(
        weight * min(_count_hits(term, text), 2)
        for term, weight in POSITIVE_TERMS.items()
    )

    if negative > positive and negative >= 2:
        return 'negative'
    if positive > negative and positive >= 2:
        return 'positive'
    return 'neutral'


def detect_emotion(title: str, description: str) -> str:
    """The dominant emotion, or 'neutral' when nothing is well evidenced."""
    text = normalize(f'{title} {description}')

    scores = {
        emotion: sum(
            weight * min(_count_hits(term, text), 2)
            for term, weight in terms.items()
        )
        for emotion, terms in EMOTION_TERMS.items()
    }

    emotion = max(scores, key=lambda key: scores[key])

    return emotion if scores[emotion] >= 3 else 'neutral'


# ---------------------------------------------------------------------------
# Summarisation
# ---------------------------------------------------------------------------

def _sentences(text: str) -> list:
    parts = [part.strip() for part in SENTENCE_SPLIT.split(text or '')]
    return [part for part in parts if len(part.split()) >= 3]


def summarize(title: str, description: str, max_chars: int = 300) -> str:
    """Short extractive summary built from the complaint's own sentences.

    Sentences are scored on position, length and how much urgency language
    they carry, then the best two or three are kept in their original order
    so the summary still reads like the citizen wrote it.
    """
    description = (description or '').strip()

    if not description:
        return (title or '').strip()[:max_chars]

    if len(description) <= max_chars:
        return description

    sentences = _sentences(description)

    if len(sentences) <= 1:
        return _truncate(description, max_chars)

    scored = []

    for index, sentence in enumerate(sentences):
        lowered = normalize(sentence)
        signal = sum(
            1
            for term in list(URGENT_TERMS) + list(SERIOUS_TERMS)
            if _count_hits(term, lowered)
        )

        # Opening sentences carry the who/what; later ones carry detail.
        position_bonus = 3 if index == 0 else 1 if index == 1 else 0
        length_bonus = 1 if 40 <= len(sentence) <= 240 else 0

        scored.append((signal * 2 + position_bonus + length_bonus, index, sentence))

    scored.sort(key=lambda item: (-item[0], item[1]))

    chosen = []
    used = 0

    for _, index, sentence in scored:
        if chosen and used + len(sentence) + 1 > max_chars:
            continue
        chosen.append((index, sentence))
        used += len(sentence) + 1
        if len(chosen) == 3:
            break

    if not chosen:
        return _truncate(description, max_chars)

    chosen.sort(key=lambda item: item[0])
    summary = ' '.join(sentence for _, sentence in chosen)

    return _truncate(summary, max_chars)


def _truncate(text: str, max_chars: int) -> str:
    text = (text or '').strip()
    if len(text) <= max_chars:
        return text

    cut = text[:max_chars].rsplit(' ', 1)[0].rstrip(' ,;:')
    return f'{cut}…'


# ---------------------------------------------------------------------------
# Department recommendation
# ---------------------------------------------------------------------------

# Ordered: the first matching rule wins, so the most specific phrasing sits
# at the top. Every department below is a real Indian office, not an
# invented one.
DEPARTMENT_RULES = [
    (
        ('ration', 'ration card', 'public distribution', 'राशन'),
        'Department of Food and Civil Supplies',
    ),
    (
        ('aadhaar', 'passport', 'licence', 'license', 'certificate',
         'आधार', 'प्रमाण पत्र', 'लाइसेंस'),
        'District Collectorate — Public Service Centre',
    ),
    (
        ('pension', 'old age', 'widow pension', 'पेंशन'),
        'Department of Social Welfare — Pension Cell',
    ),
    (
        ('electricity', 'power cut', 'street light', 'streetlight',
         'बिजली'),
        'Municipal Corporation — Electrical Department',
    ),
    (
        ('water', 'tap', 'pipeline', 'पानी', 'नल'),
        'Municipal Water Supply and Sewerage Board',
    ),
    (
        ('garbage', 'drain', 'drainage', 'sewer', 'sanitation', 'toilet',
         'कूड़ा', 'नाली', 'सफाई'),
        'Municipal Corporation — Sanitation Department',
    ),
    (
        ('road', 'pothole', 'footpath', 'bridge', 'सड़क', 'गड्ढा'),
        'Public Works Department (PWD)',
    ),
    (
        ('ragging', 'रैगिंग'),
        'University Grants Commission — Anti-Ragging Cell',
    ),
    (
        ('school', 'college', 'university', 'exam', 'scholarship', 'fee',
         'admission', 'स्कूल', 'कॉलेज', 'परीक्षा', 'छात्रवृत्ति', 'फीस'),
        'Department of Education — Grievance Cell',
    ),
    (
        ('hospital', 'doctor', 'ambulance', 'treatment', 'अस्पताल', 'डॉक्टर'),
        'Department of Health and Family Welfare',
    ),
    (
        ('salary', 'wage', 'employer', 'labour', 'labor', 'वेतन', 'मजदूर'),
        'Labour Department — Industrial Relations Cell',
    ),
    (
        ('dowry', 'domestic violence', 'harassment', 'stalking', 'molest',
         'eve teasing', 'दहेज', 'छेड़छाड़', 'उत्पीड़न'),
        'Women and Child Development Department / Police Women Help Desk',
    ),
    (
        ('fir', 'police', 'theft', 'assault', 'पुलिस', 'एफआईआर', 'चोरी'),
        'Police Department — Station House Officer',
    ),
    (
        ('caste', 'dalit', 'discrimination', 'untouchability', 'जाति',
         'भेदभाव', 'दलित'),
        'Department of Social Justice and Empowerment',
    ),
    (
        ('bribe', 'corruption', 'रिश्वत', 'भ्रष्टाचार'),
        'Anti-Corruption Bureau / Lokayukta',
    ),
    (
        ('child', 'बाल'),
        'Child Welfare Committee — District Child Protection Unit',
    ),
]

CATEGORY_DEPARTMENTS = {
    'women_safety': 'Women and Child Development Department / Police Women Help Desk',
    'student_rights': 'Department of Education — Grievance Cell',
    'citizen_rights': 'District Grievance Redressal Office',
    'social_justice': 'Department of Social Justice and Empowerment',
    'other': 'District Grievance Redressal Office',
}


def recommend_department(category: str, title: str, description: str) -> str:
    """Pick the most specific plausible office for this complaint."""
    text = normalize(f'{title} {description}')

    for terms, department in DEPARTMENT_RULES:
        if any(_count_hits(term, text) for term in terms):
            return department

    return CATEGORY_DEPARTMENTS.get(category, CATEGORY_DEPARTMENTS['other'])


# ---------------------------------------------------------------------------
# Duplicate / similarity detection
# ---------------------------------------------------------------------------

STOPWORDS = {
    'the', 'and', 'for', 'with', 'that', 'this', 'have', 'has', 'had', 'was',
    'were', 'are', 'is', 'been', 'being', 'not', 'but', 'from', 'they', 'them',
    'their', 'there', 'here', 'what', 'when', 'who', 'why', 'how', 'all', 'any',
    'our', 'your', 'his', 'her', 'its', 'also', 'very', 'about', 'into', 'over',
    'after', 'before', 'again', 'still', 'just', 'only', 'than', 'then', 'too',
    'please', 'kindly', 'sir', 'madam', 'would', 'could', 'should', 'will',
    'और', 'है', 'हैं', 'का', 'की', 'के', 'को', 'में', 'से', 'पर', 'यह',
    'वह', 'हो', 'था', 'थी', 'थे', 'ने', 'भी', 'कि', 'जो', 'लिए',
}


def tokens(text: str) -> set:
    """Content words only, so boilerplate does not create fake matches."""
    words = re.findall(r'[\w\u0900-\u097F]+', normalize(text))
    return {
        word for word in words
        if len(word) > 2 and word not in STOPWORDS and not word.isdigit()
    }


def similarity(first: str, second: str) -> float:
    """0-1 blend of token overlap and sequence similarity."""
    first_tokens, second_tokens = tokens(first), tokens(second)

    if not first_tokens or not second_tokens:
        return 0.0

    overlap = len(first_tokens & second_tokens) / len(first_tokens | second_tokens)
    sequence = SequenceMatcher(None, normalize(first), normalize(second)).ratio()

    return round(0.65 * overlap + 0.35 * sequence, 3)


def find_similar(title: str, description: str, candidates, threshold: float = 0.62):
    """Best local duplicate match above `threshold`, or ``(None, '')``.

    `candidates` is any iterable of objects exposing `id`, `title` and
    `description` -- normally a queryset slice of recent complaints.
    """
    best = None
    best_score = 0.0

    text = f'{title} {description}'

    for candidate in candidates:
        candidate_text = f'{candidate.title} {candidate.description}'
        score = similarity(text, candidate_text)

        if score > best_score:
            best, best_score = candidate, score

    if best is None or best_score < threshold:
        return None, ''

    return best, (
        f'Filed under the same wording as an earlier complaint '
        f'({round(best_score * 100)}% text match). An officer decides '
        f'whether they are the same grievance.'
    )


# ---------------------------------------------------------------------------
# One-shot analysis
# ---------------------------------------------------------------------------

def analyse(title: str, description: str, category: str = 'other') -> dict:
    """Every local signal for a complaint in one call.

    This is the offline baseline the Gemini pass improves on: the caller
    always has a complete, evidence-based assessment to fall back to.
    """
    score = urgency_score(title, description)
    suggested_category, confidence = detect_category(
        title, description, fallback=category,
    )

    return {
        'category': suggested_category,
        'category_confidence': confidence,
        'urgency': score,
        'priority': priority_from_urgency(score),
        'summary': summarize(title, description),
        'department': recommend_department(category, title, description),
        'sentiment': detect_sentiment(title, description),
        'emotion': detect_emotion(title, description),
        'language': detect_language(f'{title} {description}'),
        'keywords': top_keywords(title, description),
    }


def top_keywords(title: str, description: str, limit: int = 6) -> list:
    """Most load-bearing content words, for chips in the officer console."""
    text = normalize(f'{title} {description}')
    counts = {}

    for category_keywords in CATEGORY_KEYWORDS.values():
        for term in category_keywords:
            hits = _count_hits(term, text)
            if hits:
                counts[term] = counts.get(term, 0) + hits

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    return [term for term, _ in ranked[:limit]]
