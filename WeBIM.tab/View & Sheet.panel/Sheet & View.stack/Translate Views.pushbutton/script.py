# -*- coding: utf-8 -*-
"""Preview and apply hybrid view-name translation with editable rules."""

__title__ = "Translate Views"

import json
import os
import re
import codecs
import difflib
import tempfile
import subprocess
import unicodedata

from pyrevit import revit, DB, forms

try:
    text_type = unicode
except NameError:
    text_type = str


SCRIPT_DIR = os.path.dirname(__file__)
MAIN_XAML = os.path.join(SCRIPT_DIR, "ui.xaml")
RULES_XAML = os.path.join(SCRIPT_DIR, "rules_ui.xaml")
TRANSLATOR_WORKER = os.path.join(SCRIPT_DIR, "translator_worker.py")
RULES_JSON = os.path.join(SCRIPT_DIR, "rules.json")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")
VIEW_PARAMETER_NAME = "VNT.Ins.ViewNameVietNamese"
SHEET_PARAMETER_NAME = "VNT.Ins.SheetName.VI"

DEFAULT_SETTINGS = {
    "enable_glossary": True,
    "enable_level_code": True,
    "preserve_uppercase": True,
    "use_ollama": True,
    "rename_vietnamese_views": True,
    "write_vietnamese_parameter": True,
    "auto_learn_rules": True,
}

DEFAULT_RULES = [
    {"enabled": True, "source": u"hiện trạng cải tạo", "target": u"Existing Renovation"},
    {"enabled": True, "source": u"hiện trạng", "target": u"Existing"},
    {"enabled": True, "source": u"cải tạo", "target": u"Renovation"},
    {"enabled": True, "source": u"phá dỡ", "target": u"Demolition"},
    {"enabled": True, "source": u"xây mới", "target": u"New Build"},
    {"enabled": True, "source": u"tổng mặt bằng", "target": u"Site Plan"},
    {"enabled": True, "source": u"mặt bằng định vị", "target": u"Setting Out Plan"},
    {"enabled": True, "source": u"mặt bằng hoàn thiện", "target": u"Finish Plan"},
    {"enabled": True, "source": u"mặt bằng trần", "target": u"Reflected Ceiling Plan"},
    {"enabled": True, "source": u"mặt bằng mái", "target": u"Roof Plan"},
    {"enabled": True, "source": u"mặt bằng", "target": u"Floor Plan"},
    {"enabled": True, "source": u"mặt cắt", "target": u"Section"},
    {"enabled": True, "source": u"mặt đứng", "target": u"Elevation"},
    {"enabled": True, "source": u"triển khai", "target": u"Enlarged"},
    {"enabled": True, "source": u"chi tiết", "target": u"Detail"},
    {"enabled": True, "source": u"phối cảnh", "target": u"Perspective"},
    {"enabled": True, "source": u"khung nhìn", "target": u"View"},
    {"enabled": True, "source": u"khu vực", "target": u"Area"},
    {"enabled": True, "source": u"hành lang", "target": u"Corridor"},
    {"enabled": True, "source": u"sảnh", "target": u"Lobby"},
    {"enabled": True, "source": u"thang máy", "target": u"Lift"},
    {"enabled": True, "source": u"cầu thang", "target": u"Stair"},
    {"enabled": True, "source": u"thang bộ", "target": u"Stair"},
    {"enabled": True, "source": u"vệ sinh", "target": u"Toilet"},
    {"enabled": True, "source": u"nhà vệ sinh", "target": u"Toilet"},
    {"enabled": True, "source": u"phòng kỹ thuật", "target": u"Technical Room"},
    {"enabled": True, "source": u"kỹ thuật", "target": u"Technical"},
    {"enabled": True, "source": u"kiến trúc", "target": u"Architecture"},
    {"enabled": True, "source": u"kết cấu", "target": u"Structure"},
    {"enabled": True, "source": u"điện nhẹ", "target": u"ELV"},
    {"enabled": True, "source": u"điện", "target": u"Electrical"},
    {"enabled": True, "source": u"cấp thoát nước", "target": u"Plumbing"},
    {"enabled": True, "source": u"nước", "target": u"Plumbing"},
    {"enabled": True, "source": u"phòng", "target": u"Room"},
    {"enabled": True, "source": u"tum mái", "target": u"Roof Bulkhead"},
    {"enabled": True, "source": u"mái", "target": u"Roof"},
    {"enabled": True, "source": u"bán hầm", "target": u"Semi Basement"},
    {"enabled": True, "source": u"tầng hầm", "target": u"Basement"},
    {"enabled": True, "source": u"tầng trệt", "target": u"Ground Floor"},
    {"enabled": True, "source": u"tầng lửng", "target": u"Mezzanine"},
    {"enabled": True, "source": u"tầng áp mái", "target": u"Attic Floor"},
    {"enabled": True, "source": u"tầng kỹ thuật", "target": u"Technical Floor"},
    {"enabled": True, "source": u"trục", "target": u"Grid"},
    {"enabled": True, "source": u"khối", "target": u"Block"},
    {"enabled": True, "source": u"cửa đi", "target": u"Door"},
    {"enabled": True, "source": u"cửa sổ", "target": u"Window"},
    {"enabled": True, "source": u"nội thất", "target": u"Interior"},
    {"enabled": True, "source": u"ngoại thất", "target": u"Exterior"},
]

