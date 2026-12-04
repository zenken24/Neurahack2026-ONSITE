"""Role 3 - Citizen reports intelligence.

Pipeline (one call: run_reports_role):
  1. validate   : schema checks; bad rows rejected with a reason (never silently dropped)
  2. normalise  : NFKC, Bangla digits, Bangla->Banglish transliteration; own language detection
                  (the supplied `language` label is not trusted)
  3. locate     : report -> DMA by  hint  >  gazetteer alias (text, landmark, transliteration)
                  >  lat/lon (polygon, then nearest centroid).  Ambiguous / unknown -> review.
  4. classify   : issue type by BN/EN/Banglish lexicon, TF-IDF nearest-prototype fallback
  5. dedup      : explicit duplicate_of + char n-gram TF-IDF cosine within the same DMA and time window
  6. cluster    : unique reports per DMA inside the window = one incident
  7. score      : per-DMA RoleOutput {score, confidence, evidence, flags}. Social-heavy, amplified
                  floods raise suspicion but LOWER confidence (a viral post is not the truth).

Report evidence alone never confirms a leak: confidence is capped at REPORT_CONF_CAP and the
fusion layer decides verification-first when hydraulic/metric roles disagree.
"""
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .text_norm import basic, translit, match_key, detect_language, redact, to_bn_digits

log = logging.getLogger('intel.reports')
ROLE_VERSION = 'reports-v1.0'

# ----------------------------------------------------------------------------- config
WINDOW_H = 6                 # scoring window ("7 reports in 6h")
DUP_WINDOW_MIN = 120         # near-duplicate text must be this close in time
DUP_COSINE = 0.75            # char n-gram TF-IDF cosine for a near-duplicate
REPORT_CONF_CAP = 0.80       # reports alone never give high certainty
CHANNEL_W = {'call_center': 1.0, 'ward_booth': 1.0, 'app': 0.9, 'social': 0.5}
CHANNELS = set(CHANNEL_W)
LANGS = {'bn', 'en', 'mixed'}
DMA_RE = re.compile(r'^DMA-[A-Z]{3}-[0-9]{3}$')

ISSUE_SEVERITY = {'leak': 1.0, 'no_water': 0.9, 'contamination': 0.8, 'low_pressure': 0.7,
                  'waterlogging': 0.4, 'unspecified': 0.4}
ISSUE_BN = {'leak': 'পাইপ লিক', 'no_water': 'পানি না আসা', 'contamination': 'ময়লা পানি',
            'low_pressure': 'পানির চাপ কম', 'waterlogging': 'জলাবদ্ধতা', 'unspecified': 'পানি সংক্রান্ত সমস্যা'}
# lexicon on match_key() text (Bangla words are matched through their transliteration too)
ISSUE_LEX = [
    ('leak', r'\bleak|\bburst|pipe ?(?:fata|fete|phete|bhanga)|পাইপ ফেটে|লিক|water on (?:the )?road|rastay pani|overflow'),
    ('no_water', r'no water|\bdry\b|pani (?:nei|nai|ase na|ashe na|asena|ashena)|পানি (?:নেই|নাই|আসে না)|shukno|without water'),
    ('contamination', r'dirty|smell|brown water|moyla|ময়লা|gondho|গন্ধ|contaminat'),
    ('low_pressure', r'low pressure|pressure (?:kom|low)|chap (?:\w+ )?kom|চাপ (?:\S+ )?কম|pani kom|trickle|weak flow|পানি কম'),
    ('waterlogging', r'waterlog|jolabaddhota|জলাবদ্ধতা|flood'),
]
ISSUE_PROTOTYPES = {   # TF-IDF fallback when no lexicon rule fires
    'leak': ['pipe leak water running on street', 'pipe fete gese rastay pani', 'পাইপ ফেটে পানি পড়ছে'],
    'no_water': ['no water supply since morning', 'pani ashe na shara din', 'পানি নেই সকাল থেকে'],
    'low_pressure': ['very low water pressure', 'pani khub kom ashe', 'পানির চাপ খুব কম'],
    'contamination': ['dirty smelly water', 'pani moyla gondho', 'পানিতে ময়লা গন্ধ'],
}


# ----------------------------------------------------------------------------- output shape (CONTRACT.md)
@dataclass
class Evidence:
    field: str
    value: object
    baseline: object = None
    source_ts: str | None = None


