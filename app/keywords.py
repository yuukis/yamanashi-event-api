import hashlib
import os
import re
from itertools import islice
import yaml

dirname = os.path.dirname(__file__)
DEFAULT_KEYWORDS_FILE = os.path.join(dirname, "keywords.yaml")

TITLE_SCORE = 5
CATCH_SCORE = 3
HASH_TAG_SCORE = 3
GROUP_SCORE = 4
DESCRIPTION_SCORE = 1
DESCRIPTION_MAX_MATCHES = 3
MAX_KEYWORDS = 5
# Far more than there are events; an entry takes a few hundred bytes.
MEMO_MAX_ENTRIES = 10_000

HTML_TAG_PATTERN = re.compile(r"<[^>]+>")

# Characters that re.IGNORECASE equates with an ASCII letter although
# str.lower() doesn't turn them into it.
CASE_VARIANTS = str.maketrans({"\u0130": "i", "\u0131": "i", "\u017f": "s"})


def strip_tags(html: str) -> str:
    # No tag ends after the last ">". Without this limit, every unclosed "<"
    # makes the pattern scan the rest of the text, which takes seconds for a
    # description with many of them.
    end = html.rfind(">") + 1
    return HTML_TAG_PATTERN.sub(" ", html[:end]) + html[end:]


def fold(text: str) -> str:
    return text.translate(CASE_VARIANTS).lower()


def required_literal(pattern: str) -> str:
    """The longest string that fold(text) contains whenever `pattern`
    matches text, or "" if none could be determined."""
    try:
        # Undocumented, hence the fallback: without a literal, extraction is
        # only slower.
        items = list(re._parser.parse(pattern, re.IGNORECASE))
        literal = re._constants.LITERAL
    except (AttributeError, TypeError):
        return ""

    runs = [""]
    for op, value in items:
        char = chr(value) if op is literal else ""
        # Other alphabets have more case variants than fold() handles.
        if char and (char.isascii() or char.lower() == char.upper()):
            runs[-1] += char.lower()
        else:
            runs.append("")
    return max(runs, key=len)


class KeywordExtractor:
    def __init__(self, keywords_file=DEFAULT_KEYWORDS_FILE):
        with open(keywords_file, "r", encoding="utf-8") as yml:
            config = yaml.safe_load(yml)

        self.rules = []
        self.aliases = {}
        for item in config.get("keywords", []):
            aliases = item.get("aliases", [])
            if aliases:
                self.aliases[item["keyword"]] = aliases
            # Count each pattern once, even if a spelling was already listed.
            expressions = dict.fromkeys(item["patterns"] +
                                        [re.escape(a) for a in aliases])
            patterns = [(required_literal(pattern),
                         re.compile(pattern, re.IGNORECASE))
                        for pattern in expressions]
            self.rules.append((item["keyword"], patterns))
        self._memo = {}

    def extract(self, event, max_keywords=MAX_KEYWORDS):
        title = event.title or ""
        catch = event.catch or ""
        hash_tag = event.hash_tag or ""
        group = f"{event.group_key or ''} {event.group_name or ''}"
        description = getattr(event, "description", None) or ""
        return self._extract_memoized(
            (title, catch, hash_tag, group, description), max_keywords)

    def extract_from_group(self, group, max_keywords=MAX_KEYWORDS):
        """Uses only what the group says about itself, not its events."""
        # Archives and config.yaml may hold numbers, e.g. an unquoted name.
        # One such group must not make every request for groups fail.
        texts = tuple("" if text is None else str(text)
                      for text in (group.title, group.sub_title, None,
                                   group.key, group.description))
        return self._extract_memoized(texts, max_keywords)

    def _extract_memoized(self, texts, max_keywords):
        # Keyed by a digest, so that the memo doesn't keep the texts alive.
        key = hashlib.blake2b(repr((texts, max_keywords)).encode(),
                              digest_size=16).digest()
        keywords = self._memo.get(key)
        if keywords is None:
            keywords = self._extract(*texts, max_keywords)
            if len(self._memo) >= MEMO_MAX_ENTRIES:
                self._memo.clear()
            self._memo[key] = keywords
        return list(keywords)

    def _extract(self, title, catch, hash_tag, group, description,
                 max_keywords):
        description = strip_tags(description)
        # Searching for a plain string is many times faster than running a
        # regular expression, and rules out nearly all of them.
        folded = fold("\n".join((title, catch, hash_tag, group, description)))

        scores = {}
        for keyword, patterns in self.rules:
            score = 0
            for literal, pattern in patterns:
                if literal not in folded:
                    continue
                if pattern.search(title):
                    score += TITLE_SCORE
                if pattern.search(catch):
                    score += CATCH_SCORE
                if pattern.search(hash_tag):
                    score += HASH_TAG_SCORE
                if pattern.search(group):
                    score += GROUP_SCORE
                matches = islice(pattern.finditer(description),
                                 DESCRIPTION_MAX_MATCHES)
                score += sum(1 for _ in matches) * DESCRIPTION_SCORE
            if score > 0:
                scores[keyword] = score

        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return tuple(keyword for keyword, _ in ranked[:max_keywords])
