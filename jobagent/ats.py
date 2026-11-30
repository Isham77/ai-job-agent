"""ATS-style keyword match: what share of the technical keywords in a job description
also appear in the resume (roughly what keyword-based ATS filters and recruiter searches check)."""
import re

# canonical keyword -> extra spellings that count as the same skill
VOCAB = {
    "java": [], "spring boot": ["springboot"], "spring": [], "spring security": [], "hibernate": [],
    "jpa": ["spring data jpa"], "python": [], "django": [], "fastapi": [], "flask": [], "c#": [],
    ".net": ["dotnet", "asp.net", ".net core"], "javascript": ["js"], "typescript": ["ts"], "react": ["reactjs", "react.js"],
    "redux": [], "vue": ["vuejs", "vue.js"], "angular": [], "node": ["node.js", "nodejs"], "sql": [],
    "mysql": [], "postgresql": ["postgres"], "mongodb": ["mongo"], "redis": [], "rest api": ["restful", "rest apis", "rest"],
    "microservices": ["microservice"], "docker": [], "kubernetes": ["k8s"], "aws": [], "azure": [], "gcp": [],
    "git": ["github", "gitlab"], "ci/cd": ["cicd", "continuous integration"], "kafka": [], "rabbitmq": [],
    "oop": ["object-oriented", "object oriented"], "data structures": ["dsa"], "algorithms": [],
    "junit": [], "unit testing": ["unit test", "unit tests"], "agile": ["scrum"], "html": [], "css": [],
    "linux": [], "authentication": ["oauth", "jwt"], "design patterns": [], "solid": [], "payments": ["payment"],
    "system design": [], "api": [],
}


def _has(text, word):
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def _present(text, key):
    return _has(text, key) or any(_has(text, a) for a in VOCAB[key])


def jd_keywords(jd):
    t = (jd or "").lower()
    return [k for k in VOCAB if _present(t, k)]


def ats_match(resume_text, jd_text):
    """Returns (percent 0-100 or None, matched keywords, missing keywords)."""
    wanted = jd_keywords(jd_text)
    if len(wanted) < 3:
        return None, [], []
    r = (resume_text or "").lower()
    matched = [k for k in wanted if _present(r, k)]
    missing = [k for k in wanted if k not in matched]
    return round(100 * len(matched) / len(wanted)), matched, missing


def added_skills(before_text, after_text, allowed_text=""):
    """Tech keywords that appear in the new resume but not in the old resume or the career facts."""
    b, a, ok = before_text.lower(), after_text.lower(), allowed_text.lower()
    return [k for k in VOCAB if _present(a, k) and not _present(b, k) and not _present(ok, k)]