EN_CANONICAL_RULES = [
    (u"as built", u"Existing"),
    (u"existing condition", u"Existing"),
    (u"current status", u"Existing"),
    (u"floor", u"Floor"),
    (u"level", u"Level"),
]

VI_CANONICAL_RULES = [
    (u"hiện trạng", u"Hiện trạng"),
]

EN_STATUS_TERMS = [
    u"Existing Renovation",
    u"Existing",
    u"Renovation",
    u"Demolition",
    u"New Build",
]

EN_VIEW_TYPE_TERMS = [
    u"Setting Out Plan",
    u"Reflected Ceiling Plan",
    u"Finish Plan",
    u"Site Plan",
    u"Roof Plan",
    u"Floor Plan",
    u"Section",
    u"Elevation",
    u"Enlarged",
    u"Detail",
    u"Perspective",
    u"View",
]

VI_STATUS_TERMS = [
    u"Hiện trạng cải tạo",
    u"Hiện trạng",
    u"Cải tạo",
    u"Phá dỡ",
    u"Xây mới",
]

VI_VIEW_TYPE_TERMS = [
    u"Mặt bằng định vị",
    u"Mặt bằng trần",
    u"Mặt bằng hoàn thiện",
    u"Tổng mặt bằng",
    u"Mặt bằng mái",
    u"Mặt bằng",
    u"Mặt cắt",
    u"Mặt đứng",
    u"Triển khai",
    u"Chi tiết",
    u"Phối cảnh",
    u"Khung nhìn",
]

DEFAULT_VI_STATUS_SOURCE_PHRASES = [
    u"hiện trạng cải tạo",
    u"hiện trạng",
    u"cải tạo",
    u"phá dỡ",
    u"xây mới",
]

DEFAULT_VI_VIEW_TYPE_SOURCE_PHRASES = [
    u"mặt bằng định vị",
    u"mặt bằng trần",
    u"mặt bằng hoàn thiện",
    u"tổng mặt bằng",
    u"mặt bằng mái",
    u"mặt bằng",
    u"mặt cắt",
    u"mặt đứng",
    u"triển khai",
    u"chi tiết",
    u"phối cảnh",
    u"khung nhìn",
]

UPPERCASE_TERMS = set([
    "MEP", "RCP", "3D", "ID", "HVAC", "BIM", "WC", "PCCC", "ELV", "FL",
])

IGNORED_TOKENS = set([
    "a", "an", "the", "of", "to", "for", "and", "in", "on", "at",
    "v", "w", "c", "e", "s", "n", "m", "p", "r", "l", "lv", "tp",
    "3d", "2d", "id", "no", "mep", "hvac", "rvt", "bim", "wc", "ac",
    "dc", "typ", "fl",
])


def to_text(value):
    if value is None:
        return u""
    if isinstance(value, text_type):
        return value
    try:
        return text_type(value)
    except Exception:
        return u"{}".format(value)


def clone_settings(settings):
    return dict((key, bool(value)) for key, value in settings.items())


def clone_rules(rules):
    return [
        {"enabled": bool(rule.get("enabled", True)), "source": to_text(rule.get("source")), "target": to_text(rule.get("target"))}
        for rule in rules
    ]


def load_rules_from_file():
    if not os.path.exists(RULES_JSON):
        return clone_rules(DEFAULT_RULES)

    try:
        with codecs.open(RULES_JSON, "r", "utf-8") as rules_stream:
            payload = json.load(rules_stream)
        return clone_rules(payload.get("rules", []))
    except Exception:
        return clone_rules(DEFAULT_RULES)


def save_rules_to_file(rules):
    payload = {"rules": clone_rules(rules)}
    with codecs.open(RULES_JSON, "w", "utf-8") as rules_stream:
        json.dump(payload, rules_stream, ensure_ascii=False, indent=2)


def upsert_exact_rule(rules, source_text, target_text):
    source_value = uppercase_text(normalize_spacing(source_text))
    target_value = uppercase_text(normalize_spacing(target_text))
    if not source_value or not target_value:
        return False

    for rule in rules:
        if normalize_phrase(rule.get("source")) != normalize_phrase(source_value):
            continue
        changed = False
        if to_text(rule.get("target")) != target_value:
            rule["target"] = target_value
            changed = True
        if not rule.get("enabled", True):
            rule["enabled"] = True
            changed = True
        return changed

    rules.append({
        "enabled": True,
        "source": source_value,
        "target": target_value,
    })
    return True


def strip_accents(value):
    normalized = unicodedata.normalize("NFD", to_text(value))
    return u"".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def normalize_phrase(value):
    text = strip_accents(value).lower()
    text = re.sub(r"[_\-]+", u" ", text)
    text = re.sub(r"\s+", u" ", text)
    return text.strip()


def normalize_spacing(value):
    text = to_text(value)
    text = re.sub(r"\s+", u" ", text)
    text = re.sub(r"\s+([/_\-.(),])", r"\1", text)
    text = re.sub(r"([/_\-.(),])\s*", r"\1 ", text)
    return re.sub(r"\s+", u" ", text).strip()


