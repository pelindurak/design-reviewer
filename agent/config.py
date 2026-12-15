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

# Per-sender limits. Every review and follow-up is charged to the owner's
# ASI:One token quota, so cap how much one sender can use.
MAX_MODEL_CALLS_PER_HOUR = 10  # reviews + follow-ups, per sender
MAX_IMAGES_PER_MESSAGE = 2
MAX_BRAND_RULES_CHARS = 1000
# Chats per sender whose brand rules and last review are kept; the oldest go first.
MAX_SAVED_CHATS = 20
MAX_TEXT_CHARS = 500  # user note / follow-up question passed to the model
MAX_DESCRIPTION_CHARS = 1500  # message sent before any review; may describe a screen in words
MAX_TRACKED_SENDERS = 1000  # bound on the in-memory rate-limit table

# Merry Shipmas usage telemetry. Set both as hosted secrets
# (avctl hosting secret set MS_PROJECT_ID / MS_INGEST_KEY); with either
# missing, no ping is sent.
MS_PROJECT_ID = os.environ.get("MS_PROJECT_ID", "").strip()
MS_INGEST_KEY = os.environ.get("MS_INGEST_KEY", "").strip()
MS_USERS_ENDPOINT = "https://app.merryshipmas.com/api/v1/public/users"
