import base64
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
import secrets
import smtplib
import socket
import ssl
import threading

from flask import current_app, has_app_context
from sqlalchemy.exc import SQLAlchemyError

from app.auth.validators import validate_email
from app.extensions import db
from app.models import SmtpSettingsRecord
from app.models.base import ensure_utc, format_utc_iso, utcnow

_SMTP_LOCK = threading.Lock()
_SECURITY_MODES = ("starttls", "ssl", "none")
_SAFE_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,253}[A-Za-z0-9]?$")
DEFAULT_FROM_NAME = "HotelHGrand"
DEFAULT_SUGGESTED_FROM_EMAIL = "contact@hotelhgrand.in"
_ENC_PREFIX = "v1$"
_ENC_V2_PREFIX = "v2$"
_PBKDF2_ITERATIONS_V1 = 1000
_PBKDF2_ITERATIONS_V2 = 600_000
_ALLOWED_PROD_SMTP_PORTS = frozenset({25, 465, 587, 2525})
_BLOCKED_SMTP_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})


class EmailDeliveryNotConfiguredError(RuntimeError):
    """Raised when no SMTP or configured email delivery provider is available."""


class EmailDeliveryFailedError(RuntimeError):
    """Raised when an external email delivery provider fails to deliver a message."""


class SmtpConfigurationValidationError(ValueError):
    """Raised when supplied SMTP configuration settings are invalid."""


def _derive_smtp_keys(purpose_salt: bytes, *, iterations: int = _PBKDF2_ITERATIONS_V2) -> tuple[bytes, bytes]:
    raw_secret = (
        current_app.config.get("SMTP_ENCRYPTION_KEY")
        or current_app.config.get("SECRET_KEY")
    )
    if not raw_secret or not str(raw_secret).strip():
        raise RuntimeError(
            "SMTP_ENCRYPTION_KEY or SECRET_KEY must be configured to encrypt or decrypt SMTP credentials."
        )
    secret = str(raw_secret)
    master = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), purpose_salt, iterations, dklen=64)
    return master[:32], master[32:]


def encrypt_smtp_secret(plaintext: str) -> str | None:
    """Encrypt an SMTP credential using PBKDF2-SHA256 (600k iterations) stream cipher + HMAC (v2$)."""
    if not plaintext:
        return None
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_smtp_keys(b"hotelhgrand-smtp-enc-v2", iterations=_PBKDF2_ITERATIONS_V2)
    raw = plaintext.encode("utf-8")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(raw):
        block = hmac.new(
            enc_key,
            nonce + counter.to_bytes(4, "big"),
            hashlib.sha256,
        ).digest()
        keystream.extend(block)
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(raw, keystream[: len(raw)]))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")
    return f"{_ENC_V2_PREFIX}{token}"


def decrypt_smtp_secret(stored_value: str | None) -> str:
    """Decrypt a stored SMTP password (supports v2$ 600k-iter and legacy v1$ 1k-iter formats)."""
    if not stored_value:
        return ""
    if stored_value.startswith(_ENC_V2_PREFIX):
        prefix = _ENC_V2_PREFIX
        salt = b"hotelhgrand-smtp-enc-v2"
        iterations = _PBKDF2_ITERATIONS_V2
    elif stored_value.startswith(_ENC_PREFIX):
        prefix = _ENC_PREFIX
        salt = b"hotelhgrand-smtp-enc-v1"
        iterations = _PBKDF2_ITERATIONS_V1
    else:
        return ""
    try:
        raw = base64.urlsafe_b64decode(stored_value[len(prefix) :].encode("ascii"))
    except Exception:
        return ""
    if len(raw) < 48:
        return ""
    nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
    enc_key, mac_key = _derive_smtp_keys(salt, iterations=iterations)
    expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        return ""
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(cipher):
        block = hmac.new(
            enc_key,
            nonce + counter.to_bytes(4, "big"),
            hashlib.sha256,
        ).digest()
        keystream.extend(block)
        counter += 1
    plain = bytes(a ^ b for a, b in zip(cipher, keystream[: len(cipher)]))
    return plain.decode("utf-8", errors="ignore")