def tokenize_words(value):
    return re.findall(r"[A-Za-zÀ-ỹ]+", to_text(value), re.UNICODE)


def contains_vietnamese_diacritics(value):
    text = to_text(value)
    return strip_accents(text) != text


def is_likely_identifier(token):
    raw = to_text(token)
    if not raw:
        return True
    if re.search(r"\d", raw):
        return True
    if re.match(r"^[A-Z0-9._/\-]+$", raw):
        return True
    return False


def title_case_preserve_codes(value, preserve_uppercase=True):
    return uppercase_text(value)


def uppercase_text(value):
    parts = re.split(r"(\s+|[/_\-().,]+)", to_text(value))
    result = []
    for part in parts:
        if not part:
            continue
        if re.match(r"^\s+$", part) or re.match(r"^[/_\-().,]+$", part):
            result.append(part)
            continue

        result.append(part.upper())

    return u"".join(result).strip()


def classify_view_name(name, term_sets):
    words = tokenize_words(name)
    if not words:
        return "unknown"

    if contains_vietnamese_diacritics(name):
        return "vi"

    vi_hits = 0
    en_hits = 0
    vi_terms = term_sets["vi"]
    en_terms = term_sets["en"]

    for word in words:
        normalized = normalize_phrase(word)
        if normalized in vi_terms:
            vi_hits += 1
        if normalized in en_terms:
            en_hits += 1

    if vi_hits > en_hits and vi_hits > 0:
        return "vi"
    if en_hits > 0:
        return "en"
    return "unknown"


def apply_level_patterns_vi_to_en(text):
    return re.sub(
        r"(?iu)\btầng\s+(\d+)\b",
        lambda match: u"{}FL".format(match.group(1)),
        to_text(text),
    )


def apply_level_patterns_en_to_vi(text):
    value = to_text(text)
    value = re.sub(r"(?iu)\b(\d+)\s*fl\b", lambda match: u"Tầng {}".format(match.group(1)), value)
    value = re.sub(r"(?iu)\b(?:floor|level)\s+(\d+)\b", lambda match: u"Tầng {}".format(match.group(1)), value)
    value = re.sub(r"(?iu)\b(\d+)(?:st|nd|rd|th)\s+floor\b", lambda match: u"Tầng {}".format(match.group(1)), value)
    return value


def standardize_english_output(text):
    value = to_text(text)
    value = re.sub(r"(?iu)\b(?:floor|level)\s+(\d+)\b", lambda match: u"{}FL".format(match.group(1)), value)
    value = re.sub(r"(?iu)\b(\d+)(?:st|nd|rd|th)\s+floor\b", lambda match: u"{}FL".format(match.group(1)), value)
    for source, target in EN_CANONICAL_RULES:
        pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(source))
        value = re.compile(pattern, re.IGNORECASE).sub(target, value)
    return normalize_spacing(value)


def standardize_vietnamese_output(text):
    value = to_text(text)
    value = apply_level_patterns_en_to_vi(value)
    value = re.sub(r"(?iu)\bcurrent\b", u"hiện trạng", value)
    for source, target in VI_CANONICAL_RULES:
        pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(source))
        value = re.compile(pattern, re.IGNORECASE).sub(target, value)
    return normalize_spacing(value)


def remove_phrase_once(text, phrase):
    pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(phrase))
    return re.compile(pattern, re.IGNORECASE).sub(u" ", text, count=1)


def extract_first_phrase(text, phrases):
    for phrase in phrases:
        pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(phrase))
        if re.search(pattern, text, re.IGNORECASE):
            return phrase
    return u""


def reorder_english_view_name(text, phrase_sets=None):
    value = normalize_spacing(standardize_english_output(text))
    phrase_sets = phrase_sets or {
        "en_status": EN_STATUS_TERMS,
        "en_view_types": EN_VIEW_TYPE_TERMS,
    }

    level_match = re.search(r"(?iu)\b\d+FL\b", value)
    level_part = level_match.group(0).upper() if level_match else u""
    if level_part:
        value = remove_phrase_once(value, level_part)

    status_part = extract_first_phrase(value, phrase_sets["en_status"])
    if status_part:
        value = remove_phrase_once(value, status_part)

    view_type_part = extract_first_phrase(value, phrase_sets["en_view_types"])
    if view_type_part:
        value = remove_phrase_once(value, view_type_part)

    remainder = normalize_spacing(value)
    parts = [part for part in [status_part, view_type_part, remainder, level_part] if part]
    if not parts:
        return normalize_spacing(text)
    return normalize_spacing(u" ".join(parts))


def reorder_vietnamese_view_name(text, phrase_sets=None):
    value = normalize_spacing(standardize_vietnamese_output(text))
    phrase_sets = phrase_sets or {
        "vi_status": VI_STATUS_TERMS,
        "vi_view_types": VI_VIEW_TYPE_TERMS,
    }

    level_match = re.search(r"(?iu)\bTầng\s+\d+\b", value)
    level_part = level_match.group(0) if level_match else u""
    if level_part:
        value = remove_phrase_once(value, level_part)

    status_part = extract_first_phrase(value, phrase_sets["vi_status"])
    if status_part:
        value = remove_phrase_once(value, status_part)

    view_type_part = extract_first_phrase(value, phrase_sets["vi_view_types"])
    if view_type_part:
        value = remove_phrase_once(value, view_type_part)

    remainder = normalize_spacing(value)
    parts = [part for part in [view_type_part, status_part, remainder, level_part] if part]
    if not parts:
        return normalize_spacing(text)
    return normalize_spacing(u" ".join(parts))


