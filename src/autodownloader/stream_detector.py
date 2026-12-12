from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse
import asyncio
import os
import threading
from pathlib import Path

from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Request,
    Response,
    TimeoutError as PlaywrightTimeoutError,
)


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

PLAYLIST_CONTENT_TYPE_MARKERS = ("mpegurl",)
PLAYLIST_URL_SUFFIXES = (".m3u8", ".m3u", ".txt")
DIRECT_MEDIA_SUFFIXES = (".mp4", ".webm", ".mkv")
SEGMENT_SUFFIXES = (".ts", ".m4s", ".aac", ".key", ".vtt")
DOCUMENT_SUFFIXES = (".html", ".htm", ".php", ".asp", ".aspx", ".jsp")
PLAYLIST_NAME_HINTS = ("playlist", "master")
MIN_NETWORK_SCORE = 2
MAX_BODY_SNIFF_BYTES = 2 * 1024 * 1024

PERFORMANCE_JS = """
() => performance.getEntriesByType('resource').map(entry => entry.name)
"""

DOM_MEDIA_JS = """
() => {
    const urls = [];
    const push = (url) => { if (url) urls.push(url); };

    document.querySelectorAll('video').forEach((video) => {
        push(video.currentSrc);
        push(video.src);
        video.querySelectorAll('source').forEach((source) => push(source.src));
    });
    document.querySelectorAll('source').forEach((source) => push(source.src));
    document.querySelectorAll('iframe').forEach((iframe) => push(iframe.src));

    return urls;
}
"""


class Stream_not_found(RuntimeError):
    pass


@dataclass
class Playlist_request:
    url: str
    cookies_header: str
    all_headers: dict[str, str] = field(default_factory=dict)


@dataclass
class _Candidate:
    score: int
    order: int
    url: str
    request: Request | None = None
    response: Response | None = None


def score_url(url: str) -> int:
    path = urlparse(url).path.lower()
    if any(path.endswith(suffix) for suffix in PLAYLIST_URL_SUFFIXES):
        return 4
    if any(path.endswith(suffix) for suffix in SEGMENT_SUFFIXES):
        return 0
    if any(path.endswith(suffix) for suffix in DIRECT_MEDIA_SUFFIXES):
        return 1
    if any(path.endswith(suffix) for suffix in DOCUMENT_SUFFIXES):
        return 0

    name = path.rsplit("/", 1)[-1]
    if any(hint in name for hint in PLAYLIST_NAME_HINTS):
        return 1
    return 0


def score_content_type(content_type: str | None) -> int:
    if not content_type:
        return 0
    content_type = content_type.lower().split(";", 1)[0].strip()
    if any(marker in content_type for marker in PLAYLIST_CONTENT_TYPE_MARKERS):
        return 4
    if content_type.startswith(("video/", "audio/")):
        return 1
    if content_type == "application/octet-stream":
        return 1
    return 0


def is_playlist_body(body: bytes) -> bool:
    return body.lstrip()[:512].startswith(b"#EXTM3U")


def is_text_response(content_type: str | None, content_length: int | None) -> bool:
    if content_length is not None and content_length > MAX_BODY_SNIFF_BYTES:
        return False

    content_type = (content_type or "").lower().split(";", 1)[0].strip()
    if content_type.startswith("text/"):
        return not content_type.startswith("text/html")
    return content_type in ("", "application/octet-stream", "application/unknown")


def clean_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in headers.items()
        if not key.startswith(":")
        and key.lower() not in ("host", "content-length", "cookie", "accept-encoding")
    }


def build_headers_str(headers: dict[str, str]) -> str:
    return "".join(f"{key}: {value}\r\n" for key, value in headers.items())


def _runtime_dirs(env: dict[str, str]) -> list[Path]:
    runtime_dirs = []
    xdg_runtime_dir = env.get("XDG_RUNTIME_DIR")
    if xdg_runtime_dir:
        runtime_dirs.append(Path(xdg_runtime_dir))
    uid = str(os.getuid())
    runtime_dirs.extend((Path("/run/user") / uid, Path("/run/host/run/user") / uid))
    return runtime_dirs


def _candidate_xauthorities(
    env: dict[str, str], runtime_dirs: list[Path] | None = None
) -> list[Path]:
    candidates = []
    xauthority = env.get("XAUTHORITY")
    if xauthority:
        candidates.append(Path(xauthority))
    for runtime_dir in runtime_dirs or _runtime_dirs(env):
        candidates.append(runtime_dir / ".Xauthority")
        candidates.extend(sorted(runtime_dir.glob("xauth_*")))
    return candidates