def _resolve_smtp_settings_file() -> Path | None:
    """Resolve persistent file-backed SMTP config path when configured or non-testing."""
    explicit = current_app.config.get("SMTP_SETTINGS_PATH")
    if explicit:
        return Path(str(explicit))
    if current_app.config.get("TESTING"):
        return None
    if os.getenv("VERCEL") or os.getenv("SERVERLESS"):
        return None
    return Path(current_app.instance_path) / "config" / "smtp_settings.json"


def _load_db_smtp_record() -> SmtpSettingsRecord | None:
    if not has_app_context():
        return None
    try:
        return db.session.execute(
            db.select(SmtpSettingsRecord).order_by(SmtpSettingsRecord.id.asc()).limit(1)
        ).scalar_one_or_none()
    except SQLAlchemyError:
        db.session.rollback()
        return None


def _load_saved_smtp_overrides() -> dict | None:
    cfg_path = _resolve_smtp_settings_file()
    if current_app.config.get("SMTP_SETTINGS_PATH") and cfg_path is not None and cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, ValueError):
            pass

    db_row = _load_db_smtp_record()
    if db_row is not None:
        return {
            "host": db_row.host,
            "port": db_row.port,
            "security_mode": db_row.security_mode,
            "use_ssl": db_row.security_mode == "ssl",
            "use_tls": db_row.security_mode == "starttls",
            "from_name": db_row.from_name or DEFAULT_FROM_NAME,
            "from_email": db_row.from_email,
            "username": db_row.username or "",
            "password": decrypt_smtp_secret(db_row.encrypted_password),
            "last_tested_at": format_utc_iso(db_row.last_tested_at),
            "last_test_status": db_row.last_test_status,
            "last_test_error": db_row.last_test_error,
            "updated_at": format_utc_iso(db_row.updated_at),
        }

    if cfg_path is not None and cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else None
        except (OSError, ValueError):
            return None
    return None


def _resolve_security_mode(use_ssl: bool, use_tls: bool) -> str:
    if use_ssl:
        return "ssl"
    if use_tls:
        return "starttls"
    return "none"


def _get_smtp_settings() -> dict:
    env_host = (current_app.config.get("SMTP_HOST") or "").strip()
    env_from_email = (current_app.config.get("SMTP_FROM_EMAIL") or "").strip()
    env_from_name = (current_app.config.get("SMTP_FROM_NAME") or DEFAULT_FROM_NAME).strip() or DEFAULT_FROM_NAME
    env_username = (current_app.config.get("SMTP_USERNAME") or "").strip()
    env_password = current_app.config.get("SMTP_PASSWORD") or ""
    env_use_ssl = bool(current_app.config.get("SMTP_USE_SSL", False))
    env_use_tls = bool(current_app.config.get("SMTP_USE_TLS", True))
    try:
        env_port = int(current_app.config.get("SMTP_PORT", 587))
    except (TypeError, ValueError):
        env_port = 587

    saved = _load_saved_smtp_overrides()
    if saved:
        host = str(saved.get("host") or "").strip()
        from_email = str(saved.get("from_email") or "").strip()
        from_name = str(saved.get("from_name") or env_from_name or DEFAULT_FROM_NAME).strip() or DEFAULT_FROM_NAME
        username = str(saved.get("username") or "").strip()
        password = str(saved.get("password") or "")
        use_ssl = bool(saved.get("use_ssl", False))
        use_tls = False if use_ssl else bool(saved.get("use_tls", True))
        try:
            port = int(saved.get("port", 587))
        except (TypeError, ValueError):
            port = 587
        source = "owner_settings"
        updated_at = saved.get("updated_at")
        last_tested_at = saved.get("last_tested_at")
        last_test_status = saved.get("last_test_status") or "untested"
        last_test_error = saved.get("last_test_error")
        last_test_recipient = saved.get("last_test_recipient")
    else:
        host = env_host
        from_email = env_from_email
        from_name = env_from_name
        username = env_username
        password = env_password
        use_ssl = env_use_ssl
        use_tls = False if env_use_ssl else env_use_tls
        port = env_port
        source = "environment" if (env_host and env_from_email) else "unconfigured"
        updated_at = None
        last_tested_at = None
        last_test_status = "untested"
        last_test_error = None
        last_test_recipient = None

    return {
        "host": host,
        "port": port,
        "from_name": from_name,
        "from_email": from_email,
        "username": username,
        "password": password,
        "use_ssl": use_ssl,
        "use_tls": use_tls,
        "security_mode": _resolve_security_mode(use_ssl, use_tls),
        "source": source,
        "updated_at": updated_at,
        "last_tested_at": last_tested_at,
        "last_test_status": last_test_status,
        "last_test_error": last_test_error,
        "last_test_recipient": last_test_recipient,
    }


