"""Shared scaffolding for the Jev test suites (issue #18).

One home for the pieces both test files used to redefine per
suite: the PASS/FAIL check harness, the Layer 1 plain/critical
fixtures, the base PR bundle and answers builders, and the
recording Gh fakes. Suites compose these with their own extras;
the regression corpus cases in test_regressions.py keep their
own local fixtures on purpose (they encode judged failures).
"""

import json

from transport.api import GhError


class Checker:
    """PASS/FAIL harness: check() records, finish() reports."""

    def __init__(self):
        self.ok = True

    def check(self, name, cond):
        print(("PASS " if cond else "FAIL ") + name)
        self.ok = self.ok and bool(cond)

    def finish(self, tag):
        print(tag + " " + ("OK" if self.ok else "FAILED"))
        return 0 if self.ok else 1


def make_plain(hard=False, security_hard=False):
    """A fresh no-hit Layer 1 result. hard adds the "hard" flag
    (v2-era suites), security_hard adds "security_hard" too."""
    plain = {"hits": [], "any": False, "critical": False, "categories": []}
    if hard or security_hard:
        plain["hard"] = False
    if security_hard:
        plain["security_hard"] = False
    return plain


def make_crit():
    """A fresh critical-hit Layer 1 result."""
    return {"hits": [], "any": True, "critical": True, "categories": []}


def base_bundle(**over):
    b = {
        "repo": "webuildstuffio/x",
        "pr_number": 3,
        "pr_title": "t",
        "pr_body": "",
        "pr_author": "a",
        "pr_labels": [],
        "files": [],
        "issue": None,
        "tier": "flagship",
        "readme": "",
        "agents": "",
        "repo_labels": None,
    }
    b.update(over)
    return b


def base_answers(extra=None, **over):
    a = {
        "security_related": {"type": "noul", "noul": 0.1},
        "blast_radius": {"type": "score", "score": 1.0},
        "change_type": {
            "type": "choice",
            "choice": "feature",
            "probabilities": {"feature": 0.9},
        },
        "priority": {
            "type": "choice",
            "choice": "P2",
            "probabilities": {"P2": 0.8},
        },
    }
    if extra:
        a.update(extra)
    a.update(over)
    return {"answers": a}


class FakeGh:
    """Minimal Gh stand-in: no comments, label POSTs can be made to
    fail, comment POSTs are captured."""

    def __init__(self, fail_labels=False):
        self.fail_labels = fail_labels
        self.posts = []

    def get_all(self, path):
        return []

    def call(self, method, path, body=None, ok_missing=False):
        if path.endswith("/labels"):
            if self.fail_labels:
                raise GhError("boom")
            return {}
        if path.endswith("/comments"):
            self.posts.append(body)
            return {}
        return {}


class FakeGh2:
    """Gh stand-in with a preset comment history; records label posts
    per issue number and comment posts."""

    def __init__(self, comments=None, fail_comments=False):
        self.comments = comments or []
        self.fail_comments = fail_comments
        self.label_posts = {}
        self.comment_posts = []

    def get_all(self, path):
        if self.fail_comments:
            raise GhError("boom")
        return self.comments

    def call(self, method, path, body=None, ok_missing=False):
        if path.endswith("/labels"):
            num = int(path.split("/")[-2])
            self.label_posts[num] = body["labels"]
            return {}
        if path.endswith("/comments"):
            self.comment_posts.append(body)
            return {}
        return {}


class FlakyGh:
    """Gh stand-in whose get_all raises GhError a set number of
    times before returning preset comments (v2.7.2 retry tests);
    records label posts per issue number and comment posts like
    FakeGh2."""

    def __init__(self, comments=None, fail_times=0):
        self.comments = comments or []
        self.fail_times = fail_times
        self.get_all_calls = 0
        self.label_posts = {}
        self.comment_posts = []

    def get_all(self, path):
        self.get_all_calls += 1
        if self.get_all_calls <= self.fail_times:
            raise GhError("boom")
        return self.comments

    def call(self, method, path, body=None, ok_missing=False):
        if path.endswith("/labels"):
            num = int(path.split("/")[-2])
            self.label_posts[num] = body["labels"]
            return {}
        if path.endswith("/comments"):
            self.comment_posts.append(body)
            return {}
        return {}


def marker_comment(state):
    return {
        "id": 424242,
        "user": {"login": "github-actions[bot]"},
        "body": "<!-- jev-tag:v1 " + json.dumps(state) + " --> x",
    }


class RecGh:
    """Recording Gh stand-in: captures every call so tests can see
    WHICH client (workflow token vs mention PAT) made it."""

    def __init__(self, comments=None):
        self.comments = comments or []
        self.calls = []

    def get_all(self, path):
        return self.comments

    def call(self, method, path, body=None, ok_missing=False):
        self.calls.append((method, path, body))
        return {}

    def sticky_writes(self):
        return [
            c
            for c in self.calls
            if c[0] == "PATCH" or (c[0] == "POST" and c[1].endswith("/comments"))
        ]

    def label_writes(self):
        return [c for c in self.calls if c[1].endswith("/labels")]