def build_reorder_phrase_sets(rules):
    en_status = list(EN_STATUS_TERMS)
    en_view_types = list(EN_VIEW_TYPE_TERMS)
    vi_status = list(VI_STATUS_TERMS)
    vi_view_types = list(VI_VIEW_TYPE_TERMS)
    default_vi_status_sources = set(normalize_phrase(item) for item in DEFAULT_VI_STATUS_SOURCE_PHRASES)
    default_vi_view_type_sources = set(normalize_phrase(item) for item in DEFAULT_VI_VIEW_TYPE_SOURCE_PHRASES)

    for rule in rules:
        source = to_text(rule.get("source"))
        target = to_text(rule.get("target"))
        if not rule.get("enabled") or not source or not target:
            continue

        normalized_source = normalize_phrase(source)
        if normalized_source in default_vi_status_sources:
            if target not in en_status:
                en_status.insert(0, target)
            if source not in vi_status:
                vi_status.insert(0, source)
        elif normalized_source in default_vi_view_type_sources:
            if target not in en_view_types:
                en_view_types.insert(0, target)
            if source not in vi_view_types:
                vi_view_types.insert(0, source)

    return {
        "en_status": sorted(en_status, key=len, reverse=True),
        "en_view_types": sorted(en_view_types, key=len, reverse=True),
        "vi_status": sorted(vi_status, key=len, reverse=True),
        "vi_view_types": sorted(vi_view_types, key=len, reverse=True),
    }


def apply_phrase_rules(text, rules):
    working = normalize_phrase(text)
    active_rules = [rule for rule in rules if rule.get("enabled") and rule.get("source") and rule.get("target")]

    for rule in sorted(active_rules, key=lambda item: len(item.get("source", "")), reverse=True):
        source_phrase = normalize_phrase(rule["source"])
        target_phrase = to_text(rule["target"])
        pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(source_phrase))
        working = re.compile(pattern, re.IGNORECASE).sub(target_phrase, working)

    return normalize_spacing(working)


def build_reverse_rules(rules):
    reversed_rules = []
    for rule in rules:
        if not rule.get("source") or not rule.get("target"):
            continue
        reversed_rules.append({
            "enabled": bool(rule.get("enabled", True)),
            "source": to_text(rule["target"]),
            "target": title_case_preserve_codes(rule["source"], preserve_uppercase=False),
        })

    reversed_rules.extend([
        {"enabled": True, "source": u"existing", "target": u"Hiện trạng"},
        {"enabled": True, "source": u"as built", "target": u"Hiện trạng"},
        {"enabled": True, "source": u"existing renovation", "target": u"Hiện trạng cải tạo"},
    ])
    return reversed_rules


def build_term_sets(rules):
    vi_terms = set()
    en_terms = set()

    for rule in rules:
        source = to_text(rule.get("source"))
        target = to_text(rule.get("target"))
        if not source or not target:
            continue
        vi_terms.update(normalize_phrase(source).split())
        en_terms.update(normalize_phrase(target).split())

    extra_vi = [
        "ban", "ve", "tong", "hop", "chung", "dien", "nuoc", "mai", "ham",
        "tret", "lung", "kien", "truc", "ket", "cau", "phong", "sanh",
        "hanh", "lang", "thang", "may", "bo", "chi", "tiet", "trien",
        "khai", "mat", "cat", "dung", "ky", "thuat", "hien", "trang",
        "cai", "tao", "pha", "do", "xay", "moi", "tang",
    ]
    extra_en = [
        "plan", "view", "sheet", "legend", "schedule", "drafting", "ceiling",
        "overall", "general", "layout", "location", "key", "unit", "tower",
        "podium", "typical", "enlarged", "dependent", "coordination", "master",
        "opening", "finishing", "annotation", "core", "scope", "control",
        "existing", "renovation", "demolition", "new", "build", "room",
        "section", "elevation", "floor", "level", "grid",
    ]

    vi_terms.update(extra_vi)
    en_terms.update(extra_en)
    return {"vi": vi_terms, "en": en_terms}


def find_spelling_issues(name, language, term_sets):
    words = tokenize_words(name)
    issues = []
    seen = set()

    if language == "vi":
        dictionary = sorted(term_sets["vi"])
    elif language == "en":
        dictionary = sorted(term_sets["en"])
    else:
        dictionary = sorted(term_sets["vi"].union(term_sets["en"]))

    for word in words:
        raw = to_text(word)
        normalized = normalize_phrase(raw)
        if not normalized or normalized in IGNORED_TOKENS or is_likely_identifier(raw):
            continue

        if language == "vi":
            valid = normalized in term_sets["vi"]
        elif language == "en":
            valid = normalized in term_sets["en"]
        else:
            valid = normalized in term_sets["vi"] or normalized in term_sets["en"]

        if valid or normalized in seen:
            continue

        seen.add(normalized)
        suggestions = difflib.get_close_matches(normalized, dictionary, 3, 0.72)
        issues.append({
            "word": raw,
            "suggestions": u", ".join(suggestions) if suggestions else u"-",
        })

    return issues