def get_safe_smtp_status() -> dict:
    """Return non-secret SMTP settings summary for Owner UI (never exposes passwords)."""
    cfg = _get_smtp_settings()
    custom_handler = callable(current_app.config.get("EMAIL_DELIVERY_HANDLER"))
    smtp_ready = bool(cfg["host"] and cfg["from_email"])
    return {
        "configured": bool(custom_handler or smtp_ready),
        "smtp_configured": smtp_ready,
        "source": "custom_handler" if (custom_handler and not smtp_ready) else cfg["source"],
        "host": cfg["host"],
        "port": cfg["port"],
        "security_mode": cfg["security_mode"],
        "use_ssl": cfg["use_ssl"],
        "use_tls": cfg["use_tls"],
        "from_name": cfg["from_name"],
        "from_email": cfg["from_email"],
        "suggested_from_email": DEFAULT_SUGGESTED_FROM_EMAIL,
        "username": cfg["username"],
        "password_configured": bool(cfg["password"]),
        "last_tested_at": cfg["last_tested_at"],
        "last_test_status": cfg["last_test_status"],
        "last_test_error": cfg["last_test_error"],
        "last_test_recipient": cfg["last_test_recipient"],
        "updated_at": cfg["updated_at"],
    }


def validate_and_save_smtp_settings(payload: dict, *, actor_user_id: int | None = None) -> dict:
    """Validate Owner-supplied SMTP settings, persist encrypted credentials in DB/config, and reload."""
    if not isinstance(payload, dict):
        raise SmtpConfigurationValidationError("SMTP payload must be a JSON object.")

    raw_host = payload.get("host")
    if not isinstance(raw_host, str) or not raw_host.strip():
        raise SmtpConfigurationValidationError("SMTP host is required.")
    host = raw_host.strip()
    if any(ch in host for ch in ("\r", "\n", "\x00")) or not _SAFE_HOSTNAME_RE.fullmatch(host):
        raise SmtpConfigurationValidationError("SMTP host must be a valid hostname or IP address.")

    # SSRF defense: block loopback, link-local, metadata, and private IPs for owner-supplied SMTP hosts.
    lowered_host = host.lower().rstrip(".")
    if lowered_host in _BLOCKED_SMTP_HOSTNAMES or lowered_host.endswith(".internal") or lowered_host.endswith(".local"):
        raise SmtpConfigurationValidationError("SMTP host cannot target loopback or internal hostnames.")
    try:
        parsed_ip = ipaddress.ip_address(lowered_host)
    except ValueError:
        parsed_ip = None
    if parsed_ip is not None and (
        parsed_ip.is_private
        or parsed_ip.is_loopback
        or parsed_ip.is_link_local
        or parsed_ip.is_multicast
        or parsed_ip.is_reserved
        or parsed_ip.is_unspecified
    ):
        raise SmtpConfigurationValidationError("SMTP host cannot target private, loopback, or reserved IP addresses.")

    is_production = str(current_app.config.get("APP_ENV", "")).strip().lower() == "production"
    if parsed_ip is None and not current_app.config.get("TESTING") and is_production:
        try:
            addr_infos = socket.getaddrinfo(lowered_host, None, proto=socket.IPPROTO_TCP)
        except OSError:
            addr_infos = []
        for info in addr_infos:
            resolved_str = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(resolved_str)
            except ValueError:
                continue
            if (
                resolved_ip.is_private
                or resolved_ip.is_loopback
                or resolved_ip.is_link_local
                or resolved_ip.is_multicast
                or resolved_ip.is_reserved
                or resolved_ip.is_unspecified
            ):
                raise SmtpConfigurationValidationError(
                    "SMTP host resolves to a restricted private or internal IP address."
                )

    raw_port = payload.get("port", 587)
    if isinstance(raw_port, bool):
        raise SmtpConfigurationValidationError("SMTP port must be an integer between 1 and 65535.")
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise SmtpConfigurationValidationError(
            "SMTP port must be an integer between 1 and 65535."
        ) from exc
    if port < 1 or port > 65535:
        raise SmtpConfigurationValidationError("SMTP port must be between 1 and 65535.")
    if is_production and port not in _ALLOWED_PROD_SMTP_PORTS:
        raise SmtpConfigurationValidationError(
            "In production, SMTP port must be one of: 25, 465, 587, 2525."
        )

    raw_mode = payload.get("security_mode")
    if raw_mode is not None:
        if not isinstance(raw_mode, str) or raw_mode.strip().lower() not in _SECURITY_MODES:
            raise SmtpConfigurationValidationError(
                "security_mode must be 'starttls', 'ssl', or 'none'."
            )
        security_mode = raw_mode.strip().lower()
        use_ssl = security_mode == "ssl"
        use_tls = security_mode == "starttls"
    else:
        use_ssl = bool(payload.get("use_ssl", False))
        use_tls = bool(payload.get("use_tls", True))
        if use_ssl and use_tls:
            raise SmtpConfigurationValidationError(
                "SMTP SSL and STARTTLS cannot both be enabled simultaneously."
            )
        security_mode = _resolve_security_mode(use_ssl, use_tls)
    if is_production and security_mode == "none":
        raise SmtpConfigurationValidationError(
            "Unencrypted SMTP (security_mode='none') is disabled in production. Use 'starttls' or 'ssl'."
        )

    raw_from_name = payload.get("from_name", DEFAULT_FROM_NAME)
    if raw_from_name is None:
        from_name = DEFAULT_FROM_NAME
    elif isinstance(raw_from_name, str):
        from_name = raw_from_name.strip() or DEFAULT_FROM_NAME
        if any(ch in from_name for ch in ("\r", "\n", "\x00")) or len(from_name) > 120:
            raise SmtpConfigurationValidationError("Sender display name contains invalid characters or exceeds 120 chars.")
    else:
        raise SmtpConfigurationValidationError("Sender display name must be a string.")

    from_email, from_err = validate_email(payload.get("from_email"))
    if from_err or not from_email:
        raise SmtpConfigurationValidationError(from_err or "Valid From email address is required.")

    raw_username = payload.get("username")
    if raw_username is None:
        username = ""
    elif isinstance(raw_username, str):
        username = raw_username.strip()
        if any(ch in username for ch in ("\r", "\n", "\x00")) or len(username) > 255:
            raise SmtpConfigurationValidationError("SMTP username contains invalid characters or exceeds 255 chars.")
    else:
        raise SmtpConfigurationValidationError("SMTP username must be a string.")

    current_cfg = _get_smtp_settings()
    clear_password = bool(payload.get("clear_password", False))
    raw_password = payload.get("password")
    if raw_password is not None and not isinstance(raw_password, str):
        raise SmtpConfigurationValidationError("SMTP password must be a string.")

    if clear_password:
        password = ""
    elif isinstance(raw_password, str) and raw_password != "":
        if any(ch in raw_password for ch in ("\r", "\n", "\x00")):
            raise SmtpConfigurationValidationError("SMTP password contains invalid control characters.")
        password = raw_password
    else:
        password = current_cfg["password"] or ""

    if username and not password:
        raise SmtpConfigurationValidationError(
            "An SMTP password or app password is required when an SMTP username is configured."
        )

    now_utc = utcnow()
    now_iso = ensure_utc(now_utc).isoformat()
    record = {
        "host": host,
        "port": port,
        "security_mode": security_mode,
        "use_ssl": use_ssl,
        "use_tls": use_tls,
        "from_name": from_name,
        "from_email": from_email,
        "username": username,
        "password": password,
        "last_tested_at": None,
        "last_test_status": "untested",
        "last_test_error": None,
        "last_test_recipient": None,
        "updated_at": now_iso,
        "updated_by_user_id": actor_user_id,
    }

    with _SMTP_LOCK:
        # Persist encrypted copy in database when table exists
        if has_app_context():
            try:
                db_row = _load_db_smtp_record()
                if db_row is None:
                    db_row = SmtpSettingsRecord(
                        host=host,
                        port=port,
                        security_mode=security_mode,
                        from_name=from_name,
                        from_email=from_email,
                        username=username or "",
                        encrypted_password=encrypt_smtp_secret(password),
                        last_test_status="untested",
                        updated_by_user_id=actor_user_id,
                    )
                    db.session.add(db_row)
                else:
                    db_row.host = host
                    db_row.port = port
                    db_row.security_mode = security_mode
                    db_row.from_name = from_name
                    db_row.from_email = from_email
                    db_row.username = username or ""
                    db_row.encrypted_password = encrypt_smtp_secret(password)
                    db_row.last_test_status = "untested"
                    db_row.last_test_error = None
                    db_row.last_tested_at = None
                    db_row.updated_by_user_id = actor_user_id
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()

        cfg_path = _resolve_smtp_settings_file()
        if cfg_path is not None:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = cfg_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, cfg_path)
            try:
                os.chmod(cfg_path, 0o600)
            except OSError:
                pass

        # Reload live Flask app.config values immediately
        current_app.config["SMTP_HOST"] = host
        current_app.config["SMTP_PORT"] = port
        current_app.config["SMTP_FROM_NAME"] = from_name
        current_app.config["SMTP_FROM_EMAIL"] = from_email
        current_app.config["SMTP_USERNAME"] = username
        current_app.config["SMTP_PASSWORD"] = password
        current_app.config["SMTP_USE_SSL"] = use_ssl
        current_app.config["SMTP_USE_TLS"] = use_tls

    return get_safe_smtp_status()


