"""In-process request counters. Never collect request paths, headers, bodies or identifiers."""
from collections import Counter, deque
import json
from math import ceil
from threading import Lock
from time import perf_counter
from .owner_api import validate_json


class ServiceHealth:
    def __init__(self):
        self.lock = Lock()
        self.totals = Counter()
        self.samples = deque(maxlen=2048)
        self.started = perf_counter()

    def observe(self, status, elapsed):
        with self.lock:
            self.totals[int(status)//100] += 1
            self.samples.append(elapsed*1000)

    def summary(self):
        with self.lock:
            times = sorted(self.samples)
            def percentile(q):
                return round(times[ceil(q*len(times))-1],2) if times else None
            return dict(requests=sum(self.totals.values()),clientErrors=self.totals[4],
                        serverErrors=self.totals[5],samples=len(times),p50ms=percentile(.5),
                        p95ms=percentile(.95),uptimeSeconds=int(perf_counter()-self.started))


LOCAL = ServiceHealth()
ROOMS = ServiceHealth()


class MeasuredHTTP:
    def handle_one_request(self):
        self._request_start = perf_counter()
        super().handle_one_request()

    def send_response(self, code, message=None):
        if code >= 200 and getattr(self,"_request_start",None) is not None:
            self.metrics.observe(code,perf_counter()-self._request_start)
            self._request_start = None
        super().send_response(code,message)


def unique(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def decode_object(raw):
    try:
        obj = json.loads(raw,object_pairs_hook=unique)
    except (json.JSONDecodeError,UnicodeError,RecursionError):
        raise ValueError("Malformed JSON request.") from None
    if not isinstance(obj,dict):
        raise ValueError("Expected a JSON object.")
    validate_json(obj)
    return obj


def error_payload(code, message):
    category = {400:"invalid_request",401:"authentication_required",403:"permission_denied",
                404:"not_found",409:"conflict",413:"too_large",429:"rate_limited",
                503:"unavailable"}.get(code,"internal_error" if code>=500 else "request_failed")
    return {"error":message,"code":category,"retryable":code in (429,502,503,504)}
