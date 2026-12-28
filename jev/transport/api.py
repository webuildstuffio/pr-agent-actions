#!/usr/bin/env python3
"""The two HTTP clients: Jev Decisions API and GitHub REST.

Thin urllib wrappers, JSON in and out. The Jev call retries
with backoff and raises JevError; the caller abstains on
failure. GitHub calls raise GhError.
Python 3 standard library only."""

import json
import math
import os
import time
import urllib.error
import urllib.request


JEV_URL = "https://openrouter.ai/api/alpha/decisions"
JEV_MODEL = os.environ.get("JEV_MODEL", "typesafe/jev-1.14")


class JevError(Exception):
    pass


KEY_MISSING_MESSAGE = "OPENROUTER_API_KEY is not set"


def classify_jev_error(error):
    """The terminal-error class for a failed Jev call (v2.7.1).

    "key-missing" is the one class the code already distinguishes
    exactly: the API key was not set or empty, raised before any
    request is attempted. Every other terminal JevError is a
    provider or transport failure after retries and classifies
    as "model-unavailable". None when there is no error."""
    if error is None:
        return None
    if KEY_MISSING_MESSAGE in str(error):
        return "key-missing"
    return "model-unavailable"


JEV_ATTEMPTS = 3  # total attempts per call (v2.2.0 retry)
JEV_TIMEOUT = 20  # seconds per attempt (was: one 90s try)
JEV_BACKOFF = 2.0  # base seconds; doubles per retry


def _call_jev_once(state, api_key, questions, timeout):
    """A single Decisions API attempt. Raises JevError on any
    HTTP, network, or malformed-response failure."""
    payload = {"model": JEV_MODEL, "state": state, "questions": questions}
    req = urllib.request.Request(
        JEV_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "jev-tag/1.0",
        },
        method="POST",
    )
    try:
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected -- req targets the hardcoded https JEV_URL constant; only the JSON payload varies
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as exc:
        raise JevError(f"Jev HTTP {exc.code}")
    except Exception as exc:
        raise JevError(f"Jev call failed: {exc}")
    if not isinstance(data.get("answers"), dict):
        raise JevError("Jev response has no answers object")
    validate_answers(data["answers"], questions)
    return data