def _record_smtp_test_outcome(*, status: str, recipient_email: str | None, error_message: str | None = None) -> None:
    now_utc = utcnow()
    with _SMTP_LOCK:
        if has_app_context():
            try:
                db_row = _load_db_smtp_record()
                if db_row is not None:
                    db_row.last_tested_at = now_utc
                    db_row.last_test_status = status
                    db_row.last_test_error = error_message[:300] if error_message else None
                    db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()

        cfg_path = _resolve_smtp_settings_file()
        if cfg_path is not None and cfg_path.is_file():
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    raw["last_tested_at"] = ensure_utc(now_utc).isoformat()
                    raw["last_test_status"] = status
                    raw["last_test_error"] = error_message[:500] if error_message else None
                    raw["last_test_recipient"] = recipient_email
                    tmp_path = cfg_path.with_suffix(".tmp")
                    tmp_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
                    os.replace(tmp_path, cfg_path)
            except (OSError, ValueError):
                pass


def is_email_delivery_configured() -> bool:
    """Return True only when an email delivery handler or SMTP transport is configured."""
    if callable(current_app.config.get("EMAIL_DELIVERY_HANDLER")):
        return True
    smtp_cfg = _get_smtp_settings()
    return bool(smtp_cfg["host"] and smtp_cfg["from_email"])


