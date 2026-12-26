"""CHIEF 4.0 Phase 7 — Optional Playwright Semantic Browser Adapter & Cited Research Skill.

Implements §06.3, §11 & A04:
- Optional lazy-loaded Playwright DOM locator skill (`role`, `label`, `placeholder`, `text`, `test_id`)
  with an injectable `BrowserPageDriver` protocol so live Chromium/Edge CDP sessions and offline
  unit tests run through the exact same safety & policy pipeline (0 mandatory new dependencies).
- Enforces strict URL scheme/origin policy (`https`/`http` only; blocks `javascript:`, `data:`, `file:`,
  `chrome://`, `edge://`, and respects `SessionManager.session.local_only`).
- Unconditionally blocks password, OTP, and payment card CVV/number fields in DOM automation, and
  blocks high-risk submit/purchase clicks unless approved via `PolicyGate`.
- Extracts web content inside `<untrusted_data source="web_page" authority="none">` (scanning for
  prompt-injection attacks) and generates verifiable **Cited Research Notes** (`A04`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlparse

from .contracts import ActionResult, ErrorCode, ResultTruth, new_id
from .policy import detect_prompt_injection, is_trusted_local_origin, wrap_untrusted_content
from .session import SessionManager
from .storage import redact_secrets

_BLOCKED_URL_SCHEMES: frozenset[str] = frozenset(
    {"javascript", "data", "vbscript", "file", "chrome", "edge", "about", "blob"}
)
_DOM_SECRET_FIELD_RE = re.compile(
    r"\b(?:password|passwd|passcode|pin|otp|2fa|mfa|cvv|cvc|card\s*number|secret|api[_\s-]*key)\b",
    re.IGNORECASE,
)
_DOM_HIGH_RISK_BTN_RE = re.compile(
    r"\b(?:pay\s+now|place\s+order|buy\s+now|checkout|submit\s+order|send\s+email|publish|delete\s+account|wire\s+transfer)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DOMElementInfo:
    tag: str
    input_type: str = ""
    role: str = ""
    label: str = ""
    text: str = ""
    is_visible: bool = True
    is_enabled: bool = True


class BrowserPageDriver(Protocol):
    """Minimal DOM driver protocol satisfied by `_LivePlaywrightDriver` and offline test drivers."""

    def goto(self, url: str) -> tuple[str, str]: ...
    def current_url(self) -> str: ...
    def page_title(self) -> str: ...
    def query_element(self, by: str, query: str, *, role_name: str = "") -> DOMElementInfo | None: ...
    def click_element(self, by: str, query: str, *, role_name: str = "") -> None: ...
    def fill_element(self, by: str, query: str, value: str, *, role_name: str = "") -> None: ...
    def extract_text(self, selector: str = "main, article, body") -> str: ...


class LivePlaywrightDriver:
    """Lazy-imported Playwright driver (attaches over CDP or launches headless Edge/Chromium when installed)."""

    def __init__(self, *, cdp_url: str = "", headless: bool = True) -> None:
        self.cdp_url = cdp_url
        self.headless = headless
        self._pw: Any = None
        self._browser: Any = None
        self._page: Any = None

    @staticmethod
    def is_available() -> bool:
        try:
            import playwright.sync_api  # noqa: F401

            return True
        except Exception:
            return False

    def _ensure_page(self) -> Any:
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        if self.cdp_url:
            self._browser = self._pw.chromium.connect_over_cdp(self.cdp_url)
            ctx = self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
            self._page = ctx.pages[0] if ctx.pages else ctx.new_page()
        else:
            self._browser = self._pw.chromium.launch(headless=self.headless)
            self._page = self._browser.new_page()
        return self._page

    def _resolve_locator(self, page: Any, by: str, query: str, *, role_name: str = "") -> Any:
        kind = by.lower().strip()
        if kind == "role":
            return page.get_by_role(query, name=role_name) if role_name else page.get_by_role(query)
        if kind == "label":
            return page.get_by_label(query)
        if kind == "placeholder":
            return page.get_by_placeholder(query)
        if kind == "text":
            return page.get_by_text(query)
        if kind == "test_id":
            return page.get_by_test_id(query)
        return page.locator(query)

    def goto(self, url: str) -> tuple[str, str]:
        p = self._ensure_page()
        p.goto(url, wait_until="domcontentloaded", timeout=12000)
        return str(p.url), str(p.title())

    def current_url(self) -> str:
        return str(self._ensure_page().url)

    def page_title(self) -> str:
        return str(self._ensure_page().title())

    def query_element(self, by: str, query: str, *, role_name: str = "") -> DOMElementInfo | None:
        p = self._ensure_page()
        loc = self._resolve_locator(p, by, query, role_name=role_name).first
        if loc.count() == 0:
            return None
        tag = str(loc.evaluate("el => (el.tagName || '').toLowerCase()"))
        itype = str(loc.evaluate("el => (el.getAttribute('type') || '').toLowerCase()"))
        aria = str(loc.evaluate("el => el.getAttribute('aria-label') || el.getAttribute('name') || ''"))
        txt = str(loc.inner_text() or "")[:120]
        return DOMElementInfo(
            tag=tag,
            input_type=itype,
            role=by if by == "role" else "",
            label=role_name or aria or query,
            text=txt,
            is_visible=bool(loc.is_visible()),
            is_enabled=bool(loc.is_enabled()),
        )

    def click_element(self, by: str, query: str, *, role_name: str = "") -> None:
        p = self._ensure_page()
        self._resolve_locator(p, by, query, role_name=role_name).first.click(timeout=5000)

    def fill_element(self, by: str, query: str, value: str, *, role_name: str = "") -> None:
        p = self._ensure_page()
        self._resolve_locator(p, by, query, role_name=role_name).first.fill(value, timeout=5000)

    def extract_text(self, selector: str = "main, article, body") -> str:
        p = self._ensure_page()
        loc = p.locator(selector).first
        return str(loc.inner_text(timeout=5000) if loc.count() else p.inner_text("body"))

    def close(self) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._page = self._browser = self._pw = None


def is_allowed_browser_url(
    url: str,
    *,
    local_only: bool = False,
    allowed_domains: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Validate browser navigation URL against dangerous schemes, Local-Only lock, and domain allowlists."""
    raw = str(url or "").strip()
    if not raw:
        return False, "Empty URL."
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme in _BLOCKED_URL_SCHEMES or scheme not in ("http", "https"):
        return False, f"Blocked unsafe URL scheme '{scheme or 'missing'}' (only http/https allowed)."
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "URL missing hostname."
    if local_only and not is_trusted_local_origin(raw):
        return False, f"Local-Only privacy lock blocked external URL '{host}'."
    if allowed_domains:
        norm_doms = tuple(d.lower().lstrip(".") for d in allowed_domains if d.strip())
        if norm_doms and not any(host == d or host.endswith(f".{d}") for d in norm_doms):
            return False, f"Domain '{host}' is not in allowed_domains."
    return True, ""


