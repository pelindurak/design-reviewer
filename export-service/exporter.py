"""Turns an export request into one Markdown document, then into a zip and a PDF.

The service only formats what the agent sends: the action list is the agent's own
Markdown, and every piece of wording comes from the request. The agent places a
screenshot or preview inside the list with a normal Markdown image whose address is
`screenshot:N` (screenshot number N) or `preview:K` (the K-th item of `previews`).
"""
import io
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone

from PIL import Image, UnidentifiedImageError

import brand
import config
import pdf_render

Image.MAX_IMAGE_PIXELS = config.MAX_IMAGE_PIXELS

# Used only when the request gives no labels of its own.
DEFAULT_LABELS = {
    "screenshots": "Screenshots",
    "screenshot": "Screenshot",
    "preview": "Preview",
    "review": "Review",
}
ALLOWED_INPUT_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
IMAGE_REF = re.compile(r"!\[([^\]]*)\]\((screenshot|preview):(\d+)\)")


class RequestError(Exception):
    """The request is invalid. The message is safe to send back to the caller."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Picture:
    data: bytes
    ext: str  # "png" or "jpg"


@dataclass
class Export:
    title: str
    action_list: str
    screenshots: dict[int, Picture]
    reviews: dict[int, str]
    previews: list[dict]  # {"url": str, "screenshot": int | None}
    labels: dict[str, str]
    client_id: str
    warnings: list[str] = field(default_factory=list)
    brand: dict[str, str] = field(default_factory=dict)  # colors and fonts for the PDF


def _clean_image(raw: bytes, what: str) -> Picture:
    """Check that bytes are a real image, and re-encode as PNG or JPEG."""
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            fmt = img.format
            out = io.BytesIO()
            if fmt == "JPEG":
                img.convert("RGB").save(out, "JPEG", quality=92)
                return Picture(out.getvalue(), "jpg")
            if fmt in ("PNG", "WEBP", "GIF"):
                img.convert("RGBA" if "A" in img.getbands() else "RGB").save(out, "PNG")
                return Picture(out.getvalue(), "png")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        pass
    raise RequestError(f"{what} is not a readable PNG, JPEG, WebP or GIF image")


def _text(value, name: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise RequestError(f"{name} must be text")
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if required and not value:
        raise RequestError(f"{name} is required")
    if len(value) > limit:
        raise RequestError(f"{name} is longer than {limit} characters", 413)
    return value


def clean_upload(raw: bytes, mime_type: str, what: str) -> Picture:
    """Check one uploaded screenshot: allowed type, size, and really an image."""
    if mime_type not in ALLOWED_INPUT_TYPES:
        raise RequestError(f"{what} has an unsupported type")
    if not raw or len(raw) > config.MAX_IMAGE_BYTES:
        raise RequestError(f"{what} must be under {config.MAX_IMAGE_BYTES} bytes", 413)
    return _clean_image(raw, what)


def clean_preview(raw: bytes, mime_type: str) -> tuple[Picture, str]:
    """Check one generated preview: PNG, JPEG or WebP, really an image. Larger than a
    screenshot may be; a result over the screenshot cap is re-encoded as JPEG to stay small.
    Returns the picture and its MIME type."""
    what = "The preview"
    if mime_type not in ("image/png", "image/jpeg", "image/webp"):
        raise RequestError(f"{what} has an unsupported type")
    if not raw or len(raw) > config.MAX_PREVIEW_UPLOAD_BYTES:
        raise RequestError(f"{what} must be under {config.MAX_PREVIEW_UPLOAD_BYTES} bytes", 413)
    picture = _clean_image(raw, what)
    if len(picture.data) > config.MAX_IMAGE_BYTES and picture.ext == "png":
        try:
            with Image.open(io.BytesIO(picture.data)) as img:
                flat = Image.new("RGB", img.size, "white")
                flat.paste(img.convert("RGBA"), mask=img.convert("RGBA").getchannel("A"))
                out = io.BytesIO()
                flat.save(out, "JPEG", quality=88, optimize=True)
        except (OSError, ValueError):
            raise RequestError(f"{what} is not a readable PNG, JPEG or WebP image") from None
        picture = Picture(out.getvalue(), "jpg")
    return picture, "image/png" if picture.ext == "png" else "image/jpeg"


def parse_request(body, screenshots: dict[int, Picture]) -> Export:
    """Validate the request JSON. screenshots are the already-checked uploads, by number.
    Raises RequestError with a safe message."""
    if not isinstance(body, dict):
        raise RequestError("The body must be a JSON object")
    action_list = _text(body.get("action_list"), "action_list", config.MAX_ACTION_LIST_CHARS, True)
    title = _text(body.get("title"), "title", config.MAX_TITLE_CHARS) or "Design review"
    client_id = _text(body.get("client_id"), "client_id", 100)

    labels = dict(DEFAULT_LABELS)
    given = body.get("labels") or {}
    if not isinstance(given, dict):
        raise RequestError("labels must be an object")
    for key in DEFAULT_LABELS:
        if key in given:
            labels[key] = _text(given[key], f"labels.{key}", config.MAX_LABEL_CHARS) or labels[key]

    if len(screenshots) > config.MAX_IMAGES:
        raise RequestError(f"At most {config.MAX_IMAGES} screenshots", 413)

    warnings: list[str] = []
    reviews: dict[int, str] = {}
    given_reviews = body.get("reviews") or {}
    if not isinstance(given_reviews, dict):
        raise RequestError("reviews must be an object keyed by screenshot number")
    for key, text in given_reviews.items():
        if not str(key).isdigit() or int(key) not in screenshots:
            warnings.append(f"Review {str(key)[:10]} matches no screenshot and was left out")
            continue
        reviews[int(key)] = _text(text, f"review {key}", config.MAX_REVIEW_CHARS)

    previews = body.get("previews") or []
    if not isinstance(previews, list):
        raise RequestError("previews must be a list")
    if len(previews) > config.MAX_PREVIEWS:
        raise RequestError(f"At most {config.MAX_PREVIEWS} previews", 413)
    clean_previews = []
    for item in previews:
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            raise RequestError("Each preview needs a url")
        shot = item.get("screenshot")
        if shot is not None and (not isinstance(shot, int) or isinstance(shot, bool)):
            raise RequestError("A preview's screenshot must be a number or null")
        clean_previews.append({"url": item["url"].strip(), "screenshot": shot})

    given_brand = body.get("brand") or {}
    if not isinstance(given_brand, dict):
        raise RequestError("brand must be an object")
    style = {
        key: _text(given_brand[key], f"brand.{key}", 40)
        for key in brand.COLOR_KEYS + brand.FONT_KEYS
        if given_brand.get(key) is not None
    }

    return Export(title, action_list, screenshots, reviews, clean_previews, labels, client_id, warnings, style)


def _preview_url_ok(url: str) -> bool:
    """Only links to this service's own preview storage are ever fetched: https on a Vercel
    Blob host, or (local runs) the PUBLIC_BASE_URL host. No login in the link."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.username or parts.password or not host:
            return False
        if parts.scheme == "https" and parts.port is None and host.endswith(config.PREVIEW_HOST_SUFFIX):
            return True
        base = urllib.parse.urlsplit(config.PUBLIC_BASE_URL) if config.PUBLIC_BASE_URL else None
        return bool(base and base.scheme == parts.scheme and base.netloc.lower() == parts.netloc.lower())
    except ValueError:
        return False


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _download(url: str) -> bytes:
    """One request, no redirects followed. Raises on any problem."""
    request = urllib.request.Request(url, headers={"User-Agent": "design-reviewer-export"})
    opener = urllib.request.build_opener(_NoRedirects)
    with opener.open(request, timeout=config.PREVIEW_TIMEOUT_SECONDS) as response:
        data = response.read(config.MAX_PREVIEW_BYTES + 1)
    if len(data) > config.MAX_PREVIEW_BYTES:
        raise ValueError("preview too large")
    return data