def summarize_typos(issues):
    if not issues:
        return u"-"
    return u"; ".join([u"{0} -> {1}".format(item["word"], item["suggestions"]) for item in issues])


def has_meaningful_unresolved_terms(issues):
    return len(issues) > 0


def format_language_label(language):
    if language == "vi":
        return u"Tiếng Việt"
    if language == "en":
        return u"Tiếng Anh"
    return u"Không rõ"


def protect_name_tokens(text):
    source = to_text(text)
    placeholders = {}

    def replacer(match):
        token = match.group(0)
        key = u"__TK{}__".format(len(placeholders))
        placeholders[key] = token
        return key

    pattern = r"\b(?:[A-Z]{2,}[A-Z0-9/_\-]*|\d+[A-Z]+|[A-Z]+\d+[A-Z0-9]*)\b"
    protected = re.sub(pattern, replacer, source)
    return protected, placeholders


def restore_name_tokens(text, placeholders):
    result = to_text(text)
    for key, token in placeholders.items():
        result = result.replace(key, token)
    return result


def get_expected_targets_from_vietnamese(source_text, rules):
    normalized_source = normalize_phrase(source_text)
    targets = []
    for rule in rules:
        if not rule.get("enabled"):
            continue
        source_phrase = normalize_phrase(rule.get("source"))
        target_phrase = to_text(rule.get("target"))
        if not source_phrase or not target_phrase:
            continue
        pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(source_phrase))
        if re.search(pattern, normalized_source, re.IGNORECASE):
            targets.append(target_phrase)
    return targets


def count_unresolved_source_words(source_text, candidate_text, term_sets):
    source_words = tokenize_words(source_text)
    candidate_words = set(normalize_phrase(word) for word in tokenize_words(candidate_text))
    unresolved = 0

    for word in source_words:
        normalized = normalize_phrase(word)
        if not normalized or normalized in IGNORED_TOKENS or is_likely_identifier(word):
            continue
        if normalized in candidate_words and normalized not in term_sets["en"]:
            unresolved += 1

    return unresolved


def score_vi_to_en_candidate(source_text, candidate_text, term_sets, rules):
    normalized_candidate = normalize_phrase(candidate_text)
    expected_targets = get_expected_targets_from_vietnamese(source_text, rules)
    matched_targets = 0
    for target in expected_targets:
        if normalize_phrase(target) in normalized_candidate:
            matched_targets += 1

    unresolved = count_unresolved_source_words(source_text, candidate_text, term_sets)
    english_hits = 0
    for word in tokenize_words(candidate_text):
        if normalize_phrase(word) in term_sets["en"]:
            english_hits += 1

    return (matched_targets, -unresolved, english_hits)


class PhraseRuleItem(object):
    def __init__(self, enabled=True, source=u"", target=u""):
        self.Enabled = bool(enabled)
        self.Source = to_text(source)
        self.Target = to_text(target)


class PreviewRow(object):
    def __init__(self, element, current_name, item_type, target_parameter_name):
        self.Apply = True
        self.Element = element
        self.ItemType = item_type
        self.TargetParameterName = target_parameter_name
        self.CurrentName = current_name
        self.Language = u""
        self.TypoSummary = u"-"
        self.ProposedEnglish = u""
        self.ProposedVietnamese = u""
        self.Method = u"Offline"
        self.Status = u"Chờ áp dụng"


class OllamaBridge(object):
    def __init__(self, worker_path, base_url, model_name):
        self.worker_path = worker_path
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.python_command = None
        self.probe_cache = None

    def _candidate_commands(self):
        custom = os.environ.get("OLLAMA_PYTHON_EXE")
        if custom:
            yield [custom]
        yield ["py", "-3"]
        yield ["python"]

    def _run_command(self, args):
        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
        stdout, stderr = process.communicate()
        out_text = stdout.decode("utf-8", "ignore") if hasattr(stdout, "decode") else to_text(stdout)
        err_text = stderr.decode("utf-8", "ignore") if hasattr(stderr, "decode") else to_text(stderr)
        return process.returncode, out_text, err_text

    def probe(self):
        if self.probe_cache is not None:
            return self.probe_cache

        if not os.path.exists(self.worker_path):
            self.probe_cache = {"available": False, "error": "missing_worker"}
            return self.probe_cache

        for command in self._candidate_commands():
            try:
                args = command + [
                    self.worker_path,
                    "--probe",
                    "--provider",
                    "ollama",
                    "--base-url",
                    self.base_url,
                    "--model",
                    self.model_name,
                ]
                code, stdout, stderr = self._run_command(args)
                if code != 0:
                    continue
                payload = json.loads(stdout)
                payload["available"] = bool(payload.get("available"))
                if payload["available"]:
                    self.python_command = list(command)
                self.probe_cache = payload
                return payload
            except Exception:
                continue

        self.probe_cache = {"available": False, "error": "probe_failed"}
        return self.probe_cache

    def translate_many(self, tasks):
        probe = self.probe()
        if not probe.get("available"):
            return {}

        fd_in, input_path = tempfile.mkstemp(suffix=".json")
        fd_out, output_path = tempfile.mkstemp(suffix=".json")
        os.close(fd_in)
        os.close(fd_out)

        try:
            with codecs.open(input_path, "w", "utf-8") as input_stream:
                json.dump({"tasks": tasks}, input_stream, ensure_ascii=False)

            args = list(self.python_command) + [
                self.worker_path,
                "--input",
                input_path,
                "--output",
                output_path,
                "--provider",
                "ollama",
                "--base-url",
                self.base_url,
                "--model",
                self.model_name,
            ]
            code, stdout, stderr = self._run_command(args)
            if code != 0:
                return {}

            with codecs.open(output_path, "r", "utf-8") as output_stream:
                payload = json.load(output_stream)

            results = {}
            for item in payload.get("results", []):
                results[item.get("id")] = item
            return results
        except Exception:
            return {}
        finally:
            for path in (input_path, output_path):
                try:
                    os.remove(path)
                except Exception:
                    pass