def find_xauthority(
    env: dict[str, str], runtime_dirs: list[Path] | None = None
) -> Path | None:
    xauthority = env.get("XAUTHORITY")
    if xauthority:
        xauthority_path = Path(xauthority)
        if xauthority_path.is_file():
            return xauthority_path

    existing = []
    for candidate in _candidate_xauthorities(env, runtime_dirs):
        try:
            if candidate.is_file():
                existing.append(candidate)
        except OSError:
            continue
    if not existing:
        return None
    return max(existing, key=lambda path: path.stat().st_mtime)


def resolve_browser_env(
    env: dict[str, str] | None = None, runtime_dirs: list[Path] | None = None
) -> dict[str, str]:
    resolved = dict(os.environ if env is None else env)
    if not resolved.get("DISPLAY"):
        resolved["DISPLAY"] = ":0"
    xauthority = find_xauthority(resolved, runtime_dirs)
    if xauthority is not None:
        resolved["XAUTHORITY"] = str(xauthority)
    return resolved


async def launch_browser_page() -> tuple[Playwright, Browser, BrowserContext, Page]:
    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(
        headless=False,
        env=resolve_browser_env(),
        args=[
            "--ozone-platform=x11",
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--autoplay-policy=no-user-gesture-required",
        ],
    )
    context = await browser.new_context(
        user_agent=DEFAULT_USER_AGENT,
        viewport={"width": 1920, "height": 1080},
    )
    page = await context.new_page()
    return playwright, browser, context, page


async def get_cookies_for_url(page: Page, url: str) -> str:
    try:
        cookies = await page.context.cookies(url)
    except Exception:
        cookies = await page.context.cookies()
    return "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in cookies)


async def build_playlist_request(page: Page, raw_request: Request) -> Playlist_request:
    headers_raw = dict(await raw_request.all_headers())
    headers_raw["accept-encoding"] = "identity"
    cookie_header = headers_raw.get("cookie", "")
    headers = clean_headers(headers_raw)
    headers["accept-encoding"] = "identity"
    cookies_header = cookie_header or await get_cookies_for_url(page, raw_request.url)

    print(f"FOUND PLAYLIST URL: {raw_request.url}")
    return Playlist_request(
        url=raw_request.url,
        cookies_header=cookies_header,
        all_headers=headers,
    )


async def build_playlist_request_from_url(page: Page, url: str) -> Playlist_request:
    print(f"FOUND PLAYLIST URL: {url}")
    return Playlist_request(
        url=url,
        cookies_header=await get_cookies_for_url(page, url),
        all_headers={
            "user-agent": DEFAULT_USER_AGENT,
            "accept-encoding": "identity",
        },
    )


async def get_playlist_request(page: Page, raw_request: Request) -> Playlist_request:
    return await build_playlist_request(page, raw_request)


