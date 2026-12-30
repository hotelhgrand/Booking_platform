from collections import OrderedDict, deque
import http.client
import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_RATE_LIMIT_MAX_BUCKETS = 20000
DEFAULT_RATE_LIMIT_SWEEP_INTERVAL = 128
DEFAULT_RATE_LIMIT_MAX_EVENTS_PER_BUCKET = 1000
DEFAULT_UPSTASH_TIMEOUT_SECONDS = 3.0


class RateLimiterError(RuntimeError):
    """Raised when rate-limiter configuration or state evaluation cannot guarantee safety."""


class _BucketState:
    __slots__ = ("timestamps", "expires_at")

    def __init__(self, expires_at: float) -> None:
        self.timestamps: deque[float] = deque()
        self.expires_at: float = expires_at


class InMemorySlidingWindowLimiter:
    """Thread-safe bounded sliding-window rate limiter stored per Flask application instance.

    Note: This limiter is intentionally single-process and stores state in Python memory.
    Single-process deployments (such as one Waitress process) are supported directly;
    multi-worker or multi-instance deployments require a shared rate-limit backend
    (for example Redis) to share counters across worker processes.
    """

    def __init__(
        self,
        *,
        max_buckets: int = DEFAULT_RATE_LIMIT_MAX_BUCKETS,
        sweep_interval_ops: int = DEFAULT_RATE_LIMIT_SWEEP_INTERVAL,
        max_events_per_bucket: int = DEFAULT_RATE_LIMIT_MAX_EVENTS_PER_BUCKET,
    ) -> None:
        if isinstance(max_buckets, bool) or not isinstance(max_buckets, int) or max_buckets < 1:
            raise RateLimiterError("max_buckets must be a positive integer.")
        if (
            isinstance(sweep_interval_ops, bool)
            or not isinstance(sweep_interval_ops, int)
            or sweep_interval_ops < 1
        ):
            raise RateLimiterError("sweep_interval_ops must be a positive integer.")
        if (
            isinstance(max_events_per_bucket, bool)
            or not isinstance(max_events_per_bucket, int)
            or max_events_per_bucket < 1
        ):
            raise RateLimiterError("max_events_per_bucket must be a positive integer.")

        self._lock = threading.Lock()
        self._max_buckets = max_buckets
        self._sweep_interval_ops = sweep_interval_ops
        self._max_events_per_bucket = max_events_per_bucket
        self._op_count = 0
        self._events: OrderedDict[str, _BucketState] = OrderedDict()

    @property
    def max_buckets(self) -> int:
        return self._max_buckets

    def bucket_count(self) -> int:
        """Return the current number of tracked buckets."""
        with self._lock:
            return len(self._events)

    def _prune_locked(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _validate_keys_locked(self, keys: list[tuple[str, int, int]]) -> None:
        if not isinstance(keys, list):
            raise RateLimiterError("Rate-limit keys must be provided as a list.")
        for item in keys:
            if not isinstance(item, tuple) or len(item) != 3:
                raise RateLimiterError("Each rate-limit bucket must be a 3-tuple.")
            key, max_requests, window_seconds = item
            if not isinstance(key, str) or not key.strip():
                raise RateLimiterError("Rate-limit bucket key must be a non-empty string.")
            if (
                isinstance(max_requests, bool)
                or not isinstance(max_requests, int)
                or max_requests < 1
            ):
                raise RateLimiterError("Rate-limit max_requests must be a positive integer.")
            if (
                isinstance(window_seconds, bool)
                or not isinstance(window_seconds, int)
                or window_seconds < 1
            ):
                raise RateLimiterError("Rate-limit window_seconds must be a positive integer.")

    def _sweep_expired_locked(self, now: float) -> int:
        expired_keys = [
            key
            for key, state in self._events.items()
            if state.expires_at <= now or not state.timestamps
        ]
        for key in expired_keys:
            self._events.pop(key, None)
        return len(expired_keys)

    def _maybe_sweep_locked(self, now: float) -> None:
        self._op_count += 1
        if self._op_count >= self._sweep_interval_ops:
            self._op_count = 0
            self._sweep_expired_locked(now)

    def _check_capacity_locked(self, keys: list[tuple[str, int, int]], now: float) -> int:
        missing_new_keys = sum(1 for key, _m, _w in keys if key not in self._events)
        if missing_new_keys == 0:
            return 0
        if len(self._events) + missing_new_keys <= self._max_buckets:
            return 0

        self._sweep_expired_locked(now)
        if len(self._events) + missing_new_keys <= self._max_buckets:
            return 0

        soonest_expiry = min(
            (state.expires_at for state in self._events.values()),
            default=now + 1.0,
        )
        return max(1, int(math.ceil(soonest_expiry - now)))

    def _evaluate_locked(
        self,
        keys: list[tuple[str, int, int]],
        now: float,
    ) -> int:
        """Prune expired entries and return worst retry-after seconds (>0 if blocked)."""
        worst_retry_after = 0
        for key, max_requests, window_seconds in keys:
            state = self._events.get(key)
            if state is None:
                continue
            cutoff = now - window_seconds
            self._prune_locked(state.timestamps, cutoff)
            if not state.timestamps:
                self._events.pop(key, None)
                continue
            self._events.move_to_end(key)
            if len(state.timestamps) >= max_requests:
                oldest = state.timestamps[0]
                retry_after = max(1, int(math.ceil((oldest + window_seconds) - now)))
                if retry_after > worst_retry_after:
                    worst_retry_after = retry_after
        return worst_retry_after

    def _record_locked(
        self,
        keys: list[tuple[str, int, int]],
        now: float,
    ) -> None:
        for key, max_requests, window_seconds in keys:
            target_expiry = now + window_seconds
            state = self._events.get(key)
            if state is None:
                state = _BucketState(target_expiry)
                self._events[key] = state
            else:
                if target_expiry > state.expires_at:
                    state.expires_at = target_expiry
                self._events.move_to_end(key)

            self._prune_locked(state.timestamps, now - window_seconds)
            cap = max(max_requests, min(self._max_events_per_bucket, max_requests))
            cap = min(cap, self._max_events_per_bucket)
            while len(state.timestamps) >= cap:
                state.timestamps.popleft()
            state.timestamps.append(now)

    def sweep_expired(self, *, now_monotonic: float | None = None) -> int:
        """Remove all expired buckets and return the count of removed keys."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        with self._lock:
            return self._sweep_expired_locked(now)

    def is_allowed(
        self,
        keys: list[tuple[str, int, int]],
        *,
        now_monotonic: float | None = None,
    ) -> tuple[bool, int]:
        """Check whether all buckets are currently below their limits without recording."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        with self._lock:
            self._validate_keys_locked(keys)
            self._maybe_sweep_locked(now)
            worst_retry_after = self._evaluate_locked(keys, now)
            if worst_retry_after > 0:
                return False, worst_retry_after
            capacity_retry = self._check_capacity_locked(keys, now)
            if capacity_retry > 0:
                return False, capacity_retry
            return True, 0

    def record(
        self,
        keys: list[tuple[str, int, int]],
        *,
        now_monotonic: float | None = None,
    ) -> None:
        """Record an event hit across the provided rate-limit buckets."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        with self._lock:
            self._validate_keys_locked(keys)
            self._maybe_sweep_locked(now)
            capacity_retry = self._check_capacity_locked(keys, now)
            if capacity_retry > 0:
                raise RateLimiterError("Rate-limiter storage capacity exceeded.")
            self._record_locked(keys, now)

    def clear(self, bucket_keys: list[str]) -> None:
        """Clear specific rate-limit bucket keys (for example after successful login)."""
        with self._lock:
            for key in bucket_keys:
                self._events.pop(key, None)

    def check_and_record(
        self,
        keys: list[tuple[str, int, int]],
        *,
        now_monotonic: float | None = None,
    ) -> tuple[bool, int]:
        """Atomically evaluate and record hits across one or more rate-limit buckets.

        Each entry in ``keys`` is ``(bucket_key, max_requests, window_seconds)``.
        Returns ``(allowed, retry_after_seconds)``. If any bucket exceeds its limit
        or bounded storage is saturated, no buckets are incremented.
        """
        now = time.monotonic() if now_monotonic is None else now_monotonic
        with self._lock:
            self._validate_keys_locked(keys)
            self._maybe_sweep_locked(now)
            worst_retry_after = self._evaluate_locked(keys, now)
            if worst_retry_after > 0:
                return False, worst_retry_after
            capacity_retry = self._check_capacity_locked(keys, now)
            if capacity_retry > 0:
                return False, capacity_retry

            self._record_locked(keys, now)
            return True, 0

    def reset(self) -> None:
        """Clear all recorded rate-limit windows."""
        with self._lock:
            self._events.clear()
            self._op_count = 0


_UPSTASH_CHECK_AND_RECORD_LUA = """
local now_ms = tonumber(ARGV[1])
local record_hit = tonumber(ARGV[2])
local member = ARGV[3]
local count = ( #ARGV - 3 ) / 3
local worst_retry = 0

for i = 0, count - 1 do
  local key = KEYS[i + 1]
  local max_req = tonumber(ARGV[4 + i * 3])
  local win_sec = tonumber(ARGV[5 + i * 3])
  local cutoff_ms = now_ms - (win_sec * 1000)
  redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff_ms)
  local cur = redis.call('ZCARD', key)
  if cur >= max_req then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    if #oldest >= 2 then
      local retry = math.ceil(((tonumber(oldest[2]) + win_sec * 1000) - now_ms) / 1000)
      if retry < 1 then retry = 1 end
      if retry > worst_retry then worst_retry = retry end
    else
      if 1 > worst_retry then worst_retry = 1 end
    end
  end
end

if worst_retry > 0 then
  return {0, worst_retry}
end

if record_hit == 1 then
  for i = 0, count - 1 do
    local key = KEYS[i + 1]
    local win_sec = tonumber(ARGV[5 + i * 3])
    redis.call('ZADD', key, now_ms, member)
    redis.call('PEXPIRE', key, win_sec * 1000)
  end
end

return {1, 0}
"""


class UpstashRedisSlidingWindowLimiter:
    """Shared distributed sliding-window rate limiter backed by Upstash Redis REST API.

    Uses pure Python stdlib urllib (zero extra dependencies) and executes an atomic Lua
    script via Upstash's REST API so counters stay consistent across serverless instances.
    """

    def __init__(
        self,
        *,
        rest_url: str,
        rest_token: str,
        key_prefix: str = "hhg:rl:",
        timeout_seconds: float = DEFAULT_UPSTASH_TIMEOUT_SECONDS,
        urlopen_fn=None,
    ) -> None:
        cleaned_url = (rest_url or "").strip().rstrip("/")
        cleaned_token = (rest_token or "").strip()
        if not cleaned_url or not cleaned_token:
            raise RateLimiterError("Upstash Redis REST URL and token are required.")
        self._rest_url = cleaned_url
        self._rest_token = cleaned_token
        self._key_prefix = key_prefix
        self._timeout = float(timeout_seconds) if timeout_seconds and timeout_seconds > 0 else DEFAULT_UPSTASH_TIMEOUT_SECONDS
        self._urlopen = urlopen_fn
        self._parsed_url = urllib.parse.urlsplit(cleaned_url)
        self._conn_local = threading.local()

    def _get_or_create_conn(self) -> http.client.HTTPConnection:
        conn = getattr(self._conn_local, "conn", None)
        if conn is not None:
            return conn
        host = self._parsed_url.hostname or ""
        port = self._parsed_url.port
        if self._parsed_url.scheme == "https":
            conn = http.client.HTTPSConnection(host, port=port, timeout=self._timeout)
        else:
            conn = http.client.HTTPConnection(host, port=port, timeout=self._timeout)
        self._conn_local.conn = conn
        return conn

    def _close_conn(self) -> None:
        conn = getattr(self._conn_local, "conn", None)
        self._conn_local.conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _execute_command(self, command: list):
        payload_bytes = json.dumps(command).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._rest_token}",
            "Content-Type": "application/json",
        }
        if self._urlopen is not None:
            req = urllib.request.Request(
                self._rest_url,
                data=payload_bytes,
                method="POST",
                headers=headers,
            )
            try:
                with self._urlopen(req, timeout=self._timeout) as resp:
                    raw = resp.read().decode("utf-8")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise RateLimiterError(f"Upstash Redis request failed: {exc}") from exc
        else:
            path = self._parsed_url.path or "/"
            if self._parsed_url.query:
                path = f"{path}?{self._parsed_url.query}"
            headers["Connection"] = "keep-alive"
            raw = None
            for attempt in range(2):
                had_cached = getattr(self._conn_local, "conn", None) is not None
                conn = self._get_or_create_conn()
                try:
                    conn.request("POST", path, body=payload_bytes, headers=headers)
                    resp = conn.getresponse()
                    raw_bytes = resp.read()
                    if resp.status >= 400:
                        self._close_conn()
                        raise RateLimiterError(f"Upstash Redis returned HTTP {resp.status}.")
                    raw = raw_bytes.decode("utf-8")
                    break
                except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError) as exc:
                    self._close_conn()
                    if had_cached and attempt == 0:
                        continue
                    raise RateLimiterError(f"Upstash Redis request failed: {exc}") from exc
                except (http.client.HTTPException, TimeoutError, OSError) as exc:
                    self._close_conn()
                    raise RateLimiterError(f"Upstash Redis request failed: {exc}") from exc
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise RateLimiterError("Upstash Redis returned invalid JSON.") from exc
        if isinstance(parsed, dict) and parsed.get("error"):
            raise RateLimiterError(f"Upstash Redis error: {parsed.get('error')}")
        return parsed.get("result") if isinstance(parsed, dict) else parsed

    def _run_lua(self, keys: list[tuple[str, int, int]], *, record_hit: bool) -> tuple[bool, int]:
        if not isinstance(keys, list) or not keys:
            return True, 0
        now_ms = int(time.time() * 1000)
        member = f"{now_ms}-{time.monotonic_ns()}"
        redis_keys = [f"{self._key_prefix}{k}" for k, _m, _w in keys]
        args: list[str] = [str(now_ms), "1" if record_hit else "0", member]
        for _k, max_requests, window_seconds in keys:
            if (
                isinstance(max_requests, bool)
                or not isinstance(max_requests, int)
                or max_requests < 1
                or isinstance(window_seconds, bool)
                or not isinstance(window_seconds, int)
                or window_seconds < 1
            ):
                raise RateLimiterError("Rate-limit bucket values must be positive integers.")
            args.extend([str(max_requests), str(window_seconds), "0"])

        cmd = ["EVAL", _UPSTASH_CHECK_AND_RECORD_LUA, str(len(redis_keys)), *redis_keys, *args]
        result = self._execute_command(cmd)
        if not isinstance(result, list) or len(result) != 2:
            raise RateLimiterError("Unexpected Upstash Redis rate-limiter response.")
        allowed = int(result[0]) == 1
        retry_after = int(result[1])
        return allowed, max(0, retry_after)

    def is_allowed(self, keys: list[tuple[str, int, int]], *, now_monotonic=None) -> tuple[bool, int]:
        return self._run_lua(keys, record_hit=False)

    def record(self, keys: list[tuple[str, int, int]], *, now_monotonic=None) -> None:
        self._run_lua(keys, record_hit=True)

    def check_and_record(
        self,
        keys: list[tuple[str, int, int]],
        *,
        now_monotonic=None,
    ) -> tuple[bool, int]:
        return self._run_lua(keys, record_hit=True)

    def clear(self, bucket_keys: list[str]) -> None:
        if not bucket_keys:
            return
        prefixed = [f"{self._key_prefix}{k}" for k in bucket_keys if k]
        if prefixed:
            self._execute_command(["DEL", *prefixed])

    def reset(self) -> None:
        # Never flush a shared Redis database from application code.
        return None