class TranslationEngine(object):
    def __init__(self, settings, rules, ollama_bridge):
        self.settings = clone_settings(settings)
        self.rules = clone_rules(rules)
        self.reverse_rules = build_reverse_rules(self.rules)
        self.term_sets = build_term_sets(self.rules)
        self.reorder_phrase_sets = build_reorder_phrase_sets(self.rules)
        self.ollama_bridge = ollama_bridge

    def translate_vi_offline(self, text):
        value = to_text(text)
        if self.settings.get("enable_level_code"):
            value = apply_level_patterns_vi_to_en(value)
        if self.settings.get("enable_glossary"):
            value = apply_phrase_rules(value, self.rules)
        value = reorder_english_view_name(value, self.reorder_phrase_sets)
        return title_case_preserve_codes(value, self.settings.get("preserve_uppercase", True))

    def translate_en_offline(self, text):
        value = to_text(text)
        if self.settings.get("enable_level_code"):
            value = apply_level_patterns_en_to_vi(value)
        if self.settings.get("enable_glossary"):
            value = apply_phrase_rules(value, self.reverse_rules)
        value = reorder_vietnamese_view_name(value, self.reorder_phrase_sets)
        return title_case_preserve_codes(value, False)

    def analyze_views(self, targets):
        rows = [
            PreviewRow(
                item["element"],
                item["name"],
                item["item_type"],
                item["target_parameter_name"],
            )
            for item in targets
        ]
        if not rows:
            return rows

        ollama_probe = self.ollama_bridge.probe() if self.settings.get("use_ollama") else {"available": False}
        ollama_tasks = []

        for index, row in enumerate(rows):
            language = classify_view_name(row.CurrentName, self.term_sets)
            row.Language = format_language_label(language)
            issues = find_spelling_issues(row.CurrentName, language, self.term_sets)
            row.TypoSummary = summarize_typos(issues)

            if language == "vi":
                row.ProposedEnglish = self.translate_vi_offline(row.CurrentName)
                row.ProposedVietnamese = title_case_preserve_codes(row.CurrentName, False)
                if ollama_probe.get("available") and has_meaningful_unresolved_terms(issues):
                    protected, placeholders = protect_name_tokens(row.CurrentName)
                    ollama_tasks.append({
                        "id": "vi_en_{}".format(index),
                        "source": "vi",
                        "target": "en",
                        "text": protected,
                        "placeholders": placeholders,
                    })
            elif language == "en":
                row.ProposedEnglish = title_case_preserve_codes(row.CurrentName, self.settings.get("preserve_uppercase", True))
                row.ProposedVietnamese = self.translate_en_offline(row.CurrentName)
                if ollama_probe.get("available") and has_meaningful_unresolved_terms(issues):
                    protected, placeholders = protect_name_tokens(row.CurrentName)
                    ollama_tasks.append({
                        "id": "en_vi_{}".format(index),
                        "source": "en",
                        "target": "vi",
                        "text": protected,
                        "placeholders": placeholders,
                    })
            else:
                row.Apply = False
                row.Status = u"Bỏ qua vì chưa nhận diện rõ ngôn ngữ"
                row.Method = u"Offline"

        learned_rules = []
        if ollama_tasks:
            ollama_results = self.ollama_bridge.translate_many([
                {
                    "id": task["id"],
                    "source": task["source"],
                    "target": task["target"],
                    "text": task["text"],
                    "context": "This is a Revit BIM {} name. Preserve abbreviations, codes, and floor markers like 1FL. Return only the translated name.".format(
                        row.ItemType.lower()
                    ),
                }
                for task in ollama_tasks
            ])

            for task in ollama_tasks:
                result = ollama_results.get(task["id"])
                if not result or not result.get("translated"):
                    continue

                row_index = int(task["id"].split("_")[-1])
                row = rows[row_index]
                restored = restore_name_tokens(result.get("translated"), task["placeholders"])

                if task["source"] == "vi":
                    online_candidate = title_case_preserve_codes(
                        reorder_english_view_name(restored, self.reorder_phrase_sets),
                        self.settings.get("preserve_uppercase", True),
                    )
                    offline_score = score_vi_to_en_candidate(
                        row.CurrentName,
                        row.ProposedEnglish,
                        self.term_sets,
                        self.rules,
                    )
                    online_score = score_vi_to_en_candidate(
                        row.CurrentName,
                        online_candidate,
                        self.term_sets,
                        self.rules,
                    )

                    if online_score > offline_score:
                        row.ProposedEnglish = online_candidate
                        row.Method = u"OLLAMA"
                        if self.settings.get("auto_learn_rules", True):
                            learned_rules.append((row.CurrentName, row.ProposedEnglish))
                    else:
                        row.Method = u"Offline"
                else:
                    row.ProposedVietnamese = title_case_preserve_codes(
                        reorder_vietnamese_view_name(restored, self.reorder_phrase_sets),
                        False,
                    )
                    row.Method = u"OLLAMA"

        return rows, learned_rules