def _deliver_smtp_message(msg: EmailMessage, smtp_cfg: dict) -> None:
    tls_context = ssl.create_default_context()
    try:
        if smtp_cfg["use_ssl"]:
            with smtplib.SMTP_SSL(
                smtp_cfg["host"],
                smtp_cfg["port"],
                timeout=10,
                context=tls_context,
            ) as client:
                client.ehlo()
                if smtp_cfg["username"]:
                    client.login(smtp_cfg["username"], smtp_cfg["password"])
                client.send_message(msg)
        else:
            with smtplib.SMTP(smtp_cfg["host"], smtp_cfg["port"], timeout=10) as client:
                client.ehlo()
                if smtp_cfg["use_tls"]:
                    client.starttls(context=tls_context)
                    client.ehlo()
                if smtp_cfg["username"]:
                    client.login(smtp_cfg["username"], smtp_cfg["password"])
                client.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailDeliveryFailedError(
            "SMTP authentication failed. Verify the SMTP username and app password."
        ) from exc
    except ssl.SSLError as exc:
        raise EmailDeliveryFailedError(
            "TLS/SSL handshake failed. Confirm SSL (port 465) vs STARTTLS (port 587) matches the SMTP server."
        ) from exc
    except (smtplib.SMTPConnectError, socket.gaierror, TimeoutError) as exc:
        raise EmailDeliveryFailedError(
            "Could not connect to the SMTP server. Verify SMTP host, port, and network connectivity."
        ) from exc
    except smtplib.SMTPSenderRefused as exc:
        raise EmailDeliveryFailedError(
            "SMTP server rejected the configured From email address."
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailDeliveryFailedError(
            "SMTP server rejected the recipient email address."
        ) from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailDeliveryFailedError(
            "SMTP server failed to deliver the email message."
        ) from exc


def send_transactional_email(
    *,
    to_email: str,
    subject: str,
    body: str,
    token: str | None = None,
) -> None:
    """Deliver a single transactional email via configured handler or SMTP."""
    if not is_email_delivery_configured():
        raise EmailDeliveryNotConfiguredError(
            "Email delivery is not configured on this server. Configure SMTP settings in Owner Account Settings first."
        )

    custom_handler = current_app.config.get("EMAIL_DELIVERY_HANDLER")
    if callable(custom_handler):
        try:
            custom_handler(
                to_email=to_email,
                subject=subject,
                body=body,
                token=token,
            )
            return
        except Exception as exc:
            raise EmailDeliveryFailedError("Configured email provider failed to send email.") from exc

    smtp_cfg = _get_smtp_settings()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((smtp_cfg["from_name"], smtp_cfg["from_email"]))
    msg["To"] = to_email
    msg.set_content(body)
    _deliver_smtp_message(msg, smtp_cfg)


def send_owner_email_verification(
    *,
    to_email: str,
    owner_name: str,
    verification_token: str,
    expires_minutes: int,
    verification_url: str | None = None,
) -> None:
    """Send an Owner email-change verification token and link via the configured provider."""
    if not is_email_delivery_configured():
        raise EmailDeliveryNotConfiguredError(
            "Email verification delivery is not configured on this server. "
            "Configure SMTP settings in Owner Account Settings before changing your login email."
        )

    resolved_url = verification_url
    if not resolved_url:
        frontend_base = str(current_app.config.get("FRONTEND_BASE_URL") or "http://localhost:5173").rstrip("/")
        resolved_url = f"{frontend_base}/manage/settings?verify_email_token={quote(verification_token, safe='')}"
    link_section = f"Verify directly in your browser:\n{resolved_url}\n\n"
    subject = "HotelHGrand — Verify Your New Owner Login Email"
    body = (
        f"Hello {owner_name},\n\n"
        "A request was made to change your HotelHGrand Owner login email to this address.\n"
        f"{link_section}"
        f"Or enter the following verification token in Owner Account Settings within {expires_minutes} minutes:\n\n"
        f"{verification_token}\n\n"
        "If you did not request this change, ignore this message and review your Owner password.\n"
    )
    send_transactional_email(
        to_email=to_email,
        subject=subject,
        body=body,
        token=verification_token,
    )


def send_owner_email_change_notice(
    *,
    old_email: str,
    new_email: str,
    owner_name: str,
) -> None:
    """Best-effort security alert sent to previous and new addresses after email verification succeeds."""
    if not is_email_delivery_configured():
        return
    subject = "HotelHGrand — Owner Login Email Updated"
    body = (
        f"Hello {owner_name},\n\n"
        f"Your HotelHGrand Owner login email has been updated from {old_email} to {new_email}.\n"
        "Existing sessions were revoked automatically. Sign in with the verified email address.\n"
    )
    for recipient in {old_email, new_email}:
        try:
            send_transactional_email(to_email=recipient, subject=subject, body=body, token=None)
        except Exception:
            pass


def send_owner_invitation_email(
    *,
    to_email: str,
    invitee_name: str,
    invited_by_name: str,
    invite_url: str,
    invite_token: str,
    expires_hours: int,
) -> None:
    """Deliver a token-gated Owner invitation email via SMTP or configured delivery handler."""
    subject = "HotelHGrand — Owner Account Invitation"
    body = (
        f"Hello {invitee_name},\n\n"
        f"{invited_by_name} has invited you to join HotelHGrand as an Owner administrator.\n\n"
        f"Accept your invitation and set your password within {expires_hours} hours:\n"
        f"{invite_url}\n\n"
        f"Invitation token: {invite_token}\n\n"
        "If you were not expecting this invitation, you can safely ignore this message.\n"
    )
    send_transactional_email(
        to_email=to_email,
        subject=subject,
        body=body,
        token=invite_token,
    )


def send_smtp_test_email(*, to_email: str, actor_name: str) -> dict:
    """Validate recipient and send a live SMTP verification test message cleanly."""
    clean_recipient, recipient_err = validate_email(to_email)
    if recipient_err or not clean_recipient:
        raise SmtpConfigurationValidationError(
            recipient_err or "A valid test recipient email address is required."
        )

    if not is_email_delivery_configured():
        _record_smtp_test_outcome(
            status="failed",
            recipient_email=clean_recipient,
            error_message="SMTP settings are not configured yet.",
        )
        raise EmailDeliveryNotConfiguredError(
            "SMTP settings are not configured yet. Save SMTP host and From email before testing."
        )

    subject = "HotelHGrand — SMTP Configuration Test Email"
    body = (
        f"Hello {actor_name},\n\n"
        "This test email confirms that HotelHGrand's Owner SMTP configuration "
        "is valid and able to deliver emails successfully.\n"
    )

    custom_handler = current_app.config.get("EMAIL_DELIVERY_HANDLER")
    if callable(custom_handler):
        try:
            custom_handler(
                to_email=clean_recipient,
                subject=subject,
                body=body,
                token=None,
            )
            _record_smtp_test_outcome(
                status="verified",
                recipient_email=clean_recipient,
                error_message=None,
            )
            return {"recipient_email": clean_recipient, "transport": "custom_handler"}
        except Exception as exc:
            _record_smtp_test_outcome(
                status="failed",
                recipient_email=clean_recipient,
                error_message="Configured email handler failed to send test email.",
            )
            raise EmailDeliveryFailedError(
                "Configured email handler failed to send test email."
            ) from exc

    smtp_cfg = _get_smtp_settings()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((smtp_cfg["from_name"], smtp_cfg["from_email"]))
    msg["To"] = clean_recipient
    msg.set_content(body)
    try:
        _deliver_smtp_message(msg, smtp_cfg)
    except EmailDeliveryFailedError as exc:
        _record_smtp_test_outcome(
            status="failed",
            recipient_email=clean_recipient,
            error_message=str(exc),
        )
        raise

    _record_smtp_test_outcome(
        status="verified",
        recipient_email=clean_recipient,
        error_message=None,
    )
    return {"recipient_email": clean_recipient, "transport": smtp_cfg["security_mode"]}