@dataclass
class RoleOutput:
    role: str
    dma_id: str
    score: float
    confidence: float
    evidence: list = field(default_factory=list)
    status: str = 'ok'                     # ok | degraded | down
    flags: list = field(default_factory=list)
    version: str = ROLE_VERSION

    def to_dict(self):
        return asdict(self)


# ----------------------------------------------------------------------------- 1. validation
def _blank(v):
    return v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() in ('', 'null', 'nan', 'None')


def validate_reports(df: pd.DataFrame, dma_ids: set) -> tuple[pd.DataFrame, list[dict]]:
    """Return (valid rows, rejected [{report_id, reason}]). Unknown hints are cleared, not rejected."""
    df = df.copy()
    for c in ['landmark', 'dma_id_hint', 'duplicate_of', 'lat', 'lon']:
        if c not in df:
            df[c] = None
    df = df.astype(object)
    df = df.map(lambda v: None if _blank(v) else v).astype(object)
    keep, rejected = [], []
    seen = set()
    for i, r in df.iterrows():
        rid = r.get('report_id')
        reason = None
        ts = pd.to_datetime(r.get('ts'), utc=True, errors='coerce')
        if _blank(rid):
            reason = 'missing report_id'
        elif rid in seen:
            reason = 'duplicate report_id'
        elif pd.isna(ts):
            reason = 'invalid timestamp'
        elif r.get('channel') not in CHANNELS:
            reason = f'invalid channel {r.get("channel")!r}'
        elif _blank(r.get('text')) or len(str(r['text'])) > 2000:
            reason = 'missing or too-long text'
        elif r.get('language') not in LANGS:
            reason = f'invalid language {r.get("language")!r}'
        else:
            for c in ('lat', 'lon'):
                v = pd.to_numeric(r.get(c), errors='coerce')
                df.at[i, c] = None if pd.isna(v) else float(v)
            hint = r.get('dma_id_hint')
            if not _blank(hint) and (not DMA_RE.match(str(hint)) or hint not in dma_ids):
                df.at[i, 'dma_id_hint'] = None          # bad hint: fall back to landmark/geo matching
            df.at[i, 'ts'] = ts
        if reason:
            rejected.append({'report_id': rid, 'reason': reason})
            log.warning('report rejected id=%s reason=%s', rid, reason)
        else:
            seen.add(rid)
            keep.append(i)
    return df.loc[keep].reset_index(drop=True), rejected


# ----------------------------------------------------------------------------- 3. locate
def _point_in_poly(lon, lat, ring):
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]; xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi + 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = 0.5 - math.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * (1 - math.cos((lon2 - lon1) * p)) / 2
    return 12742 * math.asin(math.sqrt(a))