def _finite_number(value):
    """A real JSON number: not a bool, not NaN, not Infinity
    (Python's json parser accepts both by default)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def validate_answers(answers, questions):
    """Fail closed on a malformed Decisions answer (issue 13).

    Every answer present is checked against its question's
    shape: a noul carries a finite probability in [0, 1], a
    score a finite number in [0, 5] (every sheet's criteria top
    out at 5), a choice a string plus, when present, a
    probabilities object whose values are finite and in
    [0, 1]. Any violation raises JevError, so the run follows
    the abstain path instead of deciding on corrupt scores:
    the router now acts on these numbers with more authority.
    An answer absent for an asked question stays the graceful
    path it has always been (decide() records it unanswered);
    an answer present but missing its value key is malformed."""
    for key, answer in answers.items():
        spec = (questions or {}).get(key)
        if spec is None:
            continue  # not a question we asked; decide() ignores it
        if not isinstance(answer, dict):
            raise JevError(f"Jev answer {key}: not an object")
        kind = spec.get("type")
        if kind == "noul":
            value = answer.get("noul")
            if not _finite_number(value) or not 0.0 <= float(value) <= 1.0:
                raise JevError(f"Jev answer {key}: noul missing or out of range")
        elif kind == "score":
            value = answer.get("score")
            if not _finite_number(value) or not 0.0 <= float(value) <= 5.0:
                raise JevError(f"Jev answer {key}: score missing or out of range")
        elif kind == "choice":
            choice = answer.get("choice")
            if choice is not None and not isinstance(choice, str):
                raise JevError(f"Jev answer {key}: choice is not a string")
            probs = answer.get("probabilities")
            if probs is not None:
                if not isinstance(probs, dict):
                    raise JevError(f"Jev answer {key}: probabilities not an object")
                for name, p in probs.items():
                    if not _finite_number(p) or not 0.0 <= float(p) <= 1.0:
                        raise JevError(
                            f"Jev answer {key}: probability for {name} out of range"
                        )


def call_jev(
    state,
    api_key,
    questions,
    attempts=JEV_ATTEMPTS,
    timeout=JEV_TIMEOUT,
    _sleep=None,
    _once=None,
):
    """One Decisions API request, retried with backoff (v2.2.0).

    The pre-2.2.0 single 90s attempt degraded 12.3% of runs in the
    audit window and every degraded run applied a wrong fallback
    set. Retries are bounded (3 attempts at ~20s), so the worst
    case inside the Qodo job is about a minute, not 4.5 minutes of
    naive 90s retries. Raises JevError after the last attempt; the
    caller then ABSTAINS (see decide())."""
    if not api_key:
        raise JevError(KEY_MISSING_MESSAGE)
    sleep = _sleep if _sleep is not None else time.sleep
    once = _once if _once is not None else _call_jev_once
    last = None
    for i in range(max(1, attempts)):
        try:
            return once(state, api_key, questions, timeout)
        except JevError as exc:
            last = exc
            if i + 1 < max(1, attempts):
                sleep(JEV_BACKOFF * (2**i))
    raise last


GH_FETCH_ATTEMPTS = 3  # total attempts for a critical list fetch (v2.7.2)
GH_FETCH_BACKOFF = 1.0  # base seconds; doubles per retry


def get_all_with_retry(
    gh, path, attempts=GH_FETCH_ATTEMPTS, backoff=GH_FETCH_BACKOFF, _sleep=None
):
    """gh.get_all with bounded retries (v2.7.2).

    The PR comment history is on the apply path's critical path:
    vetoes, both Codex dedupe scans and the marker all read it,
    and a single transient failure used to abort the whole apply
    (issue 53: no sticky, no labels, no Codex invocation, and the
    job still concluded success). Three attempts at a 1s doubling
    backoff ride out a blip for about 3 extra seconds worst case.
    Raises GhError after the last attempt; the caller treats that
    as an abort and surfaces it."""
    sleep = _sleep if _sleep is not None else time.sleep
    last = None
    for i in range(max(1, attempts)):
        try:
            return gh.get_all(path)
        except GhError as exc:
            last = exc
            if i + 1 < max(1, attempts):
                sleep(backoff * (2**i))
    raise last


# GitHub REST client: the other half of this module.
# Both clients are thin urllib wrappers with JSON in and
# out, so they share one file.


GH_API = "https://api.github.com"


class GhError(Exception):
    pass


class Gh:
    """Minimal GitHub REST client: get/post/patch with JSON."""

    def __init__(self, token):
        self.token = token

    def call(self, method, path, body=None, ok_missing=False):
        """One API call; returns decoded JSON (or raw text)."""
        url = path if path.startswith("http") else GH_API + path
        data = None
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "jev-tag/1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected -- req targets the hardcoded https GH_API constant; only the API path suffix varies
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8", "ignore")
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as exc:
            if ok_missing and exc.code == 404:
                return None
            raise GhError(f"{method} {path} -> HTTP {exc.code}")
        except Exception as exc:  # network, timeout, JSON
            raise GhError(f"{method} {path} -> {exc}")

    def get_all(self, path, limit_pages=30):
        """GET a list endpoint, following ?page= pagination. The cap
        matches the GitHub API's own ceilings (e.g. 3,000 files per
        PR); callers that care check for a full-cap result."""
        out = []
        sep = "&" if "?" in path else "?"
        for page in range(1, limit_pages + 1):
            chunk = self.call("GET", f"{path}{sep}per_page=100&page={page}")
            if not isinstance(chunk, list):
                break
            out.extend(chunk)
            if len(chunk) < 100:
                break
        return out
