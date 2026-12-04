"""Text normalisation for Bangla / English / Banglish citizen reports.

Ported (trimmed) from our NeuraHack preliminary notebook (ScamShield BD, section 1):
NFKC + Bangla digits -> ASCII + Bangla-script -> Banglish transliteration, so one matcher
and one TF-IDF space work for all three writing styles.
"""
import re
import unicodedata

BN_DIG = str.maketrans('০১২৩৪৫৬৭৮৯', '0123456789')
ASCII_TO_BN_DIG = str.maketrans('0123456789', '০১২৩৪৫৬৭৮৯')
ZW = re.compile('[​‌‍⁠﻿­️︎]')

BN_CONS = {'ক': 'k', 'খ': 'kh', 'গ': 'g', 'ঘ': 'gh', 'ঙ': 'ng', 'চ': 'ch', 'ছ': 'ch', 'জ': 'j', 'ঝ': 'jh', 'ঞ': 'n',
           'ট': 't', 'ঠ': 'th', 'ড': 'd', 'ঢ': 'dh', 'ণ': 'n', 'ত': 't', 'থ': 'th', 'দ': 'd', 'ধ': 'dh', 'ন': 'n',
           'প': 'p', 'ফ': 'f', 'ব': 'b', 'ভ': 'bh', 'ম': 'm', 'য': 'j', 'র': 'r', 'ল': 'l', 'শ': 'sh', 'ষ': 'sh',
           'স': 's', 'হ': 'h', 'ড়': 'r', 'ঢ়': 'rh', 'য়': 'y', 'ৎ': 't'}
BN_VOW = {'অ': 'o', 'আ': 'a', 'ই': 'i', 'ঈ': 'i', 'উ': 'u', 'ঊ': 'u', 'ঋ': 'ri', 'এ': 'e', 'ঐ': 'oi', 'ও': 'o', 'ঔ': 'ou'}
BN_SIGN = {'া': 'a', 'ি': 'i', 'ী': 'i', 'ু': 'u', 'ূ': 'u', 'ৃ': 'ri', 'ে': 'e', 'ৈ': 'oi', 'ো': 'o', 'ৌ': 'ou'}
BN_MISC = {'ং': 'ng', 'ঃ': 'h', 'ঁ': '', '্': '', '়': ''}
# water-domain loan words / common spellings (transliteration alone gets these wrong)
BN_LOAN = {'পানি': 'pani', 'পানির': 'panir', 'চাপ': 'chap', 'কম': 'kom', 'নেই': 'nei', 'নাই': 'nai', 'আসে': 'ase',
           'পাইপ': 'pipe', 'লিক': 'leak', 'ফেটে': 'fete', 'ময়লা': 'moyla', 'গন্ধ': 'gondho', 'ওয়াসা': 'wasa',
           'লাইন': 'line', 'রাস্তায়': 'rastay', 'জলাবদ্ধতা': 'jolabaddhota', 'একদম': 'ekdom', 'খুব': 'khub'}
_NUKTA = [('য়', 'য়'), ('ড়', 'ড়'), ('ঢ়', 'ঢ়')]
_BN_WORD = re.compile('[ঀ-৿]+')
BN_LOAN = {unicodedata.normalize('NFKC', a): b for a, b in BN_LOAN.items()}

# Banglish cue words: Latin text that is really Bangla (the language label is often wrong)
BANGLISH_CUES = {'pani', 'nai', 'nei', 'kom', 'ase', 'ashe', 'asena', 'chap', 'e', 'te', 'matro', 'ekdom', 'khub',
                 'shukno', 'fata', 'phete', 'raste', 'rastay', 'gondho', 'moyla', 'bhai', 'apu', 'amader', 'amar',
                 'keno', 'kichu', 'hocche', 'hoy', 'na', 'ar', 'theke', 'jonno', 'aschhe', 'basay', 'bari'}


def _fix_nukta(w):
    for a, b in _NUKTA:
        w = w.replace(a, b)
    return w


def _translit_word(w):
    if w in BN_LOAN:
        return BN_LOAN[w]
    w = _fix_nukta(w)
    out, n = [], len(w)
    for i, ch in enumerate(w):
        if ch in BN_CONS:
            out.append(BN_CONS[ch])
            nx = w[i + 1] if i + 1 < n else ''
            nn = w[i + 2] if i + 2 < n else ''
            if nx in BN_CONS and (i == 0 or nn not in BN_SIGN):
                out.append('o')
        elif ch in BN_VOW:
            out.append(BN_VOW[ch])
        elif ch in BN_SIGN:
            out.append(BN_SIGN[ch])
        elif ch in BN_MISC:
            out.append(BN_MISC[ch])
        elif ch.isdigit():
            out.append(ch)
    return ''.join(out)


def basic(text):
    """NFKC, zero-width removal, Bangla digits -> ASCII, lowercase, punctuation -> space."""
    t = unicodedata.normalize('NFKC', str(text or ''))
    t = ZW.sub('', t).translate(BN_DIG).lower()
    t = _fix_nukta(t)
    t = re.sub(r'[^\wঀ-৿]+', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def translit(text):
    """Banglish rendering of the Bangla-script words ('' if there are none)."""
    return ' '.join(_translit_word(w) for w in _BN_WORD.findall(basic(text)))


def match_key(text):
    """Normalised text + transliteration appended: one string that every matcher/vectoriser uses."""
    b = basic(text)
    tr = translit(b)
    return f'{b} {tr}'.strip() if tr else b


def tokens(text):
    return match_key(text).split()


def detect_language(text):
    """bn (Bangla script), en, banglish (Latin script Bangla) or mixed."""
    raw = str(text or '')
    has_bn = bool(_BN_WORD.search(raw))
    latin = re.findall(r'[a-zA-Z]+', raw)
    if has_bn and latin:
        return 'mixed'
    if has_bn:
        return 'bn'
    cues = sum(w.lower() in BANGLISH_CUES for w in latin)
    return 'banglish' if cues >= 1 and cues / max(len(latin), 1) >= 0.15 else 'en'


def to_bn_digits(s):
    return str(s).translate(ASCII_TO_BN_DIG)


PHONE = re.compile(r'(?:\+?88)?0?1[3-9]\d{8}')
EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+')


def redact(text):
    """Remove phone numbers / e-mails before text is logged or shown (hygiene, section 11)."""
    t = PHONE.sub('[phone]', str(text or ''))
    return EMAIL.sub('[email]', t)