class DmaLocator:
    """Map a report to a DMA. Each answer carries a method, a confidence and review reasons."""

    def __init__(self, gazetteer: pd.DataFrame, dma_master: pd.DataFrame, boundaries: dict | None = None):
        self.master = dma_master.set_index('dma_id')
        self.aliases = []                          # (alias tokens, dma_id, landmark)
        for _, g in gazetteer.iterrows():
            for a in set(str(g['aliases']).split('|')) | {str(g['landmark'])}:
                for toks in {tuple(basic(a).split()), tuple(translit(a).split())}:   # script form + Banglish form
                    if toks:
                        self.aliases.append((list(toks), g['dma_id'], g['landmark']))
        # first tokens shared by aliases of several DMAs (e.g. "mirpur") -> ambiguous on their own
        heads = {}
        for toks, d, _ in self.aliases:
            heads.setdefault(toks[0], set()).add(d)
        self.ambiguous_heads = {h for h, ds in heads.items() if len(ds) > 1 and not any(
            t == [h] for t, _, _ in self.aliases)}
        self.polys = {}
        for f in (boundaries or {}).get('features', []):
            self.polys[f['properties']['dma_id']] = f['geometry']['coordinates'][0]

    @staticmethod
    def _seq_match(text_toks, alias_toks):
        """alias tokens appear contiguously; last token may carry a short suffix (ধানমন্ডি ২৭-এ, beribadhe)."""
        n = len(alias_toks)
        for i in range(len(text_toks) - n + 1):
            ok = all(text_toks[i + j] == alias_toks[j] for j in range(n - 1))
            last = text_toks[i + n - 1]
            if ok and last.startswith(alias_toks[-1]) and len(last) - len(alias_toks[-1]) <= 3:
                return True
        return False

    def gazetteer(self, text):
        toks = match_key(text).split()
        hits = {}
        for a, d, lm in self.aliases:
            if self._seq_match(toks, a):
                score = sum(len(t) for t in a)
                if score > hits.get(d, (0, None))[0]:
                    hits[d] = (score, lm)
        if not hits:
            amb = sorted({h for h in toks if h in self.ambiguous_heads})
            return None, None, (['ambiguous_place:' + amb[0]] if amb else [])
        best = sorted(hits.items(), key=lambda kv: -kv[1][0])
        if len(best) > 1 and best[0][1][0] == best[1][1][0]:
            return None, None, ['ambiguous_place:' + '/'.join(d for d, _ in best[:2])]
        return best[0][0], best[0][1][1], []

    def geo(self, lat, lon):
        if _blank(lat) or _blank(lon):
            return None, 0.0
        lat, lon = float(lat), float(lon)
        for d, ring in self.polys.items():
            if _point_in_poly(lon, lat, ring):
                return d, 0.85
        dist = [(_km(lat, lon, r.centroid_lat, r.centroid_lon), d) for d, r in self.master.iterrows()]
        km, d = min(dist)
        return (d, 0.6) if km <= 1.5 else (None, 0.0)

    def locate(self, r) -> dict:
        hint = None if _blank(r.get('dma_id_hint')) else r.get('dma_id_hint')
        gz_text, lm_text, gz_reason = self.gazetteer(r['text'])
        gz_lm, _, _ = self.gazetteer('' if _blank(r.get('landmark')) else r.get('landmark'))
        geo_d, geo_c = self.geo(r.get('lat'), r.get('lon'))
        reasons = list(gz_reason)
        named = gz_text or gz_lm
        if hint:
            conf, method = 0.9, 'hint'
            if named and named != hint:
                conf, reasons = 0.5, reasons + [f'hint_conflicts_landmark:{named}']
            elif named == hint:
                conf = 0.95
            if geo_d and geo_d != hint:
                conf, reasons = min(conf, 0.5), reasons + [f'hint_conflicts_geo:{geo_d}']
            return dict(dma_id=hint, dma_method=method, dma_conf=conf, review=reasons)
        if gz_text:
            return dict(dma_id=gz_text, dma_method='gazetteer_text', dma_conf=0.8, review=reasons)
        if gz_lm:
            return dict(dma_id=gz_lm, dma_method='gazetteer_landmark', dma_conf=0.7, review=reasons)
        if geo_d:
            return dict(dma_id=geo_d, dma_method='geo', dma_conf=geo_c, review=reasons)
        return dict(dma_id=None, dma_method='unresolved', dma_conf=0.0, review=reasons + ['no_location_match'])


# ----------------------------------------------------------------------------- 4. classify
class IssueClassifier:
    def __init__(self):
        self.lex = [(k, re.compile(p)) for k, p in ISSUE_LEX]
        self.labels, docs = [], []
        for k, exs in ISSUE_PROTOTYPES.items():
            for e in exs:
                self.labels.append(k); docs.append(match_key(e))
        self.vec = TfidfVectorizer(analyzer='char_wb', ngram_range=(2, 4)).fit(docs)
        self.P = self.vec.transform(docs)

    def __call__(self, text) -> tuple[str, str]:
        k = match_key(text)
        raw = basic(text)
        for label, rx in self.lex:
            if rx.search(k) or rx.search(raw):
                return label, 'lexicon'
        sims = cosine_similarity(self.vec.transform([k]), self.P)[0]
        j = int(sims.argmax())
        return (self.labels[j], 'tfidf_prototype') if sims[j] >= 0.5 else ('unspecified', 'none')


# ----------------------------------------------------------------------------- 5. dedup
def dedup(df: pd.DataFrame) -> pd.Series:
    """Canonical report_id per row (itself if unique). Union-find over explicit + text-similar links."""
    ids = df['report_id'].tolist()
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:                       # keep the earliest report as the canonical one
            ta, tb = ts_of[ra], ts_of[rb]
            parent[rb if (ta, ra) <= (tb, rb) else ra] = ra if (ta, ra) <= (tb, rb) else rb

    ts_of = dict(zip(df['report_id'], df['ts']))
    for rid, dup in zip(df['report_id'], df['duplicate_of']):
        if dup and dup in parent:
            union(rid, dup)
    if len(df) > 1:
        X = TfidfVectorizer(analyzer='char_wb', ngram_range=(2, 4)).fit_transform(df['mkey'])
        S = cosine_similarity(X)
        t = df['ts'].map(lambda x: x.timestamp() / 60).values
        dma = df['dma_id'].fillna('?').values
        for i in range(len(df)):
            for j in range(i + 1, len(df)):
                if S[i, j] >= DUP_COSINE and abs(t[i] - t[j]) <= DUP_WINDOW_MIN and dma[i] == dma[j]:
                    union(ids[i], ids[j])
    return pd.Series([find(i) for i in ids], index=df.index)