def get_selected_name_targets():
    elements = []
    seen_ids = set()

    for element_id in revit.get_selection().element_ids:
        element = revit.doc.GetElement(element_id)
        if element_id.IntegerValue in seen_ids:
            continue
        if isinstance(element, DB.ViewSheet):
            elements.append({
                "element": element,
                "name": to_text(element.Name),
                "item_type": u"SHEET",
                "target_parameter_name": SHEET_PARAMETER_NAME,
            })
            seen_ids.add(element_id.IntegerValue)
            continue
        if not isinstance(element, DB.View):
            continue
        if getattr(element, "IsTemplate", False):
            continue
        seen_ids.add(element_id.IntegerValue)
        elements.append({
            "element": element,
            "name": to_text(element.Name),
            "item_type": u"VIEW",
            "target_parameter_name": VIEW_PARAMETER_NAME,
        })

    return elements


def set_parameter_if_possible(element, parameter_name, value):
    parameter = element.LookupParameter(parameter_name)
    if not parameter:
        return False, u"Không tìm thấy parameter"
    if parameter.IsReadOnly:
        return False, u"Parameter chỉ đọc"
    if parameter.StorageType != DB.StorageType.String:
        return False, u"Parameter không phải kiểu text"

    parameter.Set(to_text(value))
    return True, u""


def build_summary(rows):
    total = len(rows)
    ready = len([row for row in rows if row.Apply])
    typo_rows = len([row for row in rows if row.TypoSummary != u"-"])
    ollama_rows = len([row for row in rows if row.Method == u"OLLAMA"])
    return u"Tổng: {0} view | Có thể áp dụng: {1} | Có nghi ngờ chính tả: {2} | Dùng Ollama: {3}".format(
        total, ready, typo_rows, ollama_rows
    )


class RulesWindow(forms.WPFWindow):
    def __init__(self, xaml_path, settings, rules):
        forms.WPFWindow.__init__(self, xaml_path)
        self.saved = False
        self.settings = clone_settings(settings)
        self.rule_items = [PhraseRuleItem(rule.get("enabled"), rule.get("source"), rule.get("target")) for rule in rules]

        self.chkGlossary.IsChecked = self.settings.get("enable_glossary", True)
        self.chkLevelCode.IsChecked = self.settings.get("enable_level_code", True)
        self.chkPreserveUpper.IsChecked = self.settings.get("preserve_uppercase", True)
        self.chkArgos.IsChecked = self.settings.get("use_ollama", True)
        self.chkRenameVI.IsChecked = self.settings.get("rename_vietnamese_views", True)
        self.chkWriteVN.IsChecked = self.settings.get("write_vietnamese_parameter", True)
        self.rulesDataGrid.ItemsSource = self.rule_items

        self.btnAddRule.Click += self.add_rule
        self.btnRemoveRule.Click += self.remove_rule
        self.btnSave.Click += self.save_rules
        self.btnCancel.Click += self.cancel_rules

    def add_rule(self, sender, args):
        self.rule_items.append(PhraseRuleItem(True, u"", u""))
        self.rulesDataGrid.Items.Refresh()

    def remove_rule(self, sender, args):
        selected_item = self.rulesDataGrid.SelectedItem
        if selected_item and selected_item in self.rule_items:
            self.rule_items.remove(selected_item)
            self.rulesDataGrid.Items.Refresh()

    def save_rules(self, sender, args):
        self.settings["enable_glossary"] = bool(self.chkGlossary.IsChecked)
        self.settings["enable_level_code"] = bool(self.chkLevelCode.IsChecked)
        self.settings["preserve_uppercase"] = bool(self.chkPreserveUpper.IsChecked)
        self.settings["use_ollama"] = bool(self.chkArgos.IsChecked)
        self.settings["rename_vietnamese_views"] = bool(self.chkRenameVI.IsChecked)
        self.settings["write_vietnamese_parameter"] = bool(self.chkWriteVN.IsChecked)

        cleaned_rules = []
        for item in self.rule_items:
            source = normalize_spacing(item.Source)
            target = normalize_spacing(item.Target)
            if not source and not target:
                continue
            cleaned_rules.append({
                "enabled": bool(item.Enabled),
                "source": source,
                "target": target,
            })

        self.rule_items = [PhraseRuleItem(rule["enabled"], rule["source"], rule["target"]) for rule in cleaned_rules]
        self.saved = True
        self.Close()

    def cancel_rules(self, sender, args):
        self.Close()