class Stream_detector:
    def __init__(
        self,
        page: Page,
        url: str,
        *,
        timeout: float = 30,
        content_type_hints: tuple[str, ...] = (),
        url_hints: tuple[str, ...] = (),
    ):
        self.page = page
        self.url = url
        self.timeout = timeout
        self.content_type_hints = tuple(hint.lower() for hint in content_type_hints)
        self.url_hints = tuple(hint.lower() for hint in url_hints)

        self._responses: list[Response] = []
        self._requests: list[Request] = []
        self._inspected_responses: set[int] = set()
        self._candidate: _Candidate | None = None
        self._candidate_score = 0
        self._candidate_order = 0

    def _on_response(self, response: Response) -> None:
        self._responses.append(response)

    def _on_request(self, request: Request) -> None:
        self._requests.append(request)

    async def detect(self) -> Playlist_request:
        self.page.on("response", self._on_response)
        self.page.on("request", self._on_request)
        try:
            try:
                await self.page.goto(
                    self.url,
                    wait_until="domcontentloaded",
                    timeout=int(self.timeout * 1000),
                )
            except PlaywrightTimeoutError:
                print(f"Stream_detector: page load timed out, continuing detection on {self.url}")
            except Exception as error:
                print(f"Stream_detector: navigation failed ({error}); continuing detection")

            await self._wait_for_network_candidate()
            if self._candidate is None:
                await self._scan_performance_entries()
            if self._candidate is None:
                await self._scan_dom_media()
            if self._candidate is None:
                self._scan_requests()

            if self._candidate is None:
                raise Stream_not_found(
                    f"No stream detected on {self.url} after {self.timeout}s"
                )

            return await self._build_playlist_request(self._candidate)
        finally:
            self.page.remove_listener("response", self._on_response)
            self.page.remove_listener("request", self._on_request)

    async def _wait_for_network_candidate(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout
        while loop.time() < deadline:
            await self._inspect_responses()
            if self._candidate is not None:
                return
            await self.page.wait_for_timeout(250)

    def _url_score(self, url: str) -> int:
        score = score_url(url)
        url_lower = url.lower()
        if any(hint in url_lower for hint in self.url_hints):
            score = max(score, 4)
        return score

    def _content_type_score(self, content_type: str | None) -> int:
        score = score_content_type(content_type)
        content_type_lower = (content_type or "").lower()
        if any(hint in content_type_lower for hint in self.content_type_hints):
            score = max(score, 4)
        return score

    async def _inspect_responses(self) -> None:
        for response in list(self._responses):
            key = id(response)
            if key in self._inspected_responses:
                continue
            self._inspected_responses.add(key)

            content_type = response.headers.get("content-type")
            score = self._url_score(response.url) + self._content_type_score(content_type)

            if score < 4 and self._should_sniff(response):
                if await self._response_is_playlist(response):
                    score = max(score, 4)

            if score >= MIN_NETWORK_SCORE:
                self._offer_candidate(
                    score=score,
                    url=response.url,
                    request=response.request,
                    response=response,
                )

    def _should_sniff(self, response: Response) -> bool:
        path = urlparse(response.url).path.lower()
        if any(path.endswith(suffix) for suffix in SEGMENT_SUFFIXES):
            return False
        if self._url_score(response.url) >= 4:
            return False

        content_type = response.headers.get("content-type")
        content_length = self._get_content_length(response)
        return is_text_response(content_type, content_length)

    def _get_content_length(self, response: Response) -> int | None:
        content_length = response.headers.get("content-length")
        if content_length is None:
            return None
        try:
            return int(content_length)
        except ValueError:
            return None

    async def _response_is_playlist(self, response: Response) -> bool:
        try:
            body = await asyncio.wait_for(response.body(), timeout=3)
        except Exception:
            return False
        return is_playlist_body(body)

    async def _scan_performance_entries(self) -> None:
        for frame in self.page.frames:
            try:
                urls = await frame.evaluate(PERFORMANCE_JS)
            except Exception:
                continue
            for url in urls or []:
                absolute_url = urljoin(frame.url or self.page.url, url)
                score = self._url_score(absolute_url)
                if score >= MIN_NETWORK_SCORE:
                    self._offer_candidate(score=score, url=absolute_url)

    async def _scan_dom_media(self) -> None:
        for frame in self.page.frames:
            try:
                urls = await frame.evaluate(DOM_MEDIA_JS)
            except Exception:
                continue
            for url in urls or []:
                if url.startswith(("blob:", "data:")):
                    continue
                absolute_url = urljoin(frame.url or self.page.url, url)
                score = self._url_score(absolute_url)
                if score >= 1:
                    self._offer_candidate(score=score, url=absolute_url)

    def _scan_requests(self) -> None:
        for request in self._requests:
            score = self._url_score(request.url) + self._content_type_score(
                request.headers.get("content-type")
            )
            if score >= MIN_NETWORK_SCORE:
                self._offer_candidate(score=score, url=request.url, request=request)

    def _offer_candidate(
        self,
        score: int,
        url: str,
        request: Request | None = None,
        response: Response | None = None,
    ) -> None:
        if score <= 0 or score <= self._candidate_score:
            return
        self._candidate = _Candidate(
            score=score,
            order=self._candidate_order,
            url=url,
            request=request,
            response=response,
        )
        self._candidate_score = score
        self._candidate_order += 1

    async def _build_playlist_request(self, candidate: _Candidate) -> Playlist_request:
        if candidate.request is not None:
            try:
                return await build_playlist_request(self.page, candidate.request)
            except Exception as error:
                print(f"Stream_detector: could not read request headers ({error}); using URL only")
        return await build_playlist_request_from_url(self.page, candidate.url)


def detect_stream_sync(url: str, timeout: float = 30) -> Playlist_request:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_detect_stream(url, timeout))

    result: dict[str, Playlist_request] = {}
    error: dict[str, BaseException] = {}

    def run_detector() -> None:
        try:
            result["value"] = asyncio.run(_detect_stream(url, timeout))
        except BaseException as exception:
            error["value"] = exception

    thread = threading.Thread(target=run_detector, daemon=True)
    thread.start()
    thread.join()

    if "value" in error:
        raise error["value"]
    return result["value"]


async def _detect_stream(url: str, timeout: float) -> Playlist_request:
    playwright, browser, _context, page = await launch_browser_page()
    try:
        return await Stream_detector(page, url, timeout=timeout).detect()
    finally:
        await browser.close()
        await playwright.stop()