# ----------------------------------------------------------------------------- 7. score
def _score_dma(dma_id, win: pd.DataFrame, hist_per_window: float, as_of) -> RoleOutput:
    if win.empty:
        return RoleOutput('reports', dma_id, 0.0, 0.5,
                          [asdict(Evidence('unique_reports_%dh' % WINDOW_H, 0, round(hist_per_window, 2)))])
    uniq = win[win['canonical_id'] == win['report_id']]
    n_raw, n_uniq = len(win), len(uniq)
    eff = float((uniq['channel'].map(CHANNEL_W) * uniq['issue'].map(ISSUE_SEVERITY) * uniq['dma_conf']).sum())
    score = 1 - math.exp(-eff / 4)
    amplification = n_raw / max(n_uniq, 1)
    social_share = float((win['channel'] == 'social').mean())
    channels = sorted(uniq['channel'].unique())
    weak_loc = float((uniq['dma_conf'] < 0.7).mean())

    conf = 0.45 + 0.1 * min(len(channels) - 1, 3) + (0.1 if (uniq['channel'] != 'social').any() else 0)
    flags = []
    flood = n_raw >= 5                      # too few messages to call it a flood
    if flood and amplification >= 1.5:
        conf -= 0.15; flags.append('amplified_duplicates')
    if flood and social_share >= 0.6:
        conf -= 0.1; flags.append('social_heavy')
    if flood and amplification >= 1.5 and social_share >= 0.6:
        flags.append('viral_suspect')
    conf -= 0.15 * weak_loc
    conf = float(np.clip(conf, 0.1, REPORT_CONF_CAP))
    flags.append('verification_first')     # reports alone never justify excavation

    issues = uniq['issue'].value_counts().to_dict()
    first, last = win['ts'].min(), win['ts'].max()
    ev = [
        Evidence(f'unique_reports_{WINDOW_H}h', n_uniq, round(hist_per_window, 2), last.isoformat()),
        Evidence(f'raw_reports_{WINDOW_H}h', n_raw, None, last.isoformat()),
        Evidence('amplification_ratio', round(amplification, 2), 1.0),
        Evidence('social_share', round(social_share, 2)),
        Evidence('channels', channels),
        Evidence('issue_mix', issues),
        Evidence('span_minutes', int((last - first).total_seconds() // 60), None, first.isoformat()),
        Evidence('sample_report_ids', uniq['report_id'].head(5).tolist()),
    ]
    return RoleOutput('reports', dma_id, round(score, 3), round(conf, 2), [asdict(e) for e in ev], 'ok', flags)


def bangla_summary(out: RoleOutput, landmark: str | None) -> str:
    """Report part of the Bangla alert. Cites only computed evidence fields (guardrail section 15)."""
    ev = {e['field']: e['value'] for e in out.evidence}
    n_u, n_r = ev.get(f'unique_reports_{WINDOW_H}h', 0), ev.get(f'raw_reports_{WINDOW_H}h', 0)
    if not n_u:
        return ''
    top = max(ev['issue_mix'].items(), key=lambda kv: kv[1])[0]
    place = landmark or out.dma_id
    s = (f'{place} এলাকায় গত {to_bn_digits(WINDOW_H)} ঘণ্টায় {ISSUE_BN[top]} নিয়ে '
         f'{to_bn_digits(n_u)}টি আলাদা অভিযোগ এসেছে (মোট {to_bn_digits(n_r)}টি বার্তা)।')
    if 'viral_suspect' in out.flags:
        s += ' অনেক বার্তা একই পোস্টের পুনরাবৃত্তি, তাই আগে মাঠে যাচাই প্রয়োজন।'
    return s


# ----------------------------------------------------------------------------- public entry point
def run_reports_role(reports: pd.DataFrame, gazetteer: pd.DataFrame, dma_master: pd.DataFrame,
                     boundaries: dict | None = None, as_of=None, window_h: int = WINDOW_H) -> dict:
    dma_ids = set(dma_master['dma_id'])
    df, rejected = validate_reports(reports, dma_ids)
    loc = DmaLocator(gazetteer, dma_master, boundaries)
    clf = IssueClassifier()

    rows = []
    for _, r in df.iterrows():
        L = loc.locate(r)
        issue, issue_method = clf(r['text'])
        lang = detect_language(r['text'])
        label_ok = (lang == r['language']) or (lang == 'banglish' and r['language'] == 'mixed')
        rows.append({**L, 'issue': issue, 'issue_method': issue_method, 'detected_lang': lang,
                     'lang_label_mismatch': not label_ok, 'mkey': match_key(r['text']),   # text only: a shared landmark must not make reports 'similar'
                     'text_redacted': redact(r['text'])})
    ann = pd.concat([df, pd.DataFrame(rows, index=df.index)], axis=1) if len(df) else df
    if ann.empty:
        return dict(role_outputs=[RoleOutput('reports', d, 0.0, 0.5).to_dict() for d in sorted(dma_ids)],
                    annotated=[], review=[], rejected=rejected, alerts_bn={}, version=ROLE_VERSION)
    ann['canonical_id'] = dedup(ann)
    ann['is_duplicate'] = ann['canonical_id'] != ann['report_id']

    as_of = pd.to_datetime(as_of, utc=True) if as_of is not None else ann['ts'].max()
    start = as_of - pd.Timedelta(hours=window_h)
    in_win = ann[(ann['ts'] > start) & (ann['ts'] <= as_of)]
    hist = ann[ann['ts'] <= start]
    hist_days = max((start - hist['ts'].min()).total_seconds() / 86400, 1) if len(hist) else 1

    outputs, alerts = [], {}
    lm_by_dma = {}                       # Bangla-script name for the alert, else the English landmark
    for _, g in gazetteer.iterrows():
        bn = [a for a in str(g['aliases']).split('|') if re.search('[\u0980-\u09ff]', a)]
        lm_by_dma.setdefault(g['dma_id'], bn[0] if bn else g['landmark'])
    for d in sorted(dma_ids):
        h = hist[(hist['dma_id'] == d) & ~hist['is_duplicate']]
        hist_per_window = len(h) / hist_days * (window_h / 24)
        o = _score_dma(d, in_win[in_win['dma_id'] == d], hist_per_window, as_of)
        outputs.append(o.to_dict())
        msg = bangla_summary(o, lm_by_dma.get(d))
        if msg:
            alerts[d] = msg

    review = [{'report_id': r.report_id, 'reasons': r.review, 'dma_id': r.dma_id}
              for r in ann.itertuples() if r.review or _blank(r.dma_id)]
    for r in review:
        log.info('report needs review id=%s reasons=%s', r['report_id'], r['reasons'])
    cols = ['report_id', 'ts', 'channel', 'language', 'detected_lang', 'lang_label_mismatch', 'dma_id',
            'dma_method', 'dma_conf', 'issue', 'issue_method', 'canonical_id', 'is_duplicate', 'text_redacted']
    out = ann[cols].assign(ts=ann['ts'].map(lambda t: t.isoformat())).astype(object)
    annotated = out.where(out.notna(), None).to_dict('records')
    return dict(role_outputs=outputs, annotated=annotated, review=review, rejected=rejected,
                alerts_bn=alerts, as_of=as_of.isoformat(), version=ROLE_VERSION)


def load_pack(pack='Data_Pack', extra_reports: list[str] | None = None):
    s = f'{pack}/samples'
    reports = pd.read_csv(f'{s}/citizen_reports.csv', dtype=str, keep_default_na=False)
    for p in extra_reports or []:
        reports = pd.concat([reports, pd.read_csv(p, dtype=str, keep_default_na=False)], ignore_index=True)
    gaz = pd.read_csv(f'{s}/landmark_gazetteer.csv')
    master = pd.read_csv(f'{s}/dma_master.csv')
    with open(f'{s}/dma_boundaries.geojson') as f:
        geo = json.load(f)
    return reports, gaz, master, geo


if __name__ == '__main__':   # python -m server.intel.reports [extra_reports.csv ...]
    import sys
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s %(message)s')
    rep, gaz, master, geo = load_pack(extra_reports=sys.argv[1:])
    res = run_reports_role(rep, gaz, master, geo)
    top = sorted(res['role_outputs'], key=lambda o: -o['score'])[:3]
    print(json.dumps({'as_of': res['as_of'], 'top': top, 'alerts_bn': res['alerts_bn'],
                      'review': res['review'], 'rejected': res['rejected']}, ensure_ascii=False, indent=1, default=str))