class PreviewWindow(forms.WPFWindow):
    def __init__(self, xaml_path, rules_xaml_path, views, settings, rules):
        forms.WPFWindow.__init__(self, xaml_path)
        self.rules_xaml_path = rules_xaml_path
        self.views = views
        self.settings = clone_settings(settings)
        self.rules = clone_rules(rules)
        self.ollama_bridge = OllamaBridge(TRANSLATOR_WORKER, OLLAMA_URL, OLLAMA_MODEL)
        self.preview_rows = []
        self.applied = False

        self.btnRefresh.Click += self.refresh_analysis
        self.btnRules.Click += self.open_rules
        self.btnApply.Click += self.apply_changes
        self.btnClose.Click += self.close_window

        self.run_analysis()

    def build_engine(self):
        return TranslationEngine(self.settings, self.rules, self.ollama_bridge)

    def run_analysis(self):
        engine = self.build_engine()
        self.preview_rows, learned_rules = engine.analyze_views(self.views)
        learned_changed = False
        for source_text, target_text in learned_rules:
            if upsert_exact_rule(self.rules, source_text, target_text):
                learned_changed = True
        if learned_changed:
            save_rules_to_file(self.rules)
            engine = self.build_engine()
            self.preview_rows, _ = engine.analyze_views(self.views)
        self.previewGrid.ItemsSource = self.preview_rows
        self.previewGrid.Items.Refresh()
        self.txtSummary.Text = build_summary(self.preview_rows)

        probe = self.ollama_bridge.probe() if self.settings.get("use_ollama") else {"available": False}
        if probe.get("available"):
            self.txtArgos.Text = u"Ollama: sẵn sàng ({})".format(probe.get("model") or OLLAMA_MODEL)
        elif self.settings.get("use_ollama"):
            if probe.get("error") == "missing_model":
                self.txtArgos.Text = u"Ollama: thiếu model {}, đang fallback offline".format(OLLAMA_MODEL)
            else:
                self.txtArgos.Text = u"Ollama: chưa sẵn sàng, đang fallback offline"
        else:
            self.txtArgos.Text = u"Ollama: đang tắt trong rule"

    def refresh_analysis(self, sender=None, args=None):
        self.run_analysis()

    def open_rules(self, sender, args):
        rules_window = RulesWindow(self.rules_xaml_path, self.settings, self.rules)
        rules_window.ShowDialog()
        if not rules_window.saved:
            return

        self.settings = clone_settings(rules_window.settings)
        self.rules = [
            {"enabled": item.Enabled, "source": item.Source, "target": item.Target}
            for item in rules_window.rule_items
        ]
        save_rules_to_file(self.rules)
        self.run_analysis()

    def apply_changes(self, sender, args):
        selected_rows = [row for row in self.preview_rows if row.Apply]
        if not selected_rows:
            forms.alert(u"Chưa có dòng nào được chọn để áp dụng.", title=u"View Name Check")
            return

        for row in selected_rows:
            row.ProposedEnglish = uppercase_text(normalize_spacing(row.ProposedEnglish))
            row.ProposedVietnamese = uppercase_text(normalize_spacing(row.ProposedVietnamese))

        rename_count = 0
        parameter_count = 0

        if self.settings.get("rename_vietnamese_views", True):
            with revit.Transaction(u"Rename Selected Vietnamese Views"):
                for row in selected_rows:
                    if row.Language != u"Tiếng Việt":
                        continue
                    if not row.ProposedEnglish or row.ProposedEnglish == row.CurrentName:
                        continue
                    try:
                        row.Element.Name = row.ProposedEnglish
                        rename_count += 1
                    except Exception as ex:
                        row.Status = u"Lỗi đổi tên: {}".format(to_text(ex))

        if self.settings.get("write_vietnamese_parameter", True):
            with revit.Transaction(u"Update Vietnamese Name Parameter"):
                for row in selected_rows:
                    if not row.ProposedVietnamese:
                        continue
                    try:
                        success, message = set_parameter_if_possible(row.Element, row.TargetParameterName, row.ProposedVietnamese)
                        if success:
                            parameter_count += 1
                        else:
                            row.Status = message
                    except Exception as ex:
                        row.Status = u"Lỗi ghi parameter: {}".format(to_text(ex))

        self.applied = True
        forms.alert(
            u"Đã áp dụng xong.\nĐổi tên view/sheet: {}\nGhi parameter: {}".format(rename_count, parameter_count),
            title=u"View Name Check",
        )
        self.Close()

    def close_window(self, sender, args):
        self.Close()


def main():
    selected_targets = get_selected_name_targets()
    if not selected_targets:
        forms.alert(
            u"Vui lòng chọn ít nhất một View hoặc Sheet trước khi chạy tool.",
            title=u"View Name Check",
            exitscript=True,
        )

    preview_window = PreviewWindow(MAIN_XAML, RULES_XAML, selected_targets, DEFAULT_SETTINGS, load_rules_from_file())
    preview_window.ShowDialog()


if __name__ == "__main__":
    main()