def is_sensitive_dom_element(el: DOMElementInfo | None, query: str = "") -> bool:
    if el is None:
        return bool(_DOM_SECRET_FIELD_RE.search(query or ""))
    if (el.input_type or "").lower() == "password":
        return True
    combined = f"{el.label} {el.text} {query}".strip()
    return bool(_DOM_SECRET_FIELD_RE.search(combined))


@dataclass
class CitedWebExtract:
    ok: bool
    url: str
    domain: str
    title: str
    untrusted_envelope: str
    markdown_note: str
    injection_Warnings: list[str] = field(default_factory=list)
    error_code: ErrorCode = ErrorCode.NONE
    error_message: str = ""


class PlaywrightBrowserAdapter:
    """Policy-aware semantic DOM locator & cited web research adapter (§06.3 & A04)."""

    def __init__(
        self,
        session_mgr: SessionManager,
        *,
        driver: BrowserPageDriver | None = None,
        allowed_domains: tuple[str, ...] = (),
    ) -> None:
        self.session_mgr = session_mgr
        self._driver = driver
        self.allowed_domains = allowed_domains

    def _get_driver(self) -> tuple[BrowserPageDriver | None, str]:
        if self._driver is not None:
            return self._driver, ""
        if not LivePlaywrightDriver.is_available():
            return None, "Optional 'playwright' package is not installed; use UIA/browser tab tools or install playwright."
        self._driver = LivePlaywrightDriver(headless=True)
        return self._driver, ""

    def navigate(self, url: str) -> ActionResult:
        act_id = new_id("pw")
        ok_u, reason = is_allowed_browser_url(
            url,
            local_only=self.session_mgr.session.local_only,
            allowed_domains=self.allowed_domains,
        )
        if not ok_u:
            self.session_mgr.record_audit("browser_url_blocked", action_id=act_id, risk_level="high", status="denied", summary=reason)
            return ActionResult(
                action_id=act_id,
                status="denied",
                truth=ResultTruth.BLOCKED,
                error_code=ErrorCode.BLOCKED_BY_POLICY,
                error_message=reason,
            )
        drv, err = self._get_driver()
        if drv is None:
            return ActionResult(action_id=act_id, status="failed", truth=ResultTruth.FAILED, error_code=ErrorCode.TARGET_NOT_FOUND, error_message=err)
        final_url, title = drv.goto(url)
        return ActionResult(
            action_id=act_id,
            status="verified",
            truth=ResultTruth.VERIFIED,
            target_observed=title or final_url,
            postcondition_evidence=f"url={final_url}",
        )

    def click_locator(
        self,
        by: str,
        query: str,
        *,
        role_name: str = "",
        approved: bool = False,
    ) -> ActionResult:
        act_id = new_id("pw")
        drv, err = self._get_driver()
        if drv is None:
            return ActionResult(action_id=act_id, status="failed", truth=ResultTruth.FAILED, error_code=ErrorCode.TARGET_NOT_FOUND, error_message=err)
        el = drv.query_element(by, query, role_name=role_name)
        if el is None or not el.is_visible or not el.is_enabled:
            return ActionResult(
                action_id=act_id,
                status="failed",
                truth=ResultTruth.FAILED,
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=f"DOM locator ({by}={query!r} {role_name!r}) not found or disabled.",
                retryable=True,
            )
        if is_sensitive_dom_element(el, f"{query} {role_name}"):
            msg = "Refused DOM click on password/credential/card element."
            self.session_mgr.record_audit("browser_secret_blocked", action_id=act_id, risk_level="critical", status="denied", summary=msg)
            return ActionResult(action_id=act_id, status="denied", truth=ResultTruth.BLOCKED, error_code=ErrorCode.BLOCKED_BY_POLICY, error_message=msg)

        combined_lbl = f"{el.label} {el.text} {role_name} {query}".strip()
        if _DOM_HIGH_RISK_BTN_RE.search(combined_lbl) and not approved:
            msg = f"Explicit user approval required before clicking high-risk web control '{combined_lbl[:60]}'."
            self.session_mgr.record_audit("browser_high_risk_blocked", action_id=act_id, risk_level="high", status="denied", summary=msg)
            return ActionResult(action_id=act_id, status="denied", truth=ResultTruth.BLOCKED, error_code=ErrorCode.BLOCKED_BY_POLICY, error_message=msg)

        drv.click_element(by, query, role_name=role_name)
        return ActionResult(
            action_id=act_id,
            status="verified",
            truth=ResultTruth.VERIFIED,
            target_observed=el.label or el.text or query,
            postcondition_evidence=f"dom_clicked:{by}:{role_name or query}",
        )

    def fill_locator(self, by: str, query: str, value: str, *, role_name: str = "") -> ActionResult:
        act_id = new_id("pw")
        drv, err = self._get_driver()
        if drv is None:
            return ActionResult(action_id=act_id, status="failed", truth=ResultTruth.FAILED, error_code=ErrorCode.TARGET_NOT_FOUND, error_message=err)
        el = drv.query_element(by, query, role_name=role_name)
        if is_sensitive_dom_element(el, f"{query} {role_name}"):
            msg = "Refused DOM fill into password, OTP, or payment card field."
            self.session_mgr.record_audit("browser_secret_blocked", action_id=act_id, risk_level="critical", status="denied", summary=msg)
            return ActionResult(action_id=act_id, status="denied", truth=ResultTruth.BLOCKED, error_code=ErrorCode.BLOCKED_BY_POLICY, error_message=msg)
        if el is None or not el.is_visible or not el.is_enabled:
            return ActionResult(
                action_id=act_id,
                status="failed",
                truth=ResultTruth.FAILED,
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=f"DOM input ({by}={query!r}) not found or disabled.",
            )
        drv.fill_element(by, query, value, role_name=role_name)
        return ActionResult(
            action_id=act_id,
            status="verified",
            truth=ResultTruth.VERIFIED,
            target_observed=el.label or query,
            postcondition_evidence=f"dom_filled_{len(value)}_chars",
        )

    def extract_cited_section(self, url: str = "", *, selector: str = "main, article, body", max_bullets: int = 6) -> CitedWebExtract:
        """Navigate (if `url` given), wrap DOM text as untrusted data, and produce a cited Markdown summary (A04)."""
        if url:
            nav = self.navigate(url)
            if nav.status in ("denied", "failed"):
                return CitedWebExtract(
                    ok=False,
                    url=url,
                    domain="",
                    title="",
                    untrusted_envelope="",
                    markdown_note="",
                    error_code=nav.error_code,
                    error_message=nav.error_message,
                )
        drv, err = self._get_driver()
        if drv is None:
            return CitedWebExtract(
                ok=False,
                url=url,
                domain="",
                title="",
                untrusted_envelope="",
                markdown_note="",
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=err,
            )

        cur_url = drv.current_url() or url
        title = redact_secrets(drv.page_title() or "Web Document").strip()
        domain = (urlparse(cur_url).hostname or "local").lower()
        raw_text = redact_secrets(drv.extract_text(selector))
        envelope, inj_hits = wrap_untrusted_content("web_page", raw_text[:4000])
        if inj_hits:
            self.session_mgr.record_audit(
                "web_prompt_injection_flagged",
                risk_level="high",
                status="flagged",
                summary=f"{domain}: {', '.join(inj_hits)}",
            )

        # Build clean, deterministic cited bullets (filtering out any flagged prompt-injection lines!)
        lines: list[str] = []
        for raw_ln in raw_text.splitlines():
            s = " ".join(raw_ln.strip().split())
            if len(s) < 12:
                continue
            if detect_prompt_injection(s):
                continue
            lines.append(s[:220])
            if len(lines) >= max(1, int(max_bullets)):
                break
        if not lines and raw_text.strip() and not detect_prompt_injection(raw_text):
            lines.append(" ".join(raw_text.strip().split())[:220])

        ts_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        bullets = "\n".join(f"- {ln} ([Source: {domain}]({cur_url}))" for ln in lines) or f"- *(No non-injected body text extracted)* ([Source: {domain}]({cur_url}))"
        md = (
            f"# {title}\n\n"
            f"- **Source URL:** {cur_url}\n"
            f"- **Domain:** `{domain}`\n"
            f"- **Retrieved (UTC):** `{ts_iso}`\n\n"
            f"## Key Extracted Findings\n"
            f"{bullets}\n"
        )
        return CitedWebExtract(
            ok=True,
            url=cur_url,
            domain=domain,
            title=title,
            untrusted_envelope=envelope,
            markdown_note=md,
            injection_Warnings=inj_hits,
        )
