import os

# ASI:One access. Agentverse injects ASI1_API_KEY and ASI1_BASE_URL into every
# hosted agent, so no secret is needed there. When running elsewhere, set
# ASI_ONE_API_KEY (and optionally ASI1_BASE_URL) in the environment.
API_KEY = os.environ.get("ASI1_API_KEY") or os.environ.get("ASI_ONE_API_KEY", "")
BASE_URL = os.environ.get("ASI1_BASE_URL", "https://api.asi1.ai/v1")

# Configurable review settings.
MODEL = "asi1-mini"
MAX_TOKENS = 700  # ~250 words of markdown plus headroom
REQUEST_TIMEOUT_SECONDS = 15  # keeps the full reply inside the 20-second budget
# Hard cap on the whole reply (attachment downloads + model call). Past it the
# user gets the error reply instead of waiting.
REPLY_DEADLINE_SECONDS = 18

# Per-sender limits. Every message is answered by the model and charged to the owner's
# ASI:One token quota, so cap how much one sender can use.
MAX_MODEL_CALLS_PER_HOUR = 30  # every message counts, per sender
MAX_IMAGES_PER_MESSAGE = 2
MAX_BRAND_RULES_CHARS = 1000
# Chats per sender whose brand rules and last review are kept; the oldest go first.
MAX_SAVED_CHATS = 20
# Screenshots kept per chat (numbered 1, 2, ...). Past this the chat refuses new ones.
MAX_SAVED_SCREENSHOTS = 20
MAX_TEXT_CHARS = 1500  # user message passed to the model; may describe a screen in words
MAX_TRACKED_SENDERS = 1000  # bound on the in-memory rate-limit table

# "After" previews made by Eye.Art. They arrive as a second message, after the
# reply, so they aren't held to the reply deadline. Eye.Art rate-limits by
# network address, which every user of this agent shares.
MAX_PREVIEWS_PER_HOUR = 5  # per sender, one at a time
MAX_CONCURRENT_PREVIEWS = 3  # across all senders; others wait their turn
PREVIEW_DEADLINE_SECONDS = 150  # Eye.Art edits take ~30s, sometimes much longer

# Export of a chat to a PDF and a zip, made by the export service (`export-service/`).
# Both are hosted secrets (avctl hosting secret set ...); with either missing, the
# agent doesn't offer exports.
EXPORT_SERVICE_URL = os.environ.get("EXPORT_SERVICE_URL", "").strip()
EXPORT_API_KEY = os.environ.get("EXPORT_API_KEY", "")
MAX_EXPORTS_PER_HOUR = 5  # per sender, one at a time
EXPORT_DEADLINE_SECONDS = 240  # model writes the list, screenshots upload, files are built
EXPORT_MODEL_TIMEOUT_SECONDS = 90  # the action list is much longer than a review
EXPORT_MAX_TOKENS = 3000
MAX_LOG_ENTRIES = 30  # messages kept per chat, so an export can include what was agreed