def fetch_preview(url: str) -> bytes:
    """Download one preview image from this service's own storage. Raises on any problem,
    including a redirect."""
    return _download(url)


def load_previews(export: Export, fetch=fetch_preview) -> dict[int, Picture]:
    """Copy each preview image now, since the source may expire. Failures become
    warnings and the preview stays a plain link."""
    pictures: dict[int, Picture] = {}
    for index, item in enumerate(export.previews, 1):
        if not _preview_url_ok(item["url"]):
            export.warnings.append(f"Preview {index} was not copied: its address is not allowed")
            continue
        try:
            pictures[index] = _clean_image(fetch(item["url"]), f"Preview {index}")
        except (RequestError, OSError, ValueError, urllib.error.URLError):
            export.warnings.append(f"Preview {index} could not be copied and stays a link")
    return pictures


def _path(kind: str, number: int, ext: str) -> str:
    return f"images/{kind}-{number:02d}.{ext}"


def build_document(export: Export, previews: dict[int, Picture]) -> tuple[str, dict[str, bytes]]:
    """(Markdown, {image path: bytes}). Image links in the Markdown point at those paths."""
    files: dict[str, bytes] = {}
    used_shots: set[int] = set()
    used_previews: set[int] = set()
    labels = export.labels

    def screenshot_path(n: int) -> str:
        path = _path("screenshot", n, export.screenshots[n].ext)
        files[path] = export.screenshots[n].data
        return path

    def preview_path(k: int) -> str:
        path = _path("preview", k, previews[k].ext)
        files[path] = previews[k].data
        return path

    def replace(match: re.Match) -> str:
        alt, kind, number = match.group(1), match.group(2), int(match.group(3))
        if kind == "screenshot" and number in export.screenshots:
            used_shots.add(number)
            return f"![{alt}]({screenshot_path(number)})"
        if kind == "preview" and 1 <= number <= len(export.previews):
            used_previews.add(number)
            if number in previews:
                return f"![{alt}]({preview_path(number)})"
            return f"[{alt or labels['preview']}]({export.previews[number - 1]['url']})"
        export.warnings.append(f"The list points at a missing {kind} {number}")
        return alt

    body = IMAGE_REF.sub(replace, export.action_list)
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    parts = [f"# {export.title}", date, body]

    appendix = []
    for number in sorted(export.screenshots):
        block = [f"### {labels['screenshot']} {number}"]
        if number not in used_shots:
            block.append(f"![{labels['screenshot']} {number}]({screenshot_path(number)})")
        for k, item in enumerate(export.previews, 1):
            if item["screenshot"] == number and k not in used_previews:
                used_previews.add(k)
                block.append(
                    f"![{labels['preview']} {k}]({preview_path(k)})" if k in previews
                    else f"[{labels['preview']} {k}]({item['url']})"
                )
        if number in export.reviews and export.reviews[number]:
            block += [f"#### {labels['review']}", export.reviews[number]]
        appendix.append("\n\n".join(block))
    loose = [k for k, item in enumerate(export.previews, 1) if k not in used_previews]
    for k in loose:
        item = export.previews[k - 1]
        appendix.append(
            f"### {labels['preview']} {k}\n\n"
            + (f"![{labels['preview']} {k}]({preview_path(k)})" if k in previews else f"[{item['url']}]({item['url']})")
        )
    if appendix:
        parts.append(f"## {labels['screenshots']}")
        parts += appendix
    return "\n\n".join(parts) + "\n", files


def build_zip(markdown: str, files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("action-list.md", markdown.encode("utf-8"), zipfile.ZIP_DEFLATED)
        for path, data in files.items():
            archive.writestr(path, data, zipfile.ZIP_STORED)  # already compressed
    return out.getvalue()


def build_files(export: Export, fetch=fetch_preview) -> tuple[bytes, bytes]:
    """(pdf bytes, zip bytes) for a validated request."""
    previews = load_previews(export, fetch)
    markdown, files = build_document(export, previews)
    theme = brand.make_theme(export.brand, markdown + export.title, export.warnings)
    pdf = pdf_render.render_pdf(markdown, files, export.title, theme)
    return pdf, build_zip(markdown, files)
