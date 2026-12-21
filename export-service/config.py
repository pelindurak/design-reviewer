"""Settings and limits. Secrets and deployment values come from the environment."""
import os

API_KEY = os.environ.get("EXPORT_API_KEY", "")
CRON_SECRET = os.environ.get("CRON_SECRET", "")  # Vercel sends it to the daily cleanup job
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
DATA_DIR = os.environ.get("EXPORT_DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
PORT = int(os.environ.get("PORT", "8080"))

# Request limits. The agent keeps up to 20 screenshots per chat, each under 2 MB.
# Each is uploaded on its own: Vercel limits a request to 4.5 MB.
MAX_IMAGES = 20
MAX_IMAGE_BYTES = 2_000_000  # decoded size of one screenshot
# POST /api/preview: one generated image from the agent. Kept under Vercel's 4.5 MB request
# limit; re-encoded as JPEG when the stored file would pass MAX_IMAGE_BYTES.
MAX_PREVIEW_UPLOAD_BYTES = 4_400_000
MAX_IMAGE_PIXELS = 40_000_000  # guards against decompression bombs
MAX_JSON_BYTES = 1_000_000  # the export request: text only, screenshots are uploaded first
MAX_PREVIEWS = 20
MAX_ACTION_LIST_CHARS = 30_000
MAX_REVIEW_CHARS = 6_000
MAX_TITLE_CHARS = 120
MAX_LABEL_CHARS = 60

# Previews are fetched once, at export time, because the source may expire. Only links to
# this service's own preview storage are copied: a Vercel Blob host, or PUBLIC_BASE_URL
# for local runs. Redirects are never followed.
PREVIEW_HOST_SUFFIX = ".public.blob.vercel-storage.com"
MAX_PREVIEW_BYTES = 8_000_000
PREVIEW_TIMEOUT_SECONDS = 10

# Storage: links expire after about a day.
TTL_SECONDS = 24 * 3600
CLEANUP_INTERVAL_SECONDS = 600
MAX_STORAGE_BYTES = int(os.environ.get("EXPORT_MAX_STORAGE_BYTES", 2_000_000_000))

# Per client_id (the agent sends a hashed sender) and overall, per hour.
RATE_PER_CLIENT_PER_HOUR = 10
RATE_GLOBAL_PER_HOUR = 120
PREVIEW_RATE_PER_CLIENT_PER_HOUR = 10
PREVIEW_RATE_GLOBAL_PER_HOUR = 200
MAX_CONCURRENT_EXPORTS = 2
SOCKET_TIMEOUT_SECONDS = 30
